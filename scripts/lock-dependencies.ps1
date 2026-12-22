. (Join-Path $PSScriptRoot 'env.ps1')
Set-Location $ragProjectRoot
& $ragPython -m piptools compile --strip-extras --allow-unsafe --generate-hashes --no-emit-index-url --no-emit-trusted-host --cache-dir 'D:\download\dev-cache\pip-tools' --output-file requirements.lock.txt requirements.in --quiet
if ($LASTEXITCODE -ne 0) { throw 'Runtime lock failed' }
& $ragPython -m piptools compile --strip-extras --allow-unsafe --generate-hashes --no-emit-index-url --no-emit-trusted-host --cache-dir 'D:\download\dev-cache\pip-tools' --output-file requirements-dev.lock.txt requirements-dev.in --quiet
if ($LASTEXITCODE -ne 0) { throw 'Development lock failed' }
