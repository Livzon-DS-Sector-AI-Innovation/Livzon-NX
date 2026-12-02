$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$backendDirectory = Join-Path $projectRoot 'dazah-backend'
$frontendDirectory = Join-Path $projectRoot 'dazah-frontend'

Push-Location -LiteralPath $backendDirectory
try {
  uv run --no-sync python scripts/export_openapi.py
  if ($LASTEXITCODE -ne 0) { throw "Backend OpenAPI export failed (exit $LASTEXITCODE)." }
}
finally {
  Pop-Location
}

$previousBackendSpecPath = $env:BACKEND_SPEC_PATH
Push-Location -LiteralPath $frontendDirectory
try {
  $env:BACKEND_SPEC_PATH = Join-Path $backendDirectory 'openapi.json'
  node scripts/generate-api.mjs
  if ($LASTEXITCODE -ne 0) { throw "Frontend API generation failed (exit $LASTEXITCODE)." }
}
finally {
  $env:BACKEND_SPEC_PATH = $previousBackendSpecPath
  Pop-Location
}

Write-Host ""
Write-Host "OpenAPI spec and frontend generated types are up to date."
