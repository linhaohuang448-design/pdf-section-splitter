@echo off
chcp 65001 >nul
title PDF拆分工具 - 安装与使用

echo ============================================
echo   PDF教材按节拆分工具
echo ============================================
echo.

:menu
echo 请选择操作：
echo   [1] 安装依赖（首次使用必选）
echo   [2] 拆分PDF（指定文件）
echo   [3] 查看使用说明
echo   [4] 退出
echo.
set /p choice="请输入数字 (1/2/3/4): "

if "%choice%"=="1" goto install
if "%choice%"=="2" goto split
if "%choice%"=="3" goto help
if "%choice%"=="4" goto end
goto menu

:install
echo.
echo [正在安装依赖，请稍候...]
pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo.
    echo 安装失败，尝试使用镜像源...
    pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
)
echo.
echo 安装完成！按任意键返回菜单。
pause >nul
goto menu

:split
echo.
set /p pdf_path="请输入PDF文件路径（可直接拖入文件）: "
set /p toc_range="请输入目录页码范围（如 2-5，不知道直接回车自动检测）: "

echo.
echo 正在拆分，首次运行需要加载OCR模型...
if "%toc_range%"=="" (
    python pdf_splitter.py -i "%pdf_path%" -o "./output" --interactive
) else (
    python pdf_splitter.py -i "%pdf_path%" -t "%toc_range%" -o "./output" --interactive
)

echo.
echo 拆分完成！文件保存在 output 文件夹中。
pause
goto menu

:help
echo.
echo ============================================
echo   使用说明
echo ============================================
echo.
echo 适用场景：任何带目录的中文教材PDF
echo （扫描版、文字版均可）
echo.
echo 第一步：首次使用先选 [1] 安装依赖
echo 第二步：选 [2] 指定PDF文件开始拆分
echo.
echo 交互模式说明：
echo   Enter  - 确认当前结果，开始拆分
echo   d N    - 删除第N个条目（如 d 5）
echo   e N    - 编辑第N个条目
echo   a      - 手动添加一个节
echo   q      - 退出
echo.
echo 提示：如果自动检测目录失败，请先查看PDF
echo 的目录在第几页，然后在[2]中输入页码范围。
echo.
pause
goto menu

:end
exit
