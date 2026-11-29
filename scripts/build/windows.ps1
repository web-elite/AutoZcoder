# windows.ps1 - package the Veyra AI Gateway desktop client as a single .exe
#
#   .\scripts\build\windows.ps1              build
#   .\scripts\build\windows.ps1 -Clean       wipe .local/build/ .local/dist/ first
#   .\scripts\build\windows.ps1 -Console     keep a console window (useful for debugging)
#
# Output: .\.local\dist\Veyra.exe   (~single file, no Python needed to run)

[CmdletBinding()]
param(
    [switch]$Clean,
    [switch]$Console
)

$ErrorActionPreference = "Stop"
$Here = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
Set-Location $Here

Write-Host "Veyra - Windows desktop build" -ForegroundColor Cyan
Write-Host "  workdir: $Here"

if ($Clean) {
    foreach ($d in @(".local\build", ".local\dist")) {
        $buildTarget = [System.IO.Path]::GetFullPath((Join-Path $Here $d))
        $buildRoot = [System.IO.Path]::GetFullPath($Here).TrimEnd('\') + '\'
        if (-not $buildTarget.StartsWith($buildRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Refusing to clean a path outside this project"
        }
        if (Test-Path -LiteralPath $buildTarget) { Remove-Item -LiteralPath $buildTarget -Recurse -Force }
    }
}

# Bootstrap every build prerequisite locally. No admin rights or global package
# installations are required; all tools live under .local/tools and .venv.
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$nativeArchitecture = $env:PROCESSOR_ARCHITECTURE
if ($env:PROCESSOR_ARCHITEW6432) { $nativeArchitecture = $env:PROCESSOR_ARCHITEW6432 }
if (-not [Environment]::Is64BitOperatingSystem -or [IntPtr]::Size -ne 8 -or $nativeArchitecture -ne "AMD64") {
    throw "Veyra Windows builds currently require 64-bit PowerShell on 64-bit Windows (x64). Open the x64 PowerShell and retry."
}

$toolRoot = Join-Path $Here ".local\tools"
$downloadRoot = Join-Path $toolRoot "downloads"
New-Item -ItemType Directory -Force -Path $downloadRoot | Out-Null

function Save-VerifiedDownload {
    param(
        [Parameter(Mandatory=$true)][string]$Url,
        [Parameter(Mandatory=$true)][string]$Destination,
        [Parameter(Mandatory=$true)][string]$Sha256
    )
    $parent = Split-Path -Parent $Destination
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    if (Test-Path -LiteralPath $Destination) {
        Remove-Item -LiteralPath $Destination -Force
    }
    Write-Host "  downloading $([IO.Path]::GetFileName($Destination))..." -ForegroundColor Yellow
    try {
        Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing
    } catch {
        Remove-Item -LiteralPath $Destination -Force -ErrorAction SilentlyContinue
        throw "Download failed from $Url. Check your internet/proxy connection. $($_.Exception.Message)"
    }
    $actual = (Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $Sha256.ToLowerInvariant()) {
        Remove-Item -LiteralPath $Destination -Force -ErrorAction SilentlyContinue
        throw "SHA-256 verification failed for $Url. Expected $Sha256, received $actual"
    }
}

# Run probe commands through System.Diagnostics.Process rather than PowerShell's
# native-command pipeline. Older Windows PowerShell versions can turn harmless
# stderr from py.exe ("No suitable Python runtime found") into a terminating
# NativeCommandError when ErrorActionPreference is Stop.
function Invoke-CapturedProcess {
    param(
        [Parameter(Mandatory=$true)][string]$FilePath,
        [Parameter(Mandatory=$true)][string]$Arguments
    )
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $FilePath
    $startInfo.Arguments = $Arguments
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true

    $process = New-Object System.Diagnostics.Process
    try {
        $process.StartInfo = $startInfo
        if (-not $process.Start()) {
            return [pscustomobject]@{ ExitCode = 1; StdOut = ""; StdErr = "Process did not start" }
        }
        $stdout = $process.StandardOutput.ReadToEnd()
        $stderr = $process.StandardError.ReadToEnd()
        $process.WaitForExit()
        return [pscustomobject]@{
            ExitCode = $process.ExitCode
            StdOut = $stdout
            StdErr = $stderr
        }
    } catch {
        return [pscustomobject]@{ ExitCode = 1; StdOut = ""; StdErr = $_.Exception.Message }
    } finally {
        $process.Dispose()
    }
}

function Get-PythonBuildRuntime {
    param([string]$Executable)

    if (-not $Executable -or -not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
        return $null
    }

    # Accept supported stable CPython lines used by the current dependency set.
    # This intentionally probes the interpreter, not just a WindowsApps alias.
    $probe = Invoke-CapturedProcess -FilePath $Executable -Arguments '-c "import sys; print(str(sys.version_info.major)+''.''+str(sys.version_info.minor)); print(sys.executable)"'
    if ($probe.ExitCode -ne 0) { return $null }

    $lines = @($probe.StdOut -split "\r?\n" | Where-Object { $_.Trim() })
    if ($lines.Count -lt 2 -or $lines[0].Trim() -notmatch '^3\.(12|13|14|15)$') {
        return $null
    }

    $runtimePath = $lines[1].Trim()
    if (-not $runtimePath) { $runtimePath = $Executable }
    return [pscustomobject]@{
        Executable = $runtimePath
        Version = $lines[0].Trim()
    }
}

function Test-WebView2Runtime {
    $client = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    $keys = @(
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\$client",
        "HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$client",
        "HKCU:\Software\Microsoft\EdgeUpdate\Clients\$client"
    )
    foreach ($key in $keys) {
        $entry = Get-ItemProperty -LiteralPath $key -Name pv -ErrorAction SilentlyContinue
        if ($entry -and $entry.pv) {
            try {
                if ([version]$entry.pv -gt [version]"0.0.0.0") { return $true }
            } catch {}
        }
    }
    return $false
}

# 1) Find a real, compatible Python runtime before installing anything.
# Prefer the project's venv, then explicit Python commands, then the legacy
# launcher. WindowsApps aliases are accepted only when a real interpreter
# successfully executes a version probe.
$venvDir = Join-Path $Here ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
$py = $null
$systemPython = $null
$pythonInfo = $null

$pythonCandidates = @()
if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
    $pythonCandidates += $venvPython
}
foreach ($commandName in @("python.exe", "python3.exe", "python3.15.exe", "python3.14.exe", "python3.13.exe", "python3.12.exe")) {
    foreach ($command in @(Get-Command $commandName -All -ErrorAction SilentlyContinue)) {
        if ($command.Source) { $pythonCandidates += $command.Source }
    }
}

# Check common per-user installation locations even if PATH/App Execution
# Aliases are stale or point to a different Python line.
$pythonCandidates += @(
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python315\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Python\bin\python3.15.exe"),
    (Join-Path $env:LOCALAPPDATA "Python\bin\python3.14.exe"),
    (Join-Path $env:LOCALAPPDATA "Python\bin\python3.13.exe"),
    (Join-Path $env:LOCALAPPDATA "Python\bin\python3.12.exe")
)

$detectedRuntimes = @()
foreach ($candidate in ($pythonCandidates | Select-Object -Unique)) {
    $info = Get-PythonBuildRuntime -Executable $candidate
    if ($info) { $detectedRuntimes += $info }
}

if ($detectedRuntimes.Count -gt 0) {
    # Prefer the highest compatible version found.
    $pythonInfo = $detectedRuntimes |
        Sort-Object @{Expression={ [version]($_.Version + ".0") }; Descending=$true} |
        Select-Object -First 1
    $systemPython = $pythonInfo.Executable
    Write-Host "  Python : found working Python $($pythonInfo.Version) at $systemPython" -ForegroundColor Green
}

if (-not $systemPython) {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        foreach ($requested in @("3.15", "3.14", "3.13", "3.12")) {
            # Legacy py.exe may return 103 when a requested version is absent.
            # Capture that status; it is a discovery miss, not a build failure.
            $launcherArgs = '-{0} -c "import sys; print(sys.executable)"' -f $requested
            $launcherProbe = Invoke-CapturedProcess -FilePath $launcher.Source -Arguments $launcherArgs
            if ($launcherProbe.ExitCode -eq 0) {
                $candidate = ($launcherProbe.StdOut -split "\r?\n" | Select-Object -First 1).Trim()
                $info = Get-PythonBuildRuntime -Executable $candidate
                if ($info) {
                    $systemPython = $info.Executable
                    $pythonInfo = $info
                    break
                }
            }
        }
    }
}

