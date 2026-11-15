[CmdletBinding()]
param(
    [int]$ApiPort = 18142,
    [int]$WebPort = 13142,
    [ValidateRange(1, 8)][int]$OllamaCpus = 4,
    [string]$ModelCacheOverlay,
    [switch]$KeepStack
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$workspace = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
Push-Location $workspace
$id = [guid]::NewGuid()
$project = 'atlas-m12-' + $id.ToString('N').Substring(0, 12)
$origin = "http://localhost:$WebPort"
$substitutions = @{
    ATLAS_M08_STACK_ID = $id.ToString()
    ATLAS_M08_STACK_HEX = $id.ToString('N')
    ATLAS_M08_API_PORT = $ApiPort.ToString()
    ATLAS_M08_WEB_PORT = $WebPort.ToString()
    ATLAS_M08_OLLAMA_CPUS = $OllamaCpus.ToString()
    ATLAS_CORS_ORIGINS = ConvertTo-Json -InputObject @($origin) -Compress
    NEXT_PUBLIC_API_URL = "$origin/api/atlas"
    ATLAS_API_INTERNAL_URL = 'http://api:8000'
}
$previous = @{}
$compose = @('-p', $project, '-f', 'docker-compose.yml', '-f', 'infra/compose.m08.yml')
if ($ModelCacheOverlay) { $compose += @('-f', $ModelCacheOverlay) }
$compose += @('--profile', 'llm')
$artifacts = ".tmp/$project"
try {
    foreach ($name in $substitutions.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name, $substitutions[$name])
    }
    New-Item -ItemType Directory -Force $artifacts | Out-Null
    $fixture = "$artifacts/rfc9110.html"
    Invoke-WebRequest 'https://www.rfc-editor.org/rfc/rfc9110.html' -OutFile $fixture
    $sha = (git rev-parse HEAD).Trim()
    $dirty = if (git status --porcelain) { 'yes' } else { 'no' }
    $cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name)
    docker compose @compose up --build -d --wait --wait-timeout 300 api web worker recovery indexer reranker research-worker ollama
    $marker = Invoke-RestMethod "$origin/api/atlas/test/research-stack"
    if ($marker.stack_id -ne $id.ToString()) { throw 'The frontend targets a different API' }
    $PSNativeCommandUseErrorActionPreference = $false
    docker compose @compose exec -T ollama ollama show qwen3.5:4b-q4_K_M *> $null
    $modelCached = $LASTEXITCODE -eq 0
    $PSNativeCommandUseErrorActionPreference = $true
    if (!$modelCached) { docker compose @compose exec -T ollama ollama pull qwen3.5:4b-q4_K_M }
    $pg = (docker compose @compose exec -T db psql -U atlas -d atlas -Atc 'SELECT system_identifier FROM pg_catalog.pg_control_system()').Trim()
    $redis = ((docker compose @compose exec -T redis redis-cli INFO server |
        Select-String '^run_id:').Line -replace '^run_id:', '').Trim()
    docker compose @compose cp $fixture api:/tmp/rfc9110.html
    $PSNativeCommandUseErrorActionPreference = $false
    $benchmarkArgs = @(
        '--proxy', 'http://web:3000/api/atlas', '--api-url', 'http://localhost:8000',
        '--origin', $origin, '--stack-id', $id.ToString(), '--postgres-id', $pg,
        '--redis-id', $redis, '--rfc-html', '/tmp/rfc9110.html', '--commit', $sha,
        '--dirty', $dirty, '--ollama-cpus', $OllamaCpus, '--cpu-description', $cpu
    )
    docker compose @compose exec -T api python -m scripts.benchmark_m12 @benchmarkArgs --output /tmp/m12-report.json
    $benchmarkStatus = $LASTEXITCODE
    $PSNativeCommandUseErrorActionPreference = $true
    docker compose @compose cp api:/tmp/m12-report.json "$artifacts/report.json"
    Write-Output "Report: $artifacts/report.json"
    try {
        docker compose @compose stop reranker
        $PSNativeCommandUseErrorActionPreference = $false
        docker compose @compose exec -T api python -m scripts.benchmark_m12 @benchmarkArgs --fallback-expect fallback --output /tmp/m12-fallback.json
        $fallbackStatus = $LASTEXITCODE
        $PSNativeCommandUseErrorActionPreference = $true
        docker compose @compose cp api:/tmp/m12-fallback.json "$artifacts/fallback.json"
    } finally {
        $PSNativeCommandUseErrorActionPreference = $true
        docker compose @compose up -d --no-deps --wait --wait-timeout 120 reranker
    }
    $PSNativeCommandUseErrorActionPreference = $false
    docker compose @compose exec -T api python -m scripts.benchmark_m12 @benchmarkArgs --fallback-expect applied --output /tmp/m12-recovered.json
    $recoveryStatus = $LASTEXITCODE
    $PSNativeCommandUseErrorActionPreference = $true
    docker compose @compose cp api:/tmp/m12-recovered.json "$artifacts/recovered.json"
    $fallbackEvents = @(docker compose @compose logs --no-log-prefix api |
        Select-String '"event": "reranking".*"outcome": "fallback"').Count
    @{ reranking_fallback_events = $fallbackEvents } | ConvertTo-Json |
        Set-Content "$artifacts/degradation-telemetry.json"
    if ($benchmarkStatus -or $fallbackStatus -or $recoveryStatus -or !$fallbackEvents) {
        throw "Benchmark gate failed. See $artifacts"
    }
} finally {
    $PSNativeCommandUseErrorActionPreference = $false
    docker compose @compose ps -a | Set-Content "$artifacts/services.txt"
    if (!$KeepStack) { docker compose @compose down }
    else { Write-Output "Disposable project: $project, frontend: $origin" }
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name]) }
    Pop-Location
}
