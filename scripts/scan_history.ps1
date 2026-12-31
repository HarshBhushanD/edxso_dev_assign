$ErrorActionPreference = "Stop"

if (-not (Get-Command gitleaks -ErrorAction SilentlyContinue)) {
    Write-Error "gitleaks is not installed. Run via Docker instead: docker run --rm -v `${PWD}:/repo zricethezav/gitleaks:latest detect --source=/repo --config=/repo/.gitleaks.toml --verbose"
    exit 1
}

gitleaks detect --source . --config .gitleaks.toml --verbose