if (-not $systemPython) {
    # CPython's official NuGet package is intended for build/CI scenarios and
    # avoids the interactive Python Install Manager / launcher exit-code path.
    $pythonVersion = "3.15.2"
    $pythonHome = Join-Path $toolRoot "python-$pythonVersion"
    $localPython = Join-Path $pythonHome "tools\python.exe"

    $localInfo = Get-PythonBuildRuntime -Executable $localPython
    if ($localInfo) {
        $systemPython = $localInfo.Executable
        $pythonInfo = $localInfo
        Write-Host "  Python : reusing local CPython NuGet runtime $($localInfo.Version)" -ForegroundColor Green
    } else {
        $nugetPackage = Join-Path $downloadRoot "python.$pythonVersion.nupkg"
        $nugetZip = Join-Path $downloadRoot "python.$pythonVersion.zip"
        $nugetHash = Join-Path $downloadRoot "python.$pythonVersion.nupkg.sha512"
        $nugetUrl = "https://api.nuget.org/v3-flatcontainer/python/$pythonVersion/python.$pythonVersion.nupkg"
        $nugetHashUrl = "$nugetUrl.sha512"

        Write-Host "  downloading official CPython $pythonVersion build package from NuGet..." -ForegroundColor Yellow
        Invoke-WebRequest -Uri $nugetUrl -OutFile $nugetPackage -UseBasicParsing
        Invoke-WebRequest -Uri $nugetHashUrl -OutFile $nugetHash -UseBasicParsing

        $expectedHash = (Get-Content -LiteralPath $nugetHash -Raw).Trim()
        try {
            $expectedBytes = [Convert]::FromBase64String($expectedHash)
        } catch {
            throw "NuGet returned an invalid SHA-512 checksum for CPython $pythonVersion."
        }
        $expectedHex = ([BitConverter]::ToString($expectedBytes)).Replace("-", "").ToLowerInvariant()
        $actualHex = (Get-FileHash -LiteralPath $nugetPackage -Algorithm SHA512).Hash.ToLowerInvariant()
        if ($actualHex -ne $expectedHex) {
            Remove-Item -LiteralPath $nugetPackage -Force -ErrorAction SilentlyContinue
            throw "CPython NuGet SHA-512 verification failed."
        }

        if (Test-Path -LiteralPath $pythonHome) {
            Remove-Item -LiteralPath $pythonHome -Recurse -Force
        }
        if (Test-Path -LiteralPath $nugetZip) {
            Remove-Item -LiteralPath $nugetZip -Force
        }
        Move-Item -LiteralPath $nugetPackage -Destination $nugetZip
        New-Item -ItemType Directory -Force -Path $pythonHome | Out-Null
        Expand-Archive -LiteralPath $nugetZip -DestinationPath $pythonHome -Force

        $localInfo = Get-PythonBuildRuntime -Executable $localPython
        if (-not $localInfo) {
            throw "The CPython NuGet package was extracted, but tools\python.exe did not pass the runtime check."
        }
        $systemPython = $localInfo.Executable
        $pythonInfo = $localInfo
        Write-Host "  Python : installed local CPython NuGet runtime $($localInfo.Version)" -ForegroundColor Green
    }
}

