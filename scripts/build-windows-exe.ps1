<#
.SYNOPSIS
    Optional packager to build a standalone Harness.exe on Windows via PyInstaller.

.DESCRIPTION
    Run from PowerShell inside the Harness directory:
        powershell -ExecutionPolicy Bypass -File scripts\build-windows-exe.ps1
    Requires Python 3 and pip. Outputs .\Harness.exe.
#>

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Workspace = Split-Path -Parent $ScriptDir
Set-Location $Workspace

python -m pip show pyinstaller *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing PyInstaller..."
    python -m pip install --upgrade pyinstaller
}

$IconArgs = @()
$PngPath = Join-Path $Workspace "assets\harness.png"
$IcoPath = Join-Path $Workspace "assets\harness.ico"

if (Test-Path $IcoPath) {
    $IconArgs = @("--icon", $IcoPath)
    Write-Host "Using existing icon: assets\harness.ico"
} elseif (Test-Path $PngPath) {
    python -c "import sys; from PIL import Image; Image.open(sys.argv[1]).save(sys.argv[2], format='ICO', sizes=[(256,256),(128,128),(64,64),(48,48),(32,32),(16,16)])" $PngPath $IcoPath *> $null
    if ($LASTEXITCODE -eq 0 -and (Test-Path $IcoPath)) {
        $IconArgs = @("--icon", $IcoPath)
        Write-Host "Converted assets\harness.png -> assets\harness.ico"
    } else {
        Write-Host "NOTE: Pillow not installed; building without custom .ico icon."
    }
}

$Entry = Join-Path $Workspace "bin\harness_cli.py"
$PathsArg = Join-Path $Workspace "bin"

Write-Host "Building Harness.exe..."
python -m PyInstaller `
    --onefile `
    --console `
    --name Harness `
    --paths $PathsArg `
    --distpath $Workspace `
    --workpath (Join-Path $env:TEMP "harness-build") `
    --specpath (Join-Path $env:TEMP "harness-build") `
    @IconArgs `
    $Entry

if ($LASTEXITCODE -ne 0) {
    Write-Error "PyInstaller build failed."
    exit $LASTEXITCODE
}

Write-Host "Done: $(Join-Path $Workspace 'Harness.exe')"
