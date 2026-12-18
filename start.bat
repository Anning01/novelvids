@echo off
chcp 65001 >nul
setlocal EnableExtensions

title 猫影短剧 NovelVids - 本地一键启动

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%"

if "%NOVELVIDS_BACKEND_PORT%"=="" set "NOVELVIDS_BACKEND_PORT=9000"
if "%NOVELVIDS_FRONTEND_PORT%"=="" set "NOVELVIDS_FRONTEND_PORT=3000"

echo ========================================================
echo   猫影短剧 · NovelVids 本地一键启动 (Windows)
echo ========================================================
echo.

rem 补全常见的 uv 安装路径，避免刚安装完未重开终端找不到 uv
if exist "%USERPROFILE%\.local\bin\uv.exe" set "PATH=%USERPROFILE%\.local\bin;%PATH%"
if exist "%USERPROFILE%\.cargo\bin\uv.exe" set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"

where uv >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 uv（Python 环境管理工具）。
    echo.
    echo 请在 PowerShell 中运行以下命令安装 uv（会自动管理 Python 3.12）：
    echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    echo.
    echo 如已有 Python，也可以直接运行：
    echo   pip install -i https://mirrors.aliyun.com/pypi/simple uv
    echo.
    echo 安装完成后，重新双击本脚本即可。
    echo.
    pause
    exit /b 1
)

where node >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 Node.js。
    echo.
    echo 请先安装 Node.js 20 或以上版本：
    echo   官网下载：https://nodejs.org/
    echo   或命令行：winget install OpenJS.NodeJS.LTS
    echo.
    echo 安装完成后，重新双击本脚本即可。
    echo.
    pause
    exit /b 1
)

where npm >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 npm，请重新安装 Node.js LTS 版本：https://nodejs.org/
    echo.
    pause
    exit /b 1
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo [提示] 未检测到 FFmpeg，工作台仍可正常启动；
    echo        如需使用「视频剪辑 / 合成导出 / 抽帧」功能，建议安装 FFmpeg：
    echo        winget install Gyan.FFmpeg
    echo.
)

if not exist "%ROOT%\.env" (
    if exist "%ROOT%\.env.example" (
        echo [1/4] 首次运行，正在生成默认配置文件 .env ...
        copy /Y "%ROOT%\.env.example" "%ROOT%\.env" >nul
    )
)

if "%UV_INDEX_URL%"=="" set "UV_INDEX_URL=https://mirrors.aliyun.com/pypi/simple"
echo [2/4] 正在同步后端 Python 环境与依赖（首次会自动准备 Python 3.12）...
uv sync --frozen --no-dev
if errorlevel 1 (
    echo.
    echo [错误] 后端依赖安装失败，请检查网络连接后重试。
    echo        如需切换镜像源，可先设置环境变量 UV_INDEX_URL。
    echo.
    pause
    exit /b 1
)

if not exist "%ROOT%\web\node_modules" (
    echo [3/4] 首次运行，正在安装前端依赖（web\node_modules）...
    pushd "%ROOT%\web"
    if "%NPM_CONFIG_REGISTRY%"=="" (
        call npm ci --registry=https://registry.npmmirror.com
    ) else (
        call npm ci
    )
    if errorlevel 1 (
        popd
        echo.
        echo [错误] 前端依赖安装失败，请检查网络连接后重试。
        echo.
        pause
        exit /b 1
    )
    popd
) else (
    echo [3/4] 检测到前端依赖已就绪，跳过安装。
)

echo [4/4] 正在启动猫影工作台...
echo.
echo   前端访问地址：http://localhost:%NOVELVIDS_FRONTEND_PORT%
echo   后端接口地址：http://127.0.0.1:%NOVELVIDS_BACKEND_PORT%
echo   默认管理员账号：admin   初始密码：123456（可在 .env 中修改）
echo   提示：关闭本窗口与后端窗口即可停止服务。
echo.

set "NOVELVIDS_DEV_BACKEND=http://127.0.0.1:%NOVELVIDS_BACKEND_PORT%"
start "NovelVids Backend (Port %NOVELVIDS_BACKEND_PORT%)" cmd /k "cd /d ""%ROOT%"" && chcp 65001 >nul && uv run uvicorn main:app --host 127.0.0.1 --port %NOVELVIDS_BACKEND_PORT%"

rem 等待 3 秒后自动打开浏览器
start "" cmd /c "timeout /t 3 /nobreak >nul && start """" http://localhost:%NOVELVIDS_FRONTEND_PORT%"

pushd "%ROOT%\web"
call npm run dev -- --host 127.0.0.1 --port %NOVELVIDS_FRONTEND_PORT%
set "EXIT_CODE=%ERRORLEVEL%"
popd

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [错误] 前端服务异常退出（错误码：%EXIT_CODE%）。
    pause
)
exit /b %EXIT_CODE%