if (-not $systemPython) {
    throw "No usable Python 3.12, 3.13, 3.14 or 3.15 runtime could be found or installed."
}

# Recreate only this project's disposable virtual environment when its
# interpreter is missing or points at a different Python runtime.
$venvInfo = Get-PythonBuildRuntime -Executable $venvPython
if (-not $venvInfo -or $venvInfo.Version -ne $pythonInfo.Version) {
    if (Test-Path -LiteralPath $venvDir) {
        Write-Host "  recreating incompatible .venv..." -ForegroundColor Yellow
        Remove-Item -LiteralPath $venvDir -Recurse -Force
    }
    Write-Host "  creating project virtual environment..." -ForegroundColor Yellow
    & $systemPython -m venv $venvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
        throw "Python $($pythonInfo.Version) could not create the project .venv"
    }
}
$py = $venvPython

# Always reconcile project dependencies. pip writes only into .venv.
Write-Host "  checking/installing Python build dependencies..." -ForegroundColor Yellow
& $py -m ensurepip --upgrade
if ($LASTEXITCODE -ne 0) {
    # The CPython NuGet build package may be leaner than the full installer.
    # Bootstrap pip from its official source only when ensurepip is unavailable.
    & $py -m pip --version 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        $getPip = Join-Path $downloadRoot "get-pip.py"
        Write-Host "  ensurepip unavailable; downloading pip bootstrap from PyPA..." -ForegroundColor Yellow
        Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $getPip -UseBasicParsing
        & $py $getPip --disable-pip-version-check
        if ($LASTEXITCODE -ne 0) { throw "pip bootstrap failed" }
    }
}
& $py -m pip install --disable-pip-version-check --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip bootstrap/upgrade failed" }
& $py -m pip install --disable-pip-version-check -r (Join-Path $Here "requirements\windows.txt") pyinstaller
if ($LASTEXITCODE -ne 0) { throw "Python runtime/build dependency installation failed" }

& $py -c "import PyInstaller, yaml, httpx, fastapi, uvicorn, socks, webview, pystray, PIL, requests, urllib3, socksio, certifi, truststore, cryptography, clr"
if ($LASTEXITCODE -ne 0) { throw "One or more required Python modules are still unavailable after installation" }
Write-Host "  Python environment ready: $py" -ForegroundColor Green

# 2) Bun 1.3.14 — pinned to the same version used by CI and bun.lock.
# Use an existing matching install; otherwise download the official baseline
# x64 archive, verify its published SHA-256, and keep it project-local.
$bunVersion = "1.3.14"
$bunDir = Join-Path $toolRoot "bun-$bunVersion"
$bunExe = Join-Path $bunDir "bun.exe"
$systemBun = Get-Command bun.exe -ErrorAction SilentlyContinue
$useSystemBun = $false
if ($systemBun) {
    $reported = (& $systemBun.Source --version 2>$null | Select-Object -Last 1)
    if ($LASTEXITCODE -eq 0 -and ([string]$reported).Trim() -eq $bunVersion) {
        $bunExe = $systemBun.Source
        $useSystemBun = $true
    }
}
if (-not $useSystemBun) {
    $localVersion = $null
    if (Test-Path -LiteralPath $bunExe -PathType Leaf) {
        $localVersion = (& $bunExe --version 2>$null | Select-Object -Last 1)
    }
    if (([string]$localVersion).Trim() -ne $bunVersion) {
        $bunZip = Join-Path $downloadRoot "bun-windows-x64-baseline-$bunVersion.zip"
        $bunUrl = "https://github.com/oven-sh/bun/releases/download/bun-v$bunVersion/bun-windows-x64-baseline.zip"
        $bunSha256 = "538f9c846355d9e847b2671bc00c47da4229a0befb24df3282b739770f3b475f"
        Save-VerifiedDownload -Url $bunUrl -Destination $bunZip -Sha256 $bunSha256
        $bunExtract = Join-Path $downloadRoot "bun-extract-$bunVersion"
        if (Test-Path -LiteralPath $bunExtract) {
            Remove-Item -LiteralPath $bunExtract -Recurse -Force
        }
        Expand-Archive -LiteralPath $bunZip -DestinationPath $bunExtract -Force
        $downloadedBun = Get-ChildItem -LiteralPath $bunExtract -Filter "bun.exe" -File -Recurse | Select-Object -First 1
        if (-not $downloadedBun) { throw "The official Bun archive did not contain bun.exe" }
        New-Item -ItemType Directory -Force -Path $bunDir | Out-Null
        Copy-Item -LiteralPath $downloadedBun.FullName -Destination $bunExe -Force
        Remove-Item -LiteralPath $bunExtract -Recurse -Force -ErrorAction SilentlyContinue
    }
    $bunVersionCheck = (& $bunExe --version 2>$null | Select-Object -Last 1)
    if ($LASTEXITCODE -ne 0 -or ([string]$bunVersionCheck).Trim() -ne $bunVersion) {
        throw "Bun $bunVersion installation failed validation."
    }
}
Write-Host "  Bun     : $bunVersion ($bunExe)" -ForegroundColor Green

