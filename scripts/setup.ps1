param([string]$BasePython = 'D:\download\anaconda3\python.exe')
. (Join-Path $PSScriptRoot 'env.ps1')
Set-Location $ragProjectRoot
if (-not (Test-Path -LiteralPath $ragPython)) {
    & $BasePython -c "import sys; assert sys.version_info[:2] == (3, 13), 'Python 3.13 is required'"
    if ($LASTEXITCODE -ne 0) { throw 'Wrong Python version' }
    & $BasePython -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'venv creation failed' }
}
& $ragPython -c "import sys; assert sys.version_info[:2] == (3, 13), 'Python 3.13 is required'"
if ($LASTEXITCODE -ne 0) { throw 'Wrong project Python version' }
& $ragPython -m pip install --require-hashes -r requirements-dev.lock.txt
if ($LASTEXITCODE -ne 0) { throw 'Locked Python installation failed' }
& npm.cmd --prefix apps/web ci --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { throw 'Locked Web installation failed' }
