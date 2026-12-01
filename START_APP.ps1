param([string]$PythonPath, [int]$Port = 8501, [switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not $PythonPath) {
    $localSetting = Join-Path $PSScriptRoot '.python-runtime.local'
    if (Test-Path -LiteralPath $localSetting) {
        $PythonPath = (Get-Content -LiteralPath $localSetting -Raw).Trim()
    } elseif (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.venv\Scripts\python.exe')) {
        $PythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    } else {
        throw 'Run uv sync --frozen to prepare this checkout, or supply -PythonPath pointing to an existing Python environment.'
    }
}
if (-not (Test-Path -LiteralPath $PythonPath)) {
    throw 'Configured Python was not found. Supply -PythonPath pointing to an existing environment. No packages have been installed.'
}
if ($CheckOnly) {
    & $PythonPath -c "import http.server, agents.diary_assessment, controllers.web_server; print('Interpreter and NutriGapLookup application imports verified.')"
    exit $LASTEXITCODE
}
& $PythonPath app.py --host 127.0.0.1 --port $Port
