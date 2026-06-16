# PDF Textbook Section Splitter / PDF教材按节拆分工具

A general-purpose tool that **automatically splits Chinese textbook PDFs by sections (§x.x)**. Supports both scanned (image-based) and text-based PDFs via OCR.

---

## Features / 功能

- Auto-detect table of contents (TOC) pages
- OCR recognition for scanned PDFs (Chinese + English) via EasyOCR
- Parse section numbers, titles, and page numbers from TOC
- Interactive mode for manual verification/correction
- Auto page number offset detection
- Generate individual PDFs for each section, named `x.x_title.pdf`

## Requirements / 依赖

- Python 3.8+
- [pypdf](https://github.com/py-pdf/pypdf)
- [pypdfium2](https://github.com/py-pdf/pypdfium2)
- [EasyOCR](https://github.com/JaidedAI/EasyOCR)
- [Pillow](https://python-pillow.org/)

## Quick Start / 快速开始

```bash
# 1. Install dependencies / 安装依赖
pip install -r requirements.txt

# 2. Split a textbook PDF / 拆分教材PDF
python pdf_splitter.py -i "your_textbook.pdf" -o ./output --interactive
```

### Windows Users

Double-click `setup.bat` for a menu-driven interface.

### Command Line Options / 命令行参数

| Argument | Description |
|---|---|
| `-i, --input` | Input PDF file path (required) |
| `-o, --output` | Output directory (default: ./output) |
| `-t, --toc-range` | Manual TOC page range, e.g. `2-5` (1-based) |
| `--interactive` | Interactive mode: verify/edit parsed sections |
| `--offset` | Page number offset: printed_page = PDF_page + offset |
| `--dry-run` | Only parse TOC, don't split PDF |

### Examples / 示例

```bash
# Auto-detect everything / 全自动
python pdf_splitter.py -i textbook.pdf -o ./sections

# Specify TOC pages (faster, more reliable) / 指定目录页
python pdf_splitter.py -i textbook.pdf -t 2-6 -o ./sections

# Interactive mode / 交互模式（推荐）
python pdf_splitter.py -i textbook.pdf --interactive

# Dry run first / 先预览再拆分
python pdf_splitter.py -i textbook.pdf --dry-run
```

### Interactive Mode Commands / 交互模式命令

| Command | Action |
|---|---|
| `Enter` | Confirm and proceed to split |
| `d N` | Delete entry N (e.g. `d 5`) |
| `e N` | Edit entry N |
| `a` | Manually add a section |
| `q` | Quit |

## How It Works / 工作原理

1. Find TOC pages (auto or manual)
2. OCR the TOC pages (if scanned)
3. Parse `§x.x Title PageNumber` patterns
4. Map printed page numbers to PDF page indices
5. Split PDF into individual section files

## License

MIT
