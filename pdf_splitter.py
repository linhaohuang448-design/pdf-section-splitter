#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通用教材PDF拆分工具
===================
按小节（§x.x）拆分中文教材PDF，支持扫描版/图片型PDF。
通过EasyOCR识别目录页，自动解析章节结构并生成独立小节PDF。

依赖: pypdf, pypdfium2, easyocr, Pillow
"""

import argparse
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pypdf
import pypdfium2 as pdfium
from PIL import Image


# ──────────────────────────────────────────────
# 数据结构
# ──────────────────────────────────────────────

@dataclass
class Section:
    """表示一个节（小节）的结构信息"""
    chapter_num: int          # 章号，如 1
    section_num: int          # 节号，如 1（对应 §1.1）
    title: str                # 节标题，如 "随机事件及其运算"
    printed_page: int         # 印刷页码（目录中标注的页码）
    pdf_page: int = -1        # PDF实际页码（0-based，解析后填充）
    raw_text: str = ""        # OCR原始文本行


@dataclass
class TocParseResult:
    """TOC解析结果"""
    sections: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    raw_lines: list = field(default_factory=list)


# ──────────────────────────────────────────────
# 目录页查找
# ──────────────────────────────────────────────

# 目录关键词列表
TOC_KEYWORDS = [
    r"目\s*录",           # 目录
    r"目\s*錄",           # 目錄（繁体）
    r"contents?",         # Contents（英文）
    r"目\s*次",           # 目次
]

# 目录内容特征模式
TOC_PATTERNS = [
    r"第[一二三四五六七八九十百千\d]+章",   # 第X章
    r"§?\d+\.\d+",                          # §1.1 或 1.1
    r"习\s*题",                              # 习题
    r"附\s*录",                              # 附录
]


def find_toc_pages(pdf_path: str) -> list[int]:
    """
    自动查找目录所在的PDF页码（0-based）。

    策略：
    1. 优先扫描前N页的文本层，查找"目录"关键词。
    2. 对于扫描版PDF（无文本层），回退到OCR方式扫描前15页。
    3. 确定目录起始页后，向后延伸采集所有目录页。

    返回：目录页PDF页码列表（0-based）。
    """
    reader = pypdf.PdfReader(pdf_path)
    total_pages = len(reader.pages)

    # 通常目录在前30页内
    search_range = min(30, total_pages)
    toc_start = -1

    # ── 第一轮：从文本层搜索关键词 ──
    for i in range(search_range):
        try:
            text = reader.pages[i].extract_text()
            if text:
                for kw in TOC_KEYWORDS:
                    if re.search(kw, text, re.IGNORECASE):
                        if len(text.strip().split("\n")) >= 2:
                            toc_start = i
                            break
        except Exception:
            continue
        if toc_start >= 0:
            break

    # ── 第二轮：若文本层无结果，用OCR扫描更多前页 ──
    if toc_start < 0:
        print("文本层未找到目录，尝试用OCR扫描前15页...")
        ocr_range = list(range(min(15, search_range)))
        ocr_results = ocr_pages(pdf_path, ocr_range)
        for page_idx, texts in ocr_results.items():
            combined = "".join(texts)
            for kw in TOC_KEYWORDS:
                if re.search(kw, combined, re.IGNORECASE):
                    toc_start = page_idx
                    break
            if toc_start >= 0:
                break

    if toc_start < 0:
        print("警告：未能自动检测到目录页。")
        return []

    # ── 第三轮：确定目录结束页 ──
    toc_pages = [toc_start]
    end_search = min(toc_start + 20, total_pages)

    for i in range(toc_start + 1, end_search):
        try:
            text = reader.pages[i].extract_text()
            combined = text if text else ""
            if not text:
                ocr_r = ocr_pages(pdf_path, [i])
                combined = "".join(ocr_r.get(i, []))
                if not combined:
                    continue
            has_section_numbers = bool(re.search(r"§?\d+\.\d+", combined))
            has_dot_leaders = bool(re.search(r"[.…．]{3,}", combined))
            has_chapter = bool(re.search(r"第[一二三四五六七八九十\d]+章", combined))
            has_exercise = bool(re.search(r"习\s*题", combined))
            has_appendix = bool(re.search(r"附\s*录", combined))

            if has_section_numbers or has_dot_leaders or has_chapter or has_exercise or has_appendix:
                toc_pages.append(i)
            else:
                if len(toc_pages) > 1:
                    break
        except Exception:
            continue

    print(f"检测到目录页范围：PDF页码 {toc_pages[0]+1}-{toc_pages[-1]+1} "
          f"（共 {len(toc_pages)} 页）")
    return toc_pages


# ──────────────────────────────────────────────
# OCR 处理
# ──────────────────────────────────────────────

_ocr_reader = None


def _get_reader():
    """获取或初始化EasyOCR reader（中文 + 英文）。"""
    global _ocr_reader
    if _ocr_reader is None:
        import easyocr
        print("正在初始化EasyOCR（首次加载较慢，请稍候）...")
        try:
            _ocr_reader = easyocr.Reader(["ch_sim", "en"], gpu=True)
        except Exception:
            print("GPU不可用，使用CPU模式...")
            _ocr_reader = easyocr.Reader(["ch_sim", "en"], gpu=False)
        print("EasyOCR初始化完成。")
    return _ocr_reader


def _extract_pages_as_images(pdf_path: str, page_numbers: list[int]) -> dict[int, str]:
    """
    将指定PDF页面渲染为PNG图片，保存到临时目录。

    返回: {pdf_page: 临时图片路径} 的映射
    """
    pdf = pdfium.PdfDocument(pdf_path)
    temp_dir = tempfile.mkdtemp(prefix="pdf_splitter_")
    result = {}

    for page_num in page_numbers:
        page = pdf[page_num]
        bitmap = page.render(scale=2)
        pil_image = bitmap.to_pil()
        img_path = os.path.join(temp_dir, f"page_{page_num:04d}.png")
        pil_image.save(img_path, "PNG")
        result[page_num] = img_path

    pdf.close()
    return result


def ocr_pages(pdf_path: str, page_numbers: list[int]) -> dict[int, list[str]]:
    """
    对指定PDF页面执行OCR识别。

    返回: {pdf_page: [文本行列表]} 的映射
    """
    if not page_numbers:
        return {}

    reader = _get_reader()
    images = _extract_pages_as_images(pdf_path, page_numbers)
    result = {}

    for page_num, img_path in images.items():
        print(f"  OCR识别第 {page_num + 1} 页...")
        try:
            ocr_output = reader.readtext(img_path, detail=0)
            result[page_num] = ocr_output if ocr_output else []
        except Exception as e:
            print(f"  警告：第 {page_num + 1} 页OCR失败 - {e}")
            result[page_num] = []
        finally:
            try:
                os.remove(img_path)
            except OSError:
                pass

    temp_dir = os.path.dirname(list(images.values())[0]) if images else None
    if temp_dir:
        try:
            os.rmdir(temp_dir)
        except OSError:
            pass

    return result


# ──────────────────────────────────────────────
# TOC 解析
# ──────────────────────────────────────────────


def _chinese_to_int(chinese_num: str) -> int:
    """将中文数字转换为整数。"""
    chinese_digits = {
        "零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
        "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
        "十": 10, "百": 100, "千": 1000
    }
    stripped = chinese_num.strip()
    if stripped.isdigit():
        return int(stripped)
    result = 0
    temp = 0
    for ch in stripped:
        val = chinese_digits.get(ch, 0)
        if val >= 10:
            if temp == 0:
                temp = 1
            result += temp * val
            temp = 0
        else:
            temp = val
    result += temp
    return result


def _fix_ocr_garbled(text: str) -> str:
    """
    修复常见的OCR识别错误，将乱码文字映射回正确字符。
    """
    replacements = {
        # §符号容易被识别为8/S/s
        '8': '§', 'S': '§', 's': '§',
        # 常见数字/字母混淆
        '|': '1', 'l': '1', 'I': '1', 'O': '0', 'o': '0',
        'B': '8', 'Z': '2',
    }
    result = []
    for ch in text:
        if ch in replacements:
            result.append(replacements[ch])
        else:
            result.append(ch)
    return ''.join(result)


def _normalize_ocr_text(text: str) -> str:
    """
    规范化OCR文本：修复乱码、整理空格、移除无关噪声。
    注意：保留空格作为字段分隔符，只将连续空格合并为单个空格。
    """
    # 先修复常见OCR乱码
    text = _fix_ocr_garbled(text)
    # 合并连续空白为单个空格
    text = re.sub(r'\s+', ' ', text)
    # 修正常见标点
    text = text.replace('，', ',').replace('。', '.')
    text = text.replace('（', '(').replace('）', ')')
    text = text.replace('：', ':').replace('；', ';')
    return text.strip()


def parse_toc(ocr_texts: dict[int, list[str]]) -> TocParseResult:
    """
    从OCR识别的目录页文本中解析章节信息。

    OCR将目录项拆成多个短行(编号/标题/页码分散)，策略：
    1. 先将每页的OCR行按阅读顺序合并成连续文本块
    2. 从合并文本中用正则提取 §x.x 标题 页码 三元组

    支持格式：
    - §1.1 随机事件及其运算 11
    - 81.2 概率的定义及其确定方法 21（OCR乱码版）
    """
    result = TocParseResult()

    if not ocr_texts:
        result.warnings.append("OCR文本为空，无法解析目录。")
        return result

    sorted_pages = sorted(ocr_texts.keys())

    # ── 按页合并文本（保留阅读顺序） ──
    # OCR输出将"§1.1 标题 11"拆成3行，合并后变成"§1.1 标题 1.1.1 子标题 11"
    # 我们能做的是按页把所有行串联起来
    page_texts = {}
    for page_num in sorted_pages:
        raw_lines = [
            _normalize_ocr_text(line)
            for line in ocr_texts[page_num]
        ]
        raw_lines = [l for l in raw_lines if l]
        page_texts[page_num] = ' '.join(raw_lines)

    result.raw_lines = list(page_texts.values())

    # ── 合并所有页文本 ──
    full_text = ' '.join(page_texts.values())

    # ── 1. 先提取章标题 ──
    chapter_pages = {}
    for m in re.finditer(r'第\s*([一二三四五六七八九十百千\d]+)\s*章', full_text):
        ch_str = m.group(1).strip()
        ch_num = _chinese_to_int(ch_str)
        chapter_pages[ch_num] = m.start()

    # ── 2. 提取所有 §x.x 条目 ──
    # 匹配模式：§x.x 中文标题 页码
    # 需要处理"81.2"、"S1.2"等OCR乱码
    section_pattern = re.compile(
        r'(?:[§8S&])\s*(\d+)\s*[.．·。]\s*(\d+)'  # §1.2, 81.2, &1.2
    )

    pages_text_by_section = {}
    sections_raw = []

    # 从文本中定位每个 §x.x 出现的位置
    for m in section_pattern.finditer(full_text):
        ch_num = int(m.group(1))
        sec_num = int(m.group(2))
        if ch_num < 1 or ch_num > 12:
            continue
        if sec_num < 1 or sec_num > 30:
            continue
        sections_raw.append((m.start(), m.end(), ch_num, sec_num))

    # 排序（按在文本中出现位置）
    sections_raw.sort(key=lambda x: x[0])

    if not sections_raw:
        return result

    # 对每个 §x.x，从它后面提取标题和页码
    # 标题：从 §x.x 后面到下一个 §x.x 或 章标题 之间的中文文本
    # 页码：该段文本中第一个符合页码的数字
    parsed = []
    for idx, (start, end, ch_num, sec_num) in enumerate(sections_raw):
        # 确定结束位置：下一个 §x.x 或 章标题或文本末尾
        next_start = len(full_text)
        if idx + 1 < len(sections_raw):
            next_start = min(next_start, sections_raw[idx + 1][0])
        # 也找最近的下一个章标题
        for ch_n, ch_pos in chapter_pages.items():
            if ch_pos > start:
                next_start = min(next_start, ch_pos)

        segment = full_text[end:next_start].strip()

        # 从segment中提取标题（第一个中文序列）
        title_match = re.search(r'([\u4e00-\u9fff][\u4e00-\u9fff\w\-]+)', segment)
        title = ''
        if title_match:
            title = title_match.group(1).strip()
            # 清理标题
            title = re.sub(r'[.…．]{2,}.*$', '', title)
            title = re.sub(r'\s+', '', title)
            # 去掉开头残留的数字和符号
            title = re.sub(r'^[§8S]?\s*\d+\s*', '', title)
            title = re.sub(r'^[.．·。,\s]+', '', title)

        # 提取页码：找第一个非章节编号的纯数字（跳过1.2.1中的"1"）
        page_num = 0
        for num_m in re.finditer(r'(?<![.．·。])\b(\d{1,3})\b(?!\s*[.．·。]\s*\d)', segment):
            pn = int(num_m.group(1))
            if 1 <= pn <= 500:
                page_num = pn
                break

        if not title or len(title) < 2 or len(title) > 80:
            continue
        if page_num <= 0:
            continue

        parsed.append(Section(
            chapter_num=ch_num,
            section_num=sec_num,
            title=title,
            printed_page=page_num,
            raw_text=segment[:50]
        ))

    # ── 后处理：去重 ──
    seen = set()
    filtered = []
    for s in parsed:
        key = (s.chapter_num, s.section_num)
        if key not in seen:
            seen.add(key)
            filtered.append(s)

    # 按页码排序
    filtered.sort(key=lambda s: s.printed_page)
    result.sections = filtered

    result.warnings.append(
        f"从OCR文本中提取到 {len(parsed)} 个条目，"
        f"去重后 {len(filtered)} 个"
    )

    return result


# ──────────────────────────────────────────────
# 页码映射
# ──────────────────────────────────────────────


def _detect_page_offset_from_ocr(pdf_path: str) -> Optional[int]:
    """
    通过OCR扫描PDF前几页，尝试检测印刷页码并计算偏移。
    适用于扫描版PDF（无文本层）。

    返回: 偏移量（印刷页码 = PDF页码 + offset），或None表示无法确定。
    """
    scan_range = min(10, pypdf.PdfReader(pdf_path).get_num_pages() if hasattr(pypdf.PdfReader(pdf_path), 'get_num_pages') else 10)
    # More conservative: use 10 pages
    try:
        # Smart approach: find the first content page (not title/copyright)
        # For most textbooks, the first chapter starts at a specific page
        # We OCR the first ~20 pages and look for chapter 1 start
        ocr_results = ocr_pages(pdf_path, list(range(min(30, len(pypdf.PdfReader(pdf_path).pages)))))

        # Look for chapter 1 start in OCR output
        for pdf_idx in sorted(ocr_results.keys()):
            text = ' '.join(ocr_results.get(pdf_idx, []))
            # "第一章" should be at around printed page 1
            if '第一章' in text or '第1章' in text:
                return 1 - pdf_idx - 1  # printed_p1 = pdf_idx + 1 + offset → offset = 1 - (pdf_idx + 1)

        return None
    except Exception:
        return None


def map_page_numbers(sections: list[Section], pdf_path: str,
                     offset: Optional[int] = None) -> list[Section]:
    """
    将印刷页码映射到PDF实际页码（0-based）。

    参数:
        sections: 包含printed_page的节列表
        pdf_path: PDF文件路径
        offset: 可选，手动指定的偏移量

    返回: pdf_page已填充的节列表
    """
    reader = pypdf.PdfReader(pdf_path)
    total_pages = len(reader.pages)

    if offset is not None:
        print(f"使用指定偏移量：{offset}")
    else:
        # 尝试从文本层自动检测偏移
        offset = _detect_page_offset(reader)

        if offset is None:
            print("正在尝试通过OCR检测页码偏移...")
            offset = _detect_page_offset_from_ocr(pdf_path)

        if offset is not None:
            print(f"检测到页码偏移量：{offset}")
        else:
            print("无法自动检测页码偏移，请手动指定。")
            print(f"PDF共 {total_pages} 页。")
            offset = 0
            try:
                user_input = input(
                    "请输入PDF第1页对应的印刷页码（默认为1，输入q跳过）："
                ).strip()
                if user_input.lower() == "q":
                    print("跳过页码映射，假设印刷页码 = PDF页码。")
                else:
                    actual_page1 = int(user_input) if user_input else 1
                    offset = 1 - actual_page1
            except (ValueError, EOFError):
                offset = 0

    # 应用偏移
    for section in sections:
        section.pdf_page = section.printed_page + offset

    # 修剪超出范围的页码
    out_of_range = []
    valid = []
    for section in sections:
        if 0 <= section.pdf_page < total_pages:
            valid.append(section)
        else:
            out_of_range.append(section)

    if out_of_range:
        print(f"警告：{len(out_of_range)} 个节目的映射页码超出PDF范围，已过滤：")
        for s in out_of_range:
            print(f"  - §{s.chapter_num}.{s.section_num} {s.title} "
                  f"(印刷页{s.printed_page} → PDF页{s.pdf_page + 1})")

    return valid


def _detect_page_offset(reader: pypdf.PdfReader) -> Optional[int]:
    """
    自动检测PDF页码偏移量（通过文本层）。

    返回: 偏移量，或None表示无法确定。
    """
    search_range = min(15, len(reader.pages))
    samples = []

    for pdf_idx in range(search_range):
        try:
            text = reader.pages[pdf_idx].extract_text()
            if not text:
                continue
            for m in re.finditer(r"(?:^|\n)\s*(\d{1,4})\s*(?:\n|$)", text):
                page_num = int(m.group(1))
                if 1 <= page_num <= 2000:
                    samples.append((pdf_idx, page_num))
                    break
        except Exception:
            continue

    if samples:
        pdf_idx, printed = samples[0]
        offset = printed - (pdf_idx + 1)
        return offset

    return None


# ──────────────────────────────────────────────
# 交互式确认
# ──────────────────────────────────────────────


def interactive_verify(sections: list[Section], pdf_path: str,
                       offset: Optional[int] = None) -> list[Section]:
    """
    交互式确认和修正TOC解析结果。
    """
    reader = pypdf.PdfReader(pdf_path)
    total_pages = len(reader.pages)

    print("\n" + "=" * 60)
    print("目录解析结果确认")
    print("=" * 60)
    print(f"PDF总页数: {total_pages}")
    print(f"共识别 {len(sections)} 个节：\n")

    for i, s in enumerate(sections):
        pdf_page_display = s.pdf_page + 1 if s.pdf_page >= 0 else "?"
        print(f"  [{i:02d}] §{s.chapter_num}.{s.section_num} {s.title}")
        print(f"        印刷页码: {s.printed_page}  →  PDF页码: {pdf_page_display}")

    print(f"\n{'─' * 40}")
    print("操作说明：")
    print("  Enter  - 确认并继续")
    print("  d N    - 删除条目 N")
    print("  e N    - 编辑条目 N（修改标题/页码/偏移）")
    print("  a      - 手动添加一个节")
    print("  q      - 退出程序")

    while True:
        try:
            cmd = input("\n> ").strip()
        except EOFError:
            break

        if cmd == "":
            break
        elif cmd.lower() == "q":
            print("用户取消操作。")
            sys.exit(0)
        elif cmd.startswith("d "):
            try:
                idx = int(cmd.split()[1])
                if 0 <= idx < len(sections):
                    removed = sections.pop(idx)
                    print(f"已删除: §{removed.chapter_num}.{removed.section_num} "
                          f"{removed.title}")
                    for j, s in enumerate(sections):
                        pdf_disp = s.pdf_page + 1 if s.pdf_page >= 0 else "?"
                        print(f"  [{j:02d}] §{s.chapter_num}.{s.section_num} "
                              f"{s.title} (PDF页 {pdf_disp})")
                else:
                    print("错误：索引超出范围。")
            except (ValueError, IndexError):
                print("格式错误。示例: d 5")
        elif cmd.startswith("e "):
            try:
                idx = int(cmd.split()[1])
                if 0 <= idx < len(sections):
                    s = sections[idx]
                    print(f"当前: §{s.chapter_num}.{s.section_num} {s.title} "
                          f"(页码{s.printed_page})")
                    new_title = input("新标题（Enter保持原值）: ").strip()
                    if new_title:
                        s.title = new_title
                    new_page = input("新印刷页码（Enter保持原值）: ").strip()
                    if new_page:
                        s.printed_page = int(new_page)
                        s.pdf_page = -1
                    print(f"已更新: §{s.chapter_num}.{s.section_num} {s.title} "
                          f"(页码{s.printed_page})")
                else:
                    print("错误：索引超出范围。")
            except (ValueError, IndexError):
                print("格式错误。示例: e 5")
        elif cmd == "a":
            try:
                ch = input("章号: ").strip()
                sec = input("节号: ").strip()
                title = input("标题: ").strip()
                page = input("印刷页码: ").strip()
                new_sec = Section(
                    chapter_num=int(ch),
                    section_num=int(sec),
                    title=title,
                    printed_page=int(page),
                    pdf_page=-1
                )
                sections.append(new_sec)
                print(f"已添加: §{new_sec.chapter_num}.{new_sec.section_num} "
                      f"{new_sec.title} (页码{new_sec.printed_page})")
            except (ValueError, EOFError):
                print("输入错误，添加失败。")
        else:
            print("未知命令。请使用 d/e/a 或 Enter 确认。")

    # 重新映射页码
    sections = map_page_numbers(sections, pdf_path, offset)
    return sections


# ──────────────────────────────────────────────
# PDF 拆分
# ──────────────────────────────────────────────


def split_pdf(pdf_path: str, output_dir: str, sections: list[Section]) -> list[str]:
    """
    根据节目录信息拆分PDF。

    每个节的范围：从当前节的pdf_page开始，到下一节的pdf_page-1结束。
    最后一个节到PDF末尾。

    返回: 生成的文件路径列表
    """
    reader = pypdf.PdfReader(pdf_path)
    total_pages = len(reader.pages)

    os.makedirs(output_dir, exist_ok=True)

    sections_sorted = sorted(sections, key=lambda s: s.pdf_page)

    output_files = []

    for i, section in enumerate(sections_sorted):
        start_page = section.pdf_page

        if i + 1 < len(sections_sorted):
            end_page = sections_sorted[i + 1].pdf_page - 1
        else:
            end_page = total_pages - 1

        if start_page > end_page:
            print(f"警告：§{section.chapter_num}.{section.section_num} "
                  f"起始页({start_page + 1})大于结束页({end_page + 1})，已跳过。")
            continue

        safe_title = _sanitize_filename(section.title)
        filename = f"{section.chapter_num}.{section.section_num}_{safe_title}.pdf"
        filepath = os.path.join(output_dir, filename)

        print(f"生成: {filename}  (PDF页 {start_page + 1}-{end_page + 1})")

        writer = pypdf.PdfWriter()
        for page_idx in range(start_page, end_page + 1):
            writer.add_page(reader.pages[page_idx])

        with open(filepath, "wb") as f:
            writer.write(f)

        output_files.append(filepath)

    return output_files


def _sanitize_filename(name: str) -> str:
    """将书名转换为安全的文件名（移除非法字符）。"""
    invalid_chars = r'[<>:"/\\|?*]'
    name = re.sub(invalid_chars, "", name)
    if len(name) > 80:
        name = name[:80]
    return name.strip()


# ──────────────────────────────────────────────
# 主流程
# ──────────────────────────────────────────────


def build_argparser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        description="通用教材PDF拆分工具 - 按小节拆分中文教材",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例用法:
  python pdf_splitter.py --input textbook.pdf --output ./output
  python pdf_splitter.py --input textbook.pdf --toc-range 2-5
  python pdf_splitter.py --input textbook.pdf --interactive
  python pdf_splitter.py --input textbook.pdf --offset 8
  python pdf_splitter.py --input textbook.pdf --dry-run
        """
    )
    parser.add_argument(
        "--input", "-i", required=True,
        help="输入PDF文件路径"
    )
    parser.add_argument(
        "--output", "-o", default="./output",
        help="输出目录路径（默认: ./output）"
    )
    parser.add_argument(
        "--toc-range", "-t",
        help="手动指定目录页码范围，如 '2-5' 表示第2到第5页（1-based）"
    )
    parser.add_argument(
        "--interactive", action="store_true",
        help="启用交互模式，确认目录解析结果"
    )
    parser.add_argument(
        "--offset", type=int, default=None,
        help="页码偏移量（印刷页码 = PDF页码 + offset）"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="仅解析目录不实际拆分PDF"
    )
    return parser