# 3) WebView2 Evergreen Runtime — the desktop window needs this at run time.
# Microsoft documents the bootstrapper's un-elevated install as per-user.
if (-not (Test-WebView2Runtime)) {
    $webviewInstaller = Join-Path $downloadRoot "MicrosoftEdgeWebView2Setup.exe"
    $webviewUrl = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
    Write-Host "  WebView2 Runtime missing; downloading Microsoft's official bootstrapper..." -ForegroundColor Yellow
    Invoke-WebRequest -Uri $webviewUrl -OutFile $webviewInstaller -UseBasicParsing
    Write-Host "  installing WebView2 Runtime for the current user..." -ForegroundColor Yellow
    & $webviewInstaller /silent /install
    $webviewCode = $LASTEXITCODE
    if ($webviewCode -notin @(0, 3010)) {
        throw "WebView2 Runtime installer failed with exit code $webviewCode"
    }
    $webviewReady = $false
    for ($attempt = 0; $attempt -lt 15; $attempt++) {
        if (Test-WebView2Runtime) { $webviewReady = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $webviewReady) {
        throw "WebView2 installer finished but its runtime registry entry was not found."
    }
}
Write-Host "  WebView2 Runtime ready" -ForegroundColor Green

$mode = if ($Console) { "--console" } else { "--windowed" }

# Stage only the generator sources. The live folder accumulates Playwright
# profiles (browser cookies), proxy ledgers and token caches; none of that
# belongs inside a shipped exe.
$genStage = Join-Path ([System.IO.Path]::GetTempPath()) ("zcoder-generator-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $genStage | Out-Null
Copy-Item -Path (Join-Path $Here "generator\*.py") -Destination $genStage
foreach ($f in @("README.md", "requirements.txt")) {
    $src = Join-Path $Here "generator\$f"
    if (Test-Path $src) { Copy-Item -LiteralPath $src -Destination $genStage }
}
Write-Host "  generator sources staged: $((Get-ChildItem $genStage -File).Count) files"
$mailStage = Join-Path ([System.IO.Path]::GetTempPath()) ("zcoder-mail-" + [guid]::NewGuid().ToString("N"))
try {
    # Generate pristine deployment config; never bundle the local wrangler.toml.
    & $py (Join-Path $Here "scripts\packaging\stage_mail_worker.py") (Join-Path $Here "mail-worker") $mailStage
    if ($LASTEXITCODE -ne 0) { throw "Mail-worker staging failed with exit code $LASTEXITCODE" }
} catch {
    Remove-Item -LiteralPath $genStage -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $mailStage -Recurse -Force -ErrorAction SilentlyContinue
    throw
}

# captcha-mint sidecar: the Start Plan claim needs an Aliyun verify param, and
# the happy-dom solver is JS. Compile it to a standalone exe and ship it inside
# the bundle; claim_start.py looks for it under <_MEIPASS>/captcha-mint/.
$mintDir = Join-Path $Here "tools\captcha-mint"
$mintExe = Join-Path $mintDir "captcha-mint.exe"
$mintData = @()
if (Test-Path (Join-Path $mintDir "mint.ts")) {
    if (-not (Test-Path -LiteralPath $bunExe -PathType Leaf)) {
        throw "The bootstrapped Bun executable is missing: $bunExe"
    }
    # Always sync from the lockfile. An existing node_modules directory can
    # be stale after switching branches or updating the sidecar dependencies.
    Write-Host "  installing captcha-mint deps from bun.lock (Bun $bunVersion)..." -ForegroundColor Yellow
    Push-Location $mintDir
    try {
        & $bunExe install --frozen-lockfile
        $bunInstallRc = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($bunInstallRc -ne 0) { throw "bun install --frozen-lockfile failed in $mintDir (exit $bunInstallRc)" }

    Write-Host "  compiling captcha-mint sidecar (Bun $bunVersion)..." -ForegroundColor Yellow
    Push-Location $mintDir
    try {
        & $bunExe build --compile --outfile captcha-mint.exe mint.ts
        $mintRc = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($mintRc -ne 0) { throw "captcha-mint build failed (exit $mintRc)" }
}
if ((Test-Path $mintExe) -and ( (Get-Item $mintExe).Length -gt 0 )) {
    $mintData = @("--add-data", "$mintExe;captcha-mint")
    Write-Host ("  captcha-mint: {0:N1} MB (bundled)" -f ((Get-Item $mintExe).Length / 1MB))
} else {
    throw "captcha-mint.exe was not created. Check the Bun output above and retry."
}

# Generate the Veyra application icon from the vector brand asset.
& $py (Join-Path $Here "scripts\packaging\make_veyra_icon.py")
if ($LASTEXITCODE -ne 0) { throw "Veyra icon generation failed" }
$icon = Join-Path $Here "assets\veyra.ico"
$iconArg = @()
if (Test-Path $icon) { $iconArg = @("--icon", $icon) }

# exe properties (right-click -> Details) with the branding line
$versionFile = Join-Path $Here "scripts\packaging\exe_version.txt"
$versionArg = @()
if (Test-Path $versionFile) { $versionArg = @("--version-file", $versionFile) }

$buildArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    $mode,
    "--name", "Veyra",
    # uvicorn loads these dynamically, so PyInstaller cannot see them
    "--collect-submodules", "uvicorn",
    "--hidden-import", "uvicorn.logging",
    "--hidden-import", "uvicorn.loops",
    # the gateway registers new accounts through generator/plan_check.py, which
    # imports requests at runtime (loaded from disk, so PyInstaller can't see it)
    "--hidden-import", "requests",
    "--hidden-import", "urllib3",
    "--hidden-import", "urllib3.contrib.socks",
    "--hidden-import", "socks",
    "--hidden-import", "socksio",
    "--hidden-import", "socksio._async_socks5",
    "--hidden-import", "certifi",
    "--hidden-import", "uvicorn.loops.auto",
    "--hidden-import", "uvicorn.protocols",
    "--hidden-import", "uvicorn.protocols.http",
    "--hidden-import", "uvicorn.protocols.http.auto",
    "--hidden-import", "uvicorn.protocols.http.h11_impl",
    "--hidden-import", "uvicorn.protocols.websockets",
    "--hidden-import", "uvicorn.protocols.websockets.auto",
    "--hidden-import", "uvicorn.lifespan",
    "--hidden-import", "uvicorn.lifespan.on",
    "--hidden-import", "uvicorn.lifespan.off",
    "--hidden-import", "anyio._backends._asyncio",
    "--hidden-import", "httpcore",
    "--hidden-import", "h11",
    "--hidden-import", "yaml",
    "--hidden-import", "fastapi.staticfiles",
    # pywebview + Windows WebView2 and the Veyra system tray.
    "--collect-submodules", "webview",
    "--collect-submodules", "pystray",
    "--collect-submodules", "PIL",
    "--hidden-import", "clr",
    "--hidden-import", "pythonnet",
    # account-generator integration: imported lazily inside api_dash handlers,
    # so PyInstaller cannot see them
    "--hidden-import", "zcode_gateway.generator",
    "--hidden-import", "zcode_gateway.accounts_dir_bridge",
    # ship the example config, the app icon assets, the dashboard page, the
    # Cloudflare mail-worker template, and the bundled generator scripts
    "--add-data", "$(Join-Path $Here 'config.example.yaml');.",
    "--add-data", "$(Join-Path $Here 'assets');assets",
    "--add-data", "$(Join-Path $Here 'zcode_gateway/dashboard');zcode_gateway/dashboard",
    "--add-data", "$mailStage;mail-worker",
    "--add-data", "$genStage;generator",
    # bundled exit networks for Generator -> IP source (Psiphon + Surfshark's
    # WireGuard client); zcode_gateway/vpn.py looks in <_MEIPASS>/<kind>
    "--add-binary", "$(Join-Path $Here 'vendor/psiphon/psiphon-tunnel-core-windows-i686.exe');psiphon",
    "--add-data", "$(Join-Path $Here 'vendor/psiphon/psiphon.json');psiphon",
    "--add-data", "$(Join-Path $Here 'vendor/psiphon/server-list.dat');psiphon",
    "--add-data", "$(Join-Path $Here 'vendor/psiphon/LICENSE');psiphon",
    "--add-binary", "$(Join-Path $Here 'vendor/surfshark/wireproxy-windows-amd64.exe');surfshark",
    "--add-data", "$(Join-Path $Here 'vendor/surfshark/LICENSE');surfshark"
) + $mintData + @(
    "--paths", $Here,
    "--workpath", (Join-Path $Here ".local\build"),
    "--distpath", (Join-Path $Here ".local\dist"),
    "--specpath", (Join-Path $Here ".local\build\specs")
) + $iconArg + $versionArg + @((Join-Path $Here "gui_main.py"))

Write-Host "`n  building (this takes a minute)...`n" -ForegroundColor Cyan
& $py @buildArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
Remove-Item -LiteralPath $genStage -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $mailStage -Recurse -Force -ErrorAction SilentlyContinue

$exe = Join-Path $Here ".local\dist\Veyra.exe"
if (-not (Test-Path $exe)) { throw "expected output missing: $exe" }

$size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Host "`n  built: $exe  ($size MB)" -ForegroundColor Green
Write-Host "`nRun Veyra. The first launch registers it at Windows sign-in; use the tray menu to change this." -ForegroundColor Cyan
) {
        return $null
    }

    $runtimePath = $lines[1].Trim()
    if (-not $runtimePath) { $runtimePath = $Executable }
    return [pscustomobject]@{
        Executable = $runtimePath
        Version = $lines[0].Trim()
    }
}

function Test-WebView2Runtime {
    $client = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    $keys = @(
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\$client",
        "HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$client",
        "HKCU:\Software\Microsoft\EdgeUpdate\Clients\$client"
    )
    foreach ($key in $keys) {
        $entry = Get-ItemProperty -LiteralPath $key -Name pv -ErrorAction SilentlyContinue
        if ($entry -and $entry.pv) {
            try {
                if ([version]$entry.pv -gt [version]"0.0.0.0") { return $true }
            } catch {}
        }
    }
    return $false
}

# 1) Find a real, compatible Python runtime before installing anything.
# Prefer the project's venv, then explicit Python commands, then the legacy
# launcher. WindowsApps aliases are accepted only when a real interpreter
# successfully executes a version probe.
$venvDir = Join-Path $Here ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
$py = $null
$systemPython = $null
$pythonInfo = $null

$pythonCandidates = @()
if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
    $pythonCandidates += $venvPython
}
foreach ($commandName in @("python.exe", "python3.exe", "python3.14.exe", "python3.13.exe", "python3.12.exe")) {
    foreach ($command in @(Get-Command $commandName -All -ErrorAction SilentlyContinue)) {
        if ($command.Source) { $pythonCandidates += $command.Source }
    }
}

