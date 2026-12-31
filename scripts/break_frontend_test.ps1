param(
    [switch]$Restore
)

$ErrorActionPreference = "Stop"

if ($Restore) {
    Write-Host "Restoring healthy frontend build (relative /api/)..."
    $env:WEB_API_BASE_URL = ""
    $env:ALLOW_UNSAFE_BUNDLE = "false"
} else {
    Write-Host "Breaking frontend API address to http://localhost:9999 for incident alert drill..."
    $env:WEB_API_BASE_URL = "http://localhost:9999"
    $env:ALLOW_UNSAFE_BUNDLE = "true"
}

$envArgs = if (Test-Path ".env") { @("--env-file", ".env") } else { @() }
$composeArgs = $envArgs + @("-f", "infra/docker-compose.yml", "--profile", "synthetic", "up", "-d", "--build", "nginx", "synthetic-probe")

if (Get-Command docker-compose -ErrorAction SilentlyContinue) {
    docker-compose @composeArgs
} else {
    docker compose @composeArgs
}

Write-Host "Watch Prometheus alerts at http://127.0.0.1:9090/alerts"
Write-Host "Expected alert within ~3-5 minutes when broken: SyntheticGenerateCheckFailing"
