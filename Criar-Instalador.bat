@echo off
setlocal
cd /d "%~dp0"
title Gerando Instalador - Universal Video Downloader

echo (1/2) Compilando pacote da aplicacao...
if exist "_stage" rmdir /s /q "_stage"
if exist "_build" rmdir /s /q "_build"
python -m PyInstaller --noconfirm --onedir --windowed --name VideoDownloader --icon "%~dp0installer\app.ico" --add-data "%~dp0installer\app.ico;." --distpath "_stage" --workpath "_build" --specpath "_build" --paths "." --hidden-import websocket --hidden-import universal_extractor "video_downloader_gui.py"
if errorlevel 1 (
    echo [ERRO] Falha ao compilar com PyInstaller.
    pause
    exit /b 1
)
copy /y "installer\app.ico" "_stage\VideoDownloader\app.ico" >nul

echo.
echo (2/2) Gerando instalador com Inno Setup 6...
set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"

if not exist "%ISCC%" (
    echo [ERRO] Inno Setup 6 nao encontrado.
    pause
    exit /b 1
)

"%ISCC%" "installer\Setup.iss"
if errorlevel 1 (
    echo [ERRO] Falha ao gerar o instalador.
    pause
    exit /b 1
)

rmdir /s /q "_stage"
rmdir /s /q "_build"

echo.
echo Instalador gerado em: %~dp0Instalador-VideoDownloader.exe
pause