# Check common per-user installation locations even if PATH/App Execution
# Aliases are stale or point to a different Python line.
$pythonCandidates += @(
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Python\bin\python3.14.exe"),
    (Join-Path $env:LOCALAPPDATA "Python\bin\python3.13.exe"),
    (Join-Path $env:LOCALAPPDATA "Python\bin\python3.12.exe")
)

$detectedRuntimes = @()
foreach ($candidate in ($pythonCandidates | Select-Object -Unique)) {
    $info = Get-PythonBuildRuntime -Executable $candidate
    if ($info) { $detectedRuntimes += $info }
}

if ($detectedRuntimes.Count -gt 0) {
    # Prefer the highest compatible version found.
    $pythonInfo = $detectedRuntimes |
        Sort-Object @{Expression={ [version]($_.Version + ".0") }; Descending=$true} |
        Select-Object -First 1
    $systemPython = $pythonInfo.Executable
    Write-Host "  Python : found working Python $($pythonInfo.Version) at $systemPython" -ForegroundColor Green
}

if (-not $systemPython) {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        foreach ($requested in @("3.14", "3.13", "3.12")) {
            # Legacy py.exe may return 103 when a requested version is absent.
            # Capture that status; it is a discovery miss, not a build failure.
            $launcherArgs = '-{0} -c "import sys; print(sys.executable)"' -f $requested
            $launcherProbe = Invoke-CapturedProcess -FilePath $launcher.Source -Arguments $launcherArgs
            if ($launcherProbe.ExitCode -eq 0) {
                $candidate = ($launcherProbe.StdOut -split "\r?\n" | Select-Object -First 1).Trim()
                $info = Get-PythonBuildRuntime -Executable $candidate
                if ($info) {
                    $systemPython = $info.Executable
                    $pythonInfo = $info
                    break
                }
            }
        }
    }
}

