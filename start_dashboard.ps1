# Installs or updates club-organizer on the Desktop, tests it and opens the dashboard.
# Safe to run again: your club data and keys are kept. Keep this window open while you use it. Ctrl+C stops it.
$Desktop   = [Environment]::GetFolderPath("Desktop")
$Downloads = Join-Path $env:USERPROFILE "Downloads"
$Project   = Join-Path $Desktop "club-organizer"
$Port      = 8070

function Green($Text) { Write-Host "GREEN  $Text" -ForegroundColor Green }
function Red($Text)   { Write-Host "RED    $Text" -ForegroundColor Red; exit 1 }
function Check($Text) { if ($LASTEXITCODE -ne 0) { Red "$Text failed" } else { Green $Text } }

# 1. Stop an older dashboard of this project that still holds the port
$Old = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($Old) { $Old | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }; Start-Sleep -Seconds 2 }

# 2. Find the zip, wherever the browser saved it
Add-Type -AssemblyName System.IO.Compression.FileSystem
$Places = @($Downloads, $Desktop, [Environment]::GetFolderPath("MyDocuments"), $PSScriptRoot)
if ($env:OneDrive) { $Places += Join-Path $env:OneDrive "Downloads" }
$Places = @($Places | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique)
function Test-Zip($File) {
    try {
        $Archive = [System.IO.Compression.ZipFile]::OpenRead($File)
        try { return [bool]($Archive.Entries | Where-Object { $_.FullName -eq "club-organizer/run.py" }) }
        finally { $Archive.Dispose() }
    }
    catch { return $false }
}
$Zips = @()
foreach ($Place in $Places) { $Zips += @(Get-ChildItem -LiteralPath $Place -Filter "club-organizer*.zip" -File -ErrorAction SilentlyContinue) }
$Zips = @($Zips | Sort-Object LastWriteTime -Descending)
$Zip  = $Zips | Where-Object { Test-Zip $_.FullName } | Select-Object -First 1
if ($Zip) {
    Write-Host "       using $($Zip.FullName)"
    try { Expand-Archive -LiteralPath $Zip.FullName -DestinationPath $Desktop -Force -ErrorAction Stop }
    catch { Red "the zip could not be unpacked: $_" }
    $Zips | Remove-Item -Force -ErrorAction SilentlyContinue
}
elseif (-not (Test-Path -LiteralPath (Join-Path $Project "run.py"))) {
    Write-Host "I looked in:"; $Places | ForEach-Object { Write-Host "       $_" }
    Red "club-organizer.zip is missing. Download it from the chat, then run the same command again"
}
Set-Location -LiteralPath $Project
Green "project files are in $Project"

# 3. Python environment, kept outside OneDrive so its files are not synced
$VenvDir = Join-Path $env:LOCALAPPDATA "club-organizer\venv"
$Python  = Join-Path $VenvDir "Scripts\python.exe"
$env:PIP_DEFAULT_TIMEOUT = "300"
$env:PIP_RETRIES = "10"
if (-not (Test-Path $Python)) {
    New-Item -ItemType Directory -Path (Split-Path $VenvDir) -Force | Out-Null
    $Found = $null
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($V in "3.12", "3.13", "3.11", "3.10") { & py "-$V" -c "pass" 2>$null; if ($LASTEXITCODE -eq 0) { $Found = $V; break } }
    }
    if ($Found) { & py "-$Found" -m venv "$VenvDir" }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { & python -m venv "$VenvDir" }
    else { Red "Python was not found. Install Python 3.12 from python.org and run this again" }
    Check "virtual environment"
}
for ($Try = 1; $Try -le 3; $Try++) {
    Write-Host "Installing packages, attempt $Try of 3."
    & $Python -m pip install --disable-pip-version-check -q -r requirements.txt
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep -Seconds 10
}
Check "packages"

# 4. OR-Tools, the stronger scheduler. About 25 MB. If it cannot load, a backup scheduler is used.
& $Python -c "from ortools.sat.python import cp_model" 2>$null
if ($LASTEXITCODE -ne 0 -and -not (Test-Path -LiteralPath (Join-Path $Project "data\ortools_blocked.txt"))) {
    Write-Host "Installing OR-Tools. This runs only once."
    & $Python -m pip install --disable-pip-version-check -q ortools
    & $Python -c "from ortools.sat.python import cp_model" 2>$null
}
if ($LASTEXITCODE -eq 0) { Green "OR-Tools scheduler" }
else {
    # Windows security rules on this computer block OR-Tools. Removing it avoids the warning on every start.
    & $Python -m pip uninstall -y -q ortools 2>$null
    New-Item -ItemType Directory -Path (Join-Path $Project "data") -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $Project "data\ortools_blocked.txt") -Value "OR-Tools was blocked by Windows on this computer."
    Write-Host "       OR-Tools is blocked on this computer, so the backup scheduler is used. It follows the same rules." -ForegroundColor Yellow
}

# 5. Automatic tests, all offline
& $Python -m pytest -q
Check "automatic tests"

# 6. Demo club, only when the club is still empty
& $Python run.py demo
Check "club data"

# 7. Start the dashboard and test it while it runs
$Server = Start-Process $Python -ArgumentList "run.py dashboard --port $Port" -WorkingDirectory $Project -NoNewWindow -PassThru
try {
    & $Python run.py check --port $Port
    if ($LASTEXITCODE -ne 0) { Write-Host "       Some checks are red. Send the red lines in the chat." -ForegroundColor Yellow }
    else { Green "all checks" }
    $Keep = Join-Path $Project "start_dashboard.ps1"
    if ($PSCommandPath -and $PSCommandPath -ne $Keep) { Copy-Item -LiteralPath $PSCommandPath -Destination $Keep -Force }
    Get-ChildItem -LiteralPath $Downloads -File -Filter "Organizer_setup*.ps1" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
    Green "dashboard is ready at http://127.0.0.1:$Port"
    Start-Process "http://127.0.0.1:$Port"
    Write-Host "Keep this window open. Press Ctrl+C to stop the dashboard."
    Wait-Process -Id $Server.Id
}
finally { if (-not $Server.HasExited) { Stop-Process -Id $Server.Id -Force } }
