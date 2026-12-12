# Ship Gate laptop installer for Windows, served by a Ship Gate service. Run it with:
#   irm <your gate>/install.ps1 | iex
# It downloads the shipgate command and the npm install guard from that same service, checks every file
# against the service's SHA-256 manifest, and installs them in ~\.shipgate. It needs no admin rights, runs
# nothing else from the network, and writes nothing outside ~\.shipgate. It adds ~\.shipgate\bin to your user
# PATH only after you say yes; without a terminal to ask in, it prints what to add. Safe to run again.
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072

$Gate = "__SHIPGATE_API_URL__"
$Dest = Join-Path $HOME ".shipgate"
$Files = @("shipgate.py", "shipgate_connect.py", "guard/package.json", "guard/bin/npm.js", "guard/bin/npx.js", "guard/lib/guard.js")

# Only https, or plain http to this machine. Checked before anything is downloaded.
if ($Gate -notmatch '^(https://[A-Za-z0-9.:_~%\[\]-]+(/[A-Za-z0-9./_~%-]*)?|http://(127\.0\.0\.1|localhost)(:[0-9]+)?)$') {
    throw "Ship Gate install stopped: the gate address $Gate is not https, so nothing was downloaded"
}

$Py = $null
foreach ($candidate in @("py", "python", "python3")) {
    if (-not (Get-Command $candidate -ErrorAction SilentlyContinue)) { continue }
    $pre = @()
    if ($candidate -eq "py") { $pre = @("-3") }
    try { $exe = & $candidate @pre -c "import sys; print(sys.executable if sys.version_info >= (3, 10) else '')" 2>$null } catch { $exe = $null }
    if ($LASTEXITCODE -eq 0 -and $exe) { $Py = "$exe".Trim(); break }
}
if (-not $Py) { throw "Ship Gate install stopped: Python 3.10 or newer is needed (python.org or the py launcher)" }

Write-Host "Installing Ship Gate from $Gate into $Dest"
$Stage = Join-Path $Dest ".download"
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
New-Item -ItemType Directory -Force -Path $Stage | Out-Null
try {
    $Manifest = Invoke-RestMethod -UseBasicParsing "$Gate/install/manifest.json"
    foreach ($f in $Files) {
        $out = Join-Path $Stage $f
        New-Item -ItemType Directory -Force -Path (Split-Path $out) | Out-Null
        Invoke-WebRequest -UseBasicParsing -Uri "$Gate/install/$f" -OutFile $out
    }
    # Every file must match the manifest before any of them is put in place.
    foreach ($f in $Files) {
        $got = (Get-FileHash -Algorithm SHA256 (Join-Path $Stage $f)).Hash.ToLower()
        if ($got -ne $Manifest.files.$f) { throw "Ship Gate install stopped: $f did not match the manifest, so nothing was installed" }
    }
    foreach ($f in $Files) {
        if ($f.StartsWith("guard/")) { $to = Join-Path $Dest $f } else { $to = Join-Path (Join-Path $Dest "bin") $f }
        New-Item -ItemType Directory -Force -Path (Split-Path $to) | Out-Null
        Move-Item -Force (Join-Path $Stage $f) $to
    }
} finally {
    Remove-Item -Recurse -Force $Stage -ErrorAction SilentlyContinue
}

# setup stores the gate address (never a key) and writes shipgate.cmd and the guard's npm.cmd and npx.cmd.
# It asks before it changes your user PATH.
& $Py (Join-Path $Dest "bin\shipgate.py") setup --api-url $Gate --path
if ($LASTEXITCODE -ne 0) { throw "Ship Gate install stopped: setup did not finish" }

Write-Host ""
Write-Host "Done. Next, in a new terminal:"
Write-Host "  shipgate connect https://github.com/OWNER/REPO    (needs the gh command, signed in)"
Write-Host "  shipgate guard on                                 (npm and npx ask the gate first)"