if (-not $systemPython) {
    # CPython's official NuGet package is intended for build/CI scenarios and
    # avoids the interactive Python Install Manager / launcher exit-code path.
    $pythonVersion = "3.13.17"
    $pythonHome = Join-Path $toolRoot "python-$pythonVersion"
    $localPython = Join-Path $pythonHome "tools\python.exe"

    $localInfo = Get-PythonBuildRuntime -Executable $localPython
    if ($localInfo) {
        $systemPython = $localInfo.Executable
        $pythonInfo = $localInfo
        Write-Host "  Python : reusing local CPython NuGet runtime $($localInfo.Version)" -ForegroundColor Green
    } else {
        $nugetPackage = Join-Path $downloadRoot "python.$pythonVersion.nupkg"
        $nugetZip = Join-Path $downloadRoot "python.$pythonVersion.zip"
        $nugetHash = Join-Path $downloadRoot "python.$pythonVersion.nupkg.sha512"
        $nugetUrl = "https://api.nuget.org/v3-flatcontainer/python/$pythonVersion/python.$pythonVersion.nupkg"
        $nugetHashUrl = "$nugetUrl.sha512"

        Write-Host "  downloading official CPython $pythonVersion build package from NuGet..." -ForegroundColor Yellow
        Invoke-WebRequest -Uri $nugetUrl -OutFile $nugetPackage -UseBasicParsing
        Invoke-WebRequest -Uri $nugetHashUrl -OutFile $nugetHash -UseBasicParsing

        $expectedHash = (Get-Content -LiteralPath $nugetHash -Raw).Trim()
        try {
            $expectedBytes = [Convert]::FromBase64String($expectedHash)
        } catch {
            throw "NuGet returned an invalid SHA-512 checksum for CPython $pythonVersion."
        }
        $expectedHex = ([BitConverter]::ToString($expectedBytes)).Replace("-", "").ToLowerInvariant()
        $actualHex = (Get-FileHash -LiteralPath $nugetPackage -Algorithm SHA512).Hash.ToLowerInvariant()
        if ($actualHex -ne $expectedHex) {
            Remove-Item -LiteralPath $nugetPackage -Force -ErrorAction SilentlyContinue
            throw "CPython NuGet SHA-512 verification failed."
        }

        if (Test-Path -LiteralPath $pythonHome) {
            Remove-Item -LiteralPath $pythonHome -Recurse -Force
        }
        if (Test-Path -LiteralPath $nugetZip) {
            Remove-Item -LiteralPath $nugetZip -Force
        }
        Move-Item -LiteralPath $nugetPackage -Destination $nugetZip
        New-Item -ItemType Directory -Force -Path $pythonHome | Out-Null
        Expand-Archive -LiteralPath $nugetZip -DestinationPath $pythonHome -Force

        $localInfo = Get-PythonBuildRuntime -Executable $localPython
        if (-not $localInfo) {
            throw "The CPython NuGet package was extracted, but tools\python.exe did not pass the runtime check."
        }
        $systemPython = $localInfo.Executable
        $pythonInfo = $localInfo
        Write-Host "  Python : installed local CPython NuGet runtime $($localInfo.Version)" -ForegroundColor Green
    }
}

if (-not $systemPython) {
    throw "No usable Python 3.12, 3.13 or 3.14 runtime could be found or installed."
}

# Recreate only this project's disposable virtual environment when its
# interpreter is missing or points at a different Python runtime.
$venvInfo = Get-PythonBuildRuntime -Executable $venvPython
if (-not $venvInfo -or $venvInfo.Version -ne $pythonInfo.Version) {
    if (Test-Path -LiteralPath $venvDir) {
        Write-Host "  recreating incompatible .venv..." -ForegroundColor Yellow
        Remove-Item -LiteralPath $venvDir -Recurse -Force
    }
    Write-Host "  creating project virtual environment..." -ForegroundColor Yellow
    & $systemPython -m venv $venvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
        throw "Python $($pythonInfo.Version) could not create the project .venv"
    }
}
$py = $venvPython

# Always reconcile project dependencies. pip writes only into .venv.
Write-Host "  checking/installing Python build dependencies..." -ForegroundColor Yellow
& $py -m ensurepip --upgrade
if ($LASTEXITCODE -ne 0) {
    # The CPython NuGet build package may be leaner than the full installer.
    # Bootstrap pip from its official source only when ensurepip is unavailable.
    & $py -m pip --version 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        $getPip = Join-Path $downloadRoot "get-pip.py"
        Write-Host "  ensurepip unavailable; downloading pip bootstrap from PyPA..." -ForegroundColor Yellow
        Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $getPip -UseBasicParsing
        & $py $getPip --disable-pip-version-check
        if ($LASTEXITCODE -ne 0) { throw "pip bootstrap failed" }
    }
}
& $py -m pip install --disable-pip-version-check --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip bootstrap/upgrade failed" }
& $py -m pip install --disable-pip-version-check -r (Join-Path $Here "requirements\windows.txt") pyinstaller
if ($LASTEXITCODE -ne 0) { throw "Python runtime/build dependency installation failed" }

& $py -c "import PyInstaller, yaml, httpx, fastapi, uvicorn, socks, webview, pystray, PIL, requests, urllib3, socksio, certifi, truststore, cryptography, clr"
if ($LASTEXITCODE -ne 0) { throw "One or more required Python modules are still unavailable after installation" }
Write-Host "  Python environment ready: $py" -ForegroundColor Green

