$ErrorActionPreference = 'Stop'
$ragProjectRoot = Split-Path -Parent $PSScriptRoot
if ($ragProjectRoot -notmatch '^D:\\') { throw 'This Windows workspace must be located on D:.' }
$ragLocal = Join-Path $ragProjectRoot '.local'
New-Item -ItemType Directory -Path (Join-Path $ragLocal 'tmp') -Force | Out-Null
$env:TEMP = Join-Path $ragLocal 'tmp'
$env:TMP = $env:TEMP
$env:PIP_CACHE_DIR = 'D:\download\dev-cache\pip'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = (Join-Path $ragProjectRoot 'apps\api\src') + ';' + (Join-Path $ragProjectRoot 'packages\rag_core\src') + ';' + $ragProjectRoot
$env:npm_config_cache = 'D:\dev-tools\npm-cache'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $ragLocal 'browsers'
$ragPython = Join-Path $ragProjectRoot '.venv\Scripts\python.exe'
