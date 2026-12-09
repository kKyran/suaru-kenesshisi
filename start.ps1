# Starts the NDVI service and the Spring Boot backend. Press Ctrl+C to stop both.
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$ndviDir = Join-Path $root "ndvi-service"
$backendDir = Join-Path $root "backend"
$python = Join-Path $ndviDir ".venv\Scripts\python.exe"

if (-not $env:JAVA_HOME) {
    $jdk = Get-ChildItem (Join-Path $HOME ".jdks") -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $jdk) { throw "JDK 21+ was not found. Install it or set JAVA_HOME." }
    $env:JAVA_HOME = $jdk.FullName
}

if (-not (Test-Path $python)) {
    Write-Host "Creating the Python environment for the NDVI service..."
    & python -m venv (Join-Path $ndviDir ".venv")
    if ($LASTEXITCODE -ne 0) { throw "Could not create the Python environment." }
}
# Re-run on every start so packages added later (e.g. scikit-learn for the ML model) get installed.
& $python -m pip install -q --disable-pip-version-check -r (Join-Path $ndviDir "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Could not install the Python packages." }

$ndvi = Start-Process -FilePath $python `
    -ArgumentList "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8001", "--log-level", "warning" `
    -WorkingDirectory $ndviDir -NoNewWindow -PassThru

try {
    Set-Location $backendDir
    Write-Host "Open http://localhost:8000 when the backend has started."
    & (Join-Path $backendDir "mvnw.cmd") -q spring-boot:run
}
finally {
    if (-not $ndvi.HasExited) { Stop-Process -Id $ndvi.Id -Force }
}