# 2) Bun 1.3.14 — pinned to the same version used by CI and bun.lock.
# Use an existing matching install; otherwise download the official baseline
# x64 archive, verify its published SHA-256, and keep it project-local.
$bunVersion = "1.3.14"
$bunDir = Join-Path $toolRoot "bun-$bunVersion"
$bunExe = Join-Path $bunDir "bun.exe"
$systemBun = Get-Command bun.exe -ErrorAction SilentlyContinue
$useSystemBun = $false
if ($systemBun) {
    $reported = (& $systemBun.Source --version 2>$null | Select-Object -Last 1)
    if ($LASTEXITCODE -eq 0 -and ([string]$reported).Trim() -eq $bunVersion) {
        $bunExe = $systemBun.Source
        $useSystemBun = $true
    }
}
if (-not $useSystemBun) {
    $localVersion = $null
    if (Test-Path -LiteralPath $bunExe -PathType Leaf) {
        $localVersion = (& $bunExe --version 2>$null | Select-Object -Last 1)
    }
    if (([string]$localVersion).Trim() -ne $bunVersion) {
        $bunZip = Join-Path $downloadRoot "bun-windows-x64-baseline-$bunVersion.zip"
        $bunUrl = "https://github.com/oven-sh/bun/releases/download/bun-v$bunVersion/bun-windows-x64-baseline.zip"
        $bunSha256 = "538f9c846355d9e847b2671bc00c47da4229a0befb24df3282b739770f3b475f"
        Save-VerifiedDownload -Url $bunUrl -Destination $bunZip -Sha256 $bunSha256
        $bunExtract = Join-Path $downloadRoot "bun-extract-$bunVersion"
        if (Test-Path -LiteralPath $bunExtract) {
            Remove-Item -LiteralPath $bunExtract -Recurse -Force
        }
        Expand-Archive -LiteralPath $bunZip -DestinationPath $bunExtract -Force
        $downloadedBun = Get-ChildItem -LiteralPath $bunExtract -Filter "bun.exe" -File -Recurse | Select-Object -First 1
        if (-not $downloadedBun) { throw "The official Bun archive did not contain bun.exe" }
        New-Item -ItemType Directory -Force -Path $bunDir | Out-Null
        Copy-Item -LiteralPath $downloadedBun.FullName -Destination $bunExe -Force
        Remove-Item -LiteralPath $bunExtract -Recurse -Force -ErrorAction SilentlyContinue
    }
    $bunVersionCheck = (& $bunExe --version 2>$null | Select-Object -Last 1)
    if ($LASTEXITCODE -ne 0 -or ([string]$bunVersionCheck).Trim() -ne $bunVersion) {
        throw "Bun $bunVersion installation failed validation."
    }
}
Write-Host "  Bun     : $bunVersion ($bunExe)" -ForegroundColor Green

