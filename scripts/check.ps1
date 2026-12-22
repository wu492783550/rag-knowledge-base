param([switch]$Browser, [switch]$Qdrant, [switch]$MySQL, [switch]$P1)
. (Join-Path $PSScriptRoot 'env.ps1')
Set-Location $ragProjectRoot
$ragTestPaths = @('tests/api', 'tests/core', 'tests/infra')
if ($P1) {
    if (-not (Test-Path -LiteralPath '.local/test-app.json')) { throw 'Configure the isolated P1 test environment first.' }
    $env:RAG_CONFIG_FILE = Join-Path $ragProjectRoot '.local/test-app.json'
    $ragTestPaths += 'tests/p1'
    if ($Browser -and -not (Test-Path -LiteralPath '.local/p1-e2e.json')) { throw 'Initialize private P1 browser credentials first.' }
}
if (Test-Path -LiteralPath '.local/mysql.json') { $env:RAG_MYSQL_CONFIG = Join-Path $ragProjectRoot '.local/mysql.json' }
& $ragPython -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Dependency consistency failed' }
& $ragPython -m ruff check apps/api packages/rag_core tests scripts labs
if ($LASTEXITCODE -ne 0) { throw 'Lint failed' }
& $ragPython -m pytest @ragTestPaths -q -p no:cacheprovider
if ($LASTEXITCODE -ne 0) { throw 'Python tests failed' }
& $ragPython scripts/export_openapi.py --check
if ($LASTEXITCODE -ne 0) { throw 'OpenAPI drift' }
& npm.cmd --prefix apps/web run check:api
if ($LASTEXITCODE -ne 0) { throw 'Generated client drift' }
Push-Location (Join-Path $ragProjectRoot 'apps/web')
try {
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Web check/build failed' }
} finally {
    Pop-Location
}
if ($Browser) {
    if ($P1) {
        & $ragPython scripts/check_browser.py
    } else {
        & npm.cmd --prefix apps/web run test:e2e -- --grep 'anonymous visitors'
    }
    if ($LASTEXITCODE -ne 0) { throw 'Browser tests failed' }
}
if ($Qdrant) {
    & $ragPython scripts/probe_qdrant.py
    if ($LASTEXITCODE -ne 0) { throw 'Qdrant probe failed' }
}
if ($MySQL) {
    & $ragPython scripts/probe_mysql.py
    if ($LASTEXITCODE -ne 0) { throw 'MySQL probe failed' }
}
