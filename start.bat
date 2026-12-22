@echo off
chcp 65001 >nul
title Sky
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo [Sky] Python не найден в PATH. Установите Python 3.10+ с python.org и повторите.
  pause
  exit /b 1
)

python -c "import PIL" >nul 2>nul
if errorlevel 1 (
  echo [Sky] Устанавливаю зависимости...
  python -m pip install --user --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo [Sky] Не удалось установить зависимости. Установите вручную: python -m pip install pillow
    pause
    exit /b 1
  )
)

python -c "import vosk, sounddevice" >nul 2>nul
if errorlevel 1 (
  echo [Sky] Устанавливаю голосовые модули для микрофона...
  python -m pip install --user --disable-pip-version-check vosk sounddevice
  if errorlevel 1 (
    echo [Sky] Голосовые модули не установлены - остальное работает, но микрофон будет недоступен.
  )
)

python -c "import tinyasr" >nul 2>nul
if errorlevel 1 (
  echo [Sky] Устанавливаю движок распознавания речи tinyasr ^(по умолчанию^)...
  python -m pip install --user --disable-pip-version-check tinyasr
  if errorlevel 1 (
    echo [Sky] tinyasr не установлен ^(на Windows может понадобиться сборка из исходников, см. README^) - выберите другой движок в настройках.
  )
)

python -c "import faster_whisper, numpy" >nul 2>nul
if errorlevel 1 (
  echo [Sky] Устанавливаю движок faster-whisper ^(распознаёт Steam, Discord и т.п.^)...
  python -m pip install --user --disable-pip-version-check faster-whisper numpy
  if errorlevel 1 (
    echo [Sky] faster-whisper не установлен - Vosk и whisper.cpp продолжат работать.
  )
)

rem --- запуск: без консольного окна (pythonw.exe), кроме --console и --no-tray
set "SKY_ARGS=%*"
if /i not "%SKY_ARGS:--console=%"=="%SKY_ARGS%" goto sky_console
if /i not "%SKY_ARGS:--no-tray=%"=="%SKY_ARGS%" goto sky_console
where pythonw >nul 2>nul
if errorlevel 1 goto sky_console
start "" /D "%~dp0" pythonw.exe "%~dp0sky.py" %*
endlocal
exit /b 0

:sky_console
python -u "%~dp0sky.py" %*
if errorlevel 1 pause
endlocal
exit /b 0
