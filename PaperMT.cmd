@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || goto :failed
set "PAPERMT_LLAMA_DIR="
set "PADDLE_WORKBENCH_DATA="
set "PADDLEX_DOC_POSTPROCESS_MODELS="
if not exist "setup\ready.txt" (
  if exist "setup\app-ready.txt" (
    start "" "%~dp0PaperMT.exe"
    exit /b 0
  )
  echo 安装尚未完成，请重新运行本版本的安装程序。
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -I -B -X utf8 "webui\launch.py"
if "%errorlevel%"=="0" exit /b 0
:failed
echo PaperMT 启动失败。请保留上方报错，并查看安装目录中的 webui\data\logs\web.log。
pause
exit /b 1
