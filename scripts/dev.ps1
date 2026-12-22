param([ValidateSet('api', 'web')][string]$Service = 'api')
. (Join-Path $PSScriptRoot 'env.ps1')
Set-Location $ragProjectRoot
if ($Service -eq 'api') {
    & $ragPython -m uvicorn rag_api.main:app --host 127.0.0.1 --port 8000 --no-access-log --reload --reload-dir apps/api/src --reload-dir packages/rag_core/src
} else {
    & npm.cmd --prefix apps/web run dev
}
exit $LASTEXITCODE
