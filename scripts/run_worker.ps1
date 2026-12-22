$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'env.ps1')
# Windows development uses solo. The parser still runs in a resource-bounded child.
& $ragPython -m rag_api.ingestion.runner
if ($LASTEXITCODE -ne 0) { throw 'Ingestion worker exited unsuccessfully.' }