def main():
    """主流程入口。"""
    parser = build_argparser()
    args = parser.parse_args()

    if not os.path.isfile(args.input):
        print(f"错误：输入文件不存在 - {args.input}")
        sys.exit(1)

    print("=" * 60)
    print("PDF目录拆分工具")
    print("=" * 60)
    print(f"输入文件: {args.input}")
    print(f"输出目录: {args.output}")

    # ── 步骤1：查找或使用指定的目录页 ──
    print("\n[1/5] 查找目录页...")
    if args.toc_range:
        parts = args.toc_range.split("-")
        try:
            start = int(parts[0]) - 1
            end = int(parts[1]) - 1 if len(parts) > 1 else start
            toc_pages = list(range(start, end + 1))
            print(f"使用指定的目录页范围：{args.toc_range}")
        except ValueError:
            print(f"错误：无法解析toc-range参数 '{args.toc_range}'")
            sys.exit(1)
    else:
        toc_pages = find_toc_pages(args.input)

    if not toc_pages:
        print("错误：未能找到目录页。请使用 --toc-range 手动指定。")
        sys.exit(1)

    # ── 步骤2：OCR识别目录页 ──
    print(f"\n[2/5] OCR识别目录页（共 {len(toc_pages)} 页）...")
    ocr_results = ocr_pages(args.input, toc_pages)

    # ── 步骤3：解析目录结构 ──
    print("\n[3/5] 解析目录结构...")
    parse_result = parse_toc(ocr_results)

    if parse_result.warnings:
        for w in parse_result.warnings:
            print(f"  警告: {w}")

    if not parse_result.sections:
        print("错误：未能从目录中解析出任何节信息。")
        print("目录OCR文本如下，请检查：")
        for line in parse_result.raw_lines[:40]:
            print(f"  {line}")
        print("\n建议：")
        print("  1. 使用 --toc-range 精确指定目录页范围")
        print("  2. 使用 --interactive 手动输入章节信息")
        print("  3. 使用 --offset 指定页码偏移量")
        sys.exit(1)

    print(f"成功解析出 {len(parse_result.sections)} 个节。")
    for s in parse_result.sections:
        print(f"  §{s.chapter_num}.{s.section_num} {s.title} (第{s.printed_page}页)")

    # ── 步骤4：映射页码 ──
    print("\n[4/5] 映射页码...")
    sections = map_page_numbers(
        parse_result.sections, args.input, args.offset
    )

    if not sections:
        print("错误：所有节映射后均超出PDF范围！")
        print("可能需要使用 --offset 指定正确的页码偏移量。")
        sys.exit(1)

    # ── 交互式确认 ──
    if args.interactive:
        print("\n进入交互确认模式...")
        sections = interactive_verify(sections, args.input, args.offset)

    # ── 步骤5：拆分PDF ──
    print("\n[5/5] 拆分PDF...")
    if not args.dry_run:
        files = split_pdf(args.input, args.output, sections)
        print(f"\n拆分完成！共生成 {len(files)} 个文件。")
        print(f"输出目录: {args.output}")
    else:
        print("\n[Dry-run模式] 以下是将要生成的节：")
        for s in sections:
            safe_title = _sanitize_filename(s.title)
            fname = f"{s.chapter_num}.{s.section_num}_{safe_title}.pdf"
            print(f"  - {fname} (PDF页 {s.pdf_page + 1} 起)")

    print("\n" + "=" * 60)
    print("处理完成。")
    print("=" * 60)


if __name__ == "__main__":
    main()
