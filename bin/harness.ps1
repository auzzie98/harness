$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try { $Host.UI.RawUI.WindowTitle = "Harness" } catch {}
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$CliScript = Join-Path $ScriptDir "harness_cli.py"

$PyExe = $null
$PyArgs = @()
# Same floor as Harness.bat: older interpreters cannot run the CLI.
$Probe = "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"

if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 -c $Probe *> $null
    if ($LASTEXITCODE -eq 0) {
        $PyExe = "py"
        $PyArgs = @("-3")
    }
}
if (-not $PyExe -and (Get-Command python -ErrorAction SilentlyContinue)) {
    & python -c $Probe *> $null
    if ($LASTEXITCODE -eq 0) {
        $PyExe = "python"
    }
}
if (-not $PyExe -and (Get-Command python3 -ErrorAction SilentlyContinue)) {
    & python3 -c $Probe *> $null
    if ($LASTEXITCODE -eq 0) {
        $PyExe = "python3"
    }
}

if (-not $PyExe) {
    Write-Error "Python 3.10 or newer not found. Run Harness.bat or install Python 3 from https://www.python.org/downloads/"
    exit 1
}

& $PyExe @PyArgs $CliScript @args
exit $LASTEXITCODE