# 3) WebView2 Evergreen Runtime — the desktop window needs this at run time.
# Microsoft documents the bootstrapper's un-elevated install as per-user.
if (-not (Test-WebView2Runtime)) {
    $webviewInstaller = Join-Path $downloadRoot "MicrosoftEdgeWebView2Setup.exe"
    $webviewUrl = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
    Write-Host "  WebView2 Runtime missing; downloading Microsoft's official bootstrapper..." -ForegroundColor Yellow
    Invoke-WebRequest -Uri $webviewUrl -OutFile $webviewInstaller -UseBasicParsing
    Write-Host "  installing WebView2 Runtime for the current user..." -ForegroundColor Yellow
    & $webviewInstaller /silent /install
    $webviewCode = $LASTEXITCODE
    if ($webviewCode -notin @(0, 3010)) {
        throw "WebView2 Runtime installer failed with exit code $webviewCode"
    }
    $webviewReady = $false
    for ($attempt = 0; $attempt -lt 15; $attempt++) {
        if (Test-WebView2Runtime) { $webviewReady = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $webviewReady) {
        throw "WebView2 installer finished but its runtime registry entry was not found."
    }
}
Write-Host "  WebView2 Runtime ready" -ForegroundColor Green

$mode = if ($Console) { "--console" } else { "--windowed" }

# Stage only the generator sources. The live folder accumulates Playwright
# profiles (browser cookies), proxy ledgers and token caches; none of that
# belongs inside a shipped exe.
$genStage = Join-Path ([System.IO.Path]::GetTempPath()) ("zcoder-generator-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $genStage | Out-Null
Copy-Item -Path (Join-Path $Here "generator\*.py") -Destination $genStage
foreach ($f in @("README.md", "requirements.txt")) {
    $src = Join-Path $Here "generator\$f"
    if (Test-Path $src) { Copy-Item -LiteralPath $src -Destination $genStage }
}
Write-Host "  generator sources staged: $((Get-ChildItem $genStage -File).Count) files"
$mailStage = Join-Path ([System.IO.Path]::GetTempPath()) ("zcoder-mail-" + [guid]::NewGuid().ToString("N"))
try {
    # Generate pristine deployment config; never bundle the local wrangler.toml.
    & $py (Join-Path $Here "scripts\packaging\stage_mail_worker.py") (Join-Path $Here "mail-worker") $mailStage
    if ($LASTEXITCODE -ne 0) { throw "Mail-worker staging failed with exit code $LASTEXITCODE" }
} catch {
    Remove-Item -LiteralPath $genStage -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $mailStage -Recurse -Force -ErrorAction SilentlyContinue
    throw
}

# captcha-mint sidecar: the Start Plan claim needs an Aliyun verify param, and
# the happy-dom solver is JS. Compile it to a standalone exe and ship it inside
# the bundle; claim_start.py looks for it under <_MEIPASS>/captcha-mint/.
$mintDir = Join-Path $Here "tools\captcha-mint"
$mintExe = Join-Path $mintDir "captcha-mint.exe"
$mintData = @()
if (Test-Path (Join-Path $mintDir "mint.ts")) {
    if (-not (Test-Path -LiteralPath $bunExe -PathType Leaf)) {
        throw "The bootstrapped Bun executable is missing: $bunExe"
    }
    # Always sync from the lockfile. An existing node_modules directory can
    # be stale after switching branches or updating the sidecar dependencies.
    Write-Host "  installing captcha-mint deps from bun.lock (Bun $bunVersion)..." -ForegroundColor Yellow
    Push-Location $mintDir
    try {
        & $bunExe install --frozen-lockfile
        $bunInstallRc = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($bunInstallRc -ne 0) { throw "bun install --frozen-lockfile failed in $mintDir (exit $bunInstallRc)" }

    Write-Host "  compiling captcha-mint sidecar (Bun $bunVersion)..." -ForegroundColor Yellow
    Push-Location $mintDir
    try {
        & $bunExe build --compile --outfile captcha-mint.exe mint.ts
        $mintRc = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($mintRc -ne 0) { throw "captcha-mint build failed (exit $mintRc)" }
}
if ((Test-Path $mintExe) -and ( (Get-Item $mintExe).Length -gt 0 )) {
    $mintData = @("--add-data", "$mintExe;captcha-mint")
    Write-Host ("  captcha-mint: {0:N1} MB (bundled)" -f ((Get-Item $mintExe).Length / 1MB))
} else {
    throw "captcha-mint.exe was not created. Check the Bun output above and retry."
}

# Generate the Veyra application icon from the vector brand asset.
& $py (Join-Path $Here "scripts\packaging\make_veyra_icon.py")
if ($LASTEXITCODE -ne 0) { throw "Veyra icon generation failed" }
$icon = Join-Path $Here "assets\veyra.ico"
$iconArg = @()
if (Test-Path $icon) { $iconArg = @("--icon", $icon) }

# exe properties (right-click -> Details) with the branding line
$versionFile = Join-Path $Here "scripts\packaging\exe_version.txt"
$versionArg = @()
if (Test-Path $versionFile) { $versionArg = @("--version-file", $versionFile) }

$buildArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    $mode,
    "--name", "Veyra",
    # uvicorn loads these dynamically, so PyInstaller cannot see them
    "--collect-submodules", "uvicorn",
    "--hidden-import", "uvicorn.logging",
    "--hidden-import", "uvicorn.loops",
    # the gateway registers new accounts through generator/plan_check.py, which
    # imports requests at runtime (loaded from disk, so PyInstaller can't see it)
    "--hidden-import", "requests",
    "--hidden-import", "urllib3",
    "--hidden-import", "urllib3.contrib.socks",
    "--hidden-import", "socks",
    "--hidden-import", "socksio",
    "--hidden-import", "socksio._async_socks5",
    "--hidden-import", "certifi",
    "--hidden-import", "uvicorn.loops.auto",
    "--hidden-import", "uvicorn.protocols",
    "--hidden-import", "uvicorn.protocols.http",
    "--hidden-import", "uvicorn.protocols.http.auto",
    "--hidden-import", "uvicorn.protocols.http.h11_impl",
    "--hidden-import", "uvicorn.protocols.websockets",
    "--hidden-import", "uvicorn.protocols.websockets.auto",
    "--hidden-import", "uvicorn.lifespan",
    "--hidden-import", "uvicorn.lifespan.on",
    "--hidden-import", "uvicorn.lifespan.off",
    "--hidden-import", "anyio._backends._asyncio",
    "--hidden-import", "httpcore",
    "--hidden-import", "h11",
    "--hidden-import", "yaml",
    "--hidden-import", "fastapi.staticfiles",
    # pywebview + Windows WebView2 and the Veyra system tray.
    "--collect-submodules", "webview",
    "--collect-submodules", "pystray",
    "--collect-submodules", "PIL",
    "--hidden-import", "clr",
    "--hidden-import", "pythonnet",
    # account-generator integration: imported lazily inside api_dash handlers,
    # so PyInstaller cannot see them
    "--hidden-import", "zcode_gateway.generator",
    "--hidden-import", "zcode_gateway.accounts_dir_bridge",
    # ship the example config, the app icon assets, the dashboard page, the
    # Cloudflare mail-worker template, and the bundled generator scripts
    "--add-data", "$(Join-Path $Here 'config.example.yaml');.",
    "--add-data", "$(Join-Path $Here 'assets');assets",
    "--add-data", "$(Join-Path $Here 'zcode_gateway/dashboard');zcode_gateway/dashboard",
    "--add-data", "$mailStage;mail-worker",
    "--add-data", "$genStage;generator",
    # bundled exit networks for Generator -> IP source (Psiphon + Surfshark's
    # WireGuard client); zcode_gateway/vpn.py looks in <_MEIPASS>/<kind>
    "--add-binary", "$(Join-Path $Here 'vendor/psiphon/psiphon-tunnel-core-windows-i686.exe');psiphon",
    "--add-data", "$(Join-Path $Here 'vendor/psiphon/psiphon.json');psiphon",
    "--add-data", "$(Join-Path $Here 'vendor/psiphon/server-list.dat');psiphon",
    "--add-data", "$(Join-Path $Here 'vendor/psiphon/LICENSE');psiphon",
    "--add-binary", "$(Join-Path $Here 'vendor/surfshark/wireproxy-windows-amd64.exe');surfshark",
    "--add-data", "$(Join-Path $Here 'vendor/surfshark/LICENSE');surfshark"
) + $mintData + @(
    "--paths", $Here,
    "--workpath", (Join-Path $Here ".local\build"),
    "--distpath", (Join-Path $Here ".local\dist"),
    "--specpath", (Join-Path $Here ".local\build\specs")
) + $iconArg + $versionArg + @((Join-Path $Here "gui_main.py"))

Write-Host "`n  building (this takes a minute)...`n" -ForegroundColor Cyan
& $py @buildArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
Remove-Item -LiteralPath $genStage -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $mailStage -Recurse -Force -ErrorAction SilentlyContinue

$exe = Join-Path $Here ".local\dist\Veyra.exe"
if (-not (Test-Path $exe)) { throw "expected output missing: $exe" }

$size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Host "`n  built: $exe  ($size MB)" -ForegroundColor Green
Write-Host "`nRun Veyra. The first launch registers it at Windows sign-in; use the tray menu to change this." -ForegroundColor Cyan
