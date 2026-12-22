param([switch]$NoBrowser)
. (Join-Path $PSScriptRoot 'env.ps1')
Set-Location -LiteralPath $ragProjectRoot
$env:RAG_CONFIG_FILE = Join-Path $ragLocal 'production.json'
$ragUrl = 'http://127.0.0.1:18080'
$ragLogDir = Join-Path $ragLocal 'logs'

function Wait-UntilReady($description, $timeout, [scriptblock]$check) {
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    do {
        if (& $check) { return }
        Start-Sleep -Seconds 2
    } while ($timer.Elapsed.TotalSeconds -lt $timeout)
    throw "$description did not become ready. Check $ragLogDir."
}

function Test-KnowledgeApi {
    try {
        $health = Invoke-RestMethod "$ragUrl/api/v1/health" -TimeoutSec 2
        if ($health.service -ne 'rag-api' -or $health.status -ne 'ok') { return $false }
        $page = Invoke-WebRequest $ragUrl -UseBasicParsing -TimeoutSec 2
        return $page.Content.Contains('src="/assets/')
    } catch {
        return $false
    }
}

function Start-KnowledgeProcess($name, $commandArguments) {
    $output = Join-Path $ragLogDir "$name.log"
    $errors = Join-Path $ragLogDir "$name.err.log"
    Start-Process -FilePath $ragPython -ArgumentList $commandArguments -WorkingDirectory $ragProjectRoot `
        -RedirectStandardOutput $output -RedirectStandardError $errors -WindowStyle Hidden -PassThru
}

$ragLaunchLock = [System.Threading.Mutex]::new($false, 'Local\RagKnowledgeBase-18080')
$ragLockHeld = $false
try {
    try {
        $ragLockHeld = $ragLaunchLock.WaitOne(0)
    } catch [System.Threading.AbandonedMutexException] {
        $ragLockHeld = $true
    }
    if (-not $ragLockHeld) {
        Write-Host 'Knowledge Base is already starting.'
        exit 0
    }

    foreach ($required in @($ragPython, $env:RAG_CONFIG_FILE, 'apps/web/dist/index.html')) {
        if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
            throw "Required file is missing: $required"
        }
    }
    New-Item -ItemType Directory -Force -Path $ragLogDir | Out-Null

    $desktop = 'D:\download\Docker\Docker Desktop.exe'
    $docker = Get-Command docker.exe -ErrorAction SilentlyContinue
    if ($docker) { $docker = $docker.Source } else {
        $docker = Join-Path (Split-Path -Parent $desktop) 'resources\bin\docker.exe'
    }
    if (-not (Test-Path -LiteralPath $docker -PathType Leaf)) { throw 'Docker CLI was not found.' }

    $dockerReady = {
        & $docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
        $LASTEXITCODE -eq 0
    }
    if (-not (& $dockerReady)) {
        if (-not (Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue)) {
            if (-not (Test-Path -LiteralPath $desktop)) {
                throw 'Docker Desktop was not found. Start your local Docker Engine and retry.'
            }
            Start-Process -FilePath $desktop -WindowStyle Hidden
        }
        Write-Host 'Waiting for Docker...'
        Wait-UntilReady 'Docker Engine' 120 $dockerReady
    }

    Write-Host 'Starting MySQL, Redis, Qdrant and object storage...'
    & $docker start campus-mysql
    if ($LASTEXITCODE -ne 0) { throw 'Could not start the existing campus-mysql container.' }
    & $docker compose -f infra/compose.yaml up -d --wait --wait-timeout 90 redis qdrant object-store
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose could not start the knowledge base dependencies.' }
    Wait-UntilReady 'MySQL' 45 {
        & $ragPython -c 'from rag_api.db import get_engine; get_engine().connect().close()' 2>$null
        $LASTEXITCODE -eq 0
    }

    if (-not (Test-KnowledgeApi)) {
        Write-Host 'Starting Web and API...'
        $api = Start-KnowledgeProcess 'launch-api' @('-m', 'uvicorn', 'scripts.serve_knowledge:app',
            '--host', '127.0.0.1', '--port', '18080', '--no-access-log')
        Wait-UntilReady 'Web and API' 45 {
            if ($api.HasExited) { throw "Web and API exited. Check $ragLogDir\launch-api.err.log." }
            Test-KnowledgeApi
        }
    }

    $workerStatePath = Join-Path $ragLocal 'launch-worker.json'
    $worker = $null
    if (Test-Path -LiteralPath $workerStatePath) {
        try {
            $savedWorker = Get-Content -Raw -LiteralPath $workerStatePath | ConvertFrom-Json
            $worker = Get-Process -Id $savedWorker.id -ErrorAction SilentlyContinue
            if ($worker -and $worker.StartTime.ToUniversalTime().Ticks.ToString() -ne $savedWorker.started) {
                $worker = $null
            }
        } catch { $worker = $null }
    }
    if (-not $worker) {
        Write-Host 'Starting the ingestion worker...'
        $worker = Start-KnowledgeProcess 'launch-worker' @('-m', 'rag_api.ingestion.runner')
        @{ id = $worker.Id; started = $worker.StartTime.ToUniversalTime().Ticks.ToString() } |
            ConvertTo-Json | Set-Content -LiteralPath $workerStatePath -Encoding UTF8
    }
    Wait-UntilReady 'Ingestion worker' 45 {
        if ($worker.HasExited) { throw "Worker exited. Check $ragLogDir\launch-worker.err.log." }
        & $ragPython -c 'from rag_api.ingestion.tasks import celery_app; raise SystemExit(not celery_app.control.inspect(timeout=2).ping())' 2>$null
        $LASTEXITCODE -eq 0
    }

    Write-Host "Knowledge Base is ready at $ragUrl"
    if (-not $NoBrowser) { Start-Process $ragUrl }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
} finally {
    if ($ragLockHeld) { $ragLaunchLock.ReleaseMutex() }
    $ragLaunchLock.Dispose()
}
