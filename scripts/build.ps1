param(
    [ValidateSet('Check', 'Runtime', 'Build', 'Local', 'Package')]
    [string]$Action = 'Package',
    [string]$Python = 'python',
    [string]$ClientCache = '',
    [string]$SaveClientCache = '',
    [string]$PnpmStore = '',
    [ValidateSet('Auto', 'Required', 'Skip')]
    [string]$InstallerMode = 'Auto'
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$originalPath = $env:PATH
$originalRustupHome = $env:RUSTUP_HOME
$originalCargoHome = $env:CARGO_HOME

function Invoke-BuildStep {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Build step failed with exit code ${LASTEXITCODE}: $Program"
    }
}

function Invoke-WebDownload {
    param([string]$Url, [string]$Destination)
    $previousProgress = $ProgressPreference
    $ProgressPreference = 'SilentlyContinue'
    try {
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        } catch {
            # Newer PowerShell versions manage TLS defaults themselves.
        }
        Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing
    } finally {
        $ProgressPreference = $previousProgress
    }
    if (-not (Test-Path -LiteralPath $Destination) -or (Get-Item -LiteralPath $Destination).Length -eq 0) {
        throw "Failed to download $Url"
    }
}

function Update-LocalClient {
    $builtClientPath = Join-Path $projectRoot 'client/src-tauri/target/release/mxu.exe'
    $localClientPath = Join-Path $projectRoot 'MaaPetit.exe'
    $expectedVersion = (Get-Content -LiteralPath 'client/package.json' -Raw | ConvertFrom-Json).version
    if ((Get-Item -LiteralPath $builtClientPath).VersionInfo.ProductVersion -ne $expectedVersion) {
        throw 'Built client version does not match client/package.json; local client was not replaced.'
    }
    $runningClient = Get-CimInstance Win32_Process -Filter "Name = 'MaaPetit.exe'" |
        Where-Object { $_.ExecutablePath -eq $localClientPath -or -not $_.ExecutablePath }
    if ($runningClient) {
        throw "Client compiled, but MaaPetit.exe is running. Close it and rerun -Action Local. Built client: $builtClientPath"
    }
    $builtHash = (Get-FileHash -LiteralPath $builtClientPath -Algorithm SHA256).Hash
    if (Test-Path -LiteralPath $localClientPath) {
        if ((Get-FileHash -LiteralPath $localClientPath -Algorithm SHA256).Hash -eq $builtHash) {
            Write-Host "Local client is already current: $localClientPath ($expectedVersion)"
            return
        }
        $backupName = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N')
        $backupDir = Join-Path $projectRoot ('.build/client-backups/' + $backupName)
        New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
        Copy-Item -LiteralPath $localClientPath -Destination (Join-Path $backupDir 'MaaPetit.exe')
        Write-Host "Previous client backed up: $backupDir"
    }
    Copy-Item -LiteralPath $builtClientPath -Destination $localClientPath -Force
    if ((Get-FileHash -LiteralPath $localClientPath -Algorithm SHA256).Hash -ne $builtHash) {
        throw 'Local client SHA-256 does not match the build output.'
    }
    Write-Host "Local client updated and verified: $localClientPath ($expectedVersion)"
}

Push-Location -LiteralPath $projectRoot
try {
    Invoke-BuildStep $Python @('-c', 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ is required on the build host"')
    Invoke-BuildStep $Python @('scripts/release.py', 'check')
    if ($Action -eq 'Check') { return }
    if ($Action -eq 'Runtime') {
        $runtimeOutput = '.build/runtime-' + [guid]::NewGuid().ToString('N')
        Invoke-BuildStep $Python @('scripts/release.py', 'prepare', '--output', $runtimeOutput)
        return
    }
    if ($Action -eq 'Package' -and $ClientCache) {
        & $Python 'scripts/release.py' 'check-client-cache' '--dir' $ClientCache
        if ($LASTEXITCODE -eq 0) {
            Invoke-BuildStep $Python @('scripts/release.py', 'package', '--client-cache', $ClientCache, '--installer', $InstallerMode.ToLowerInvariant())
            return
        }
        Write-Host "Prebuilt client cache unavailable; building desktop client from source."
    }

    # Toolchain bootstrap: accept a matching system toolchain; otherwise activate or
    # download a project-local copy under .build/ (never touch the user's system PATH).
    $expectedNode = 'v' + (Get-Content -LiteralPath '.node-version' -Raw).Trim()
    $actualNode = "$(cmd /c 'node --version 2>nul')".Trim()
    if ($LASTEXITCODE -ne 0) { $actualNode = '' }
    if ($actualNode -ne $expectedNode) {
        $nodeRoot = Join-Path $projectRoot '.build/node-portable'
        $nodeDirName = 'node-' + $expectedNode + '-win-x64'
        $nodeDir = Join-Path $nodeRoot $nodeDirName
        if (-not (Test-Path -LiteralPath (Join-Path $nodeDir 'node.exe'))) {
            Write-Host "Downloading portable Node.js $expectedNode into .build/node-portable/ (SHA-256 verified) ..."
            New-Item -ItemType Directory -Path $nodeRoot -Force | Out-Null
            $nodeZipName = $nodeDirName + '.zip'
            $nodeZip = Join-Path $nodeRoot $nodeZipName
            Invoke-WebDownload ('https://nodejs.org/dist/' + $expectedNode + '/' + $nodeZipName) $nodeZip
            $sumsFile = Join-Path $nodeRoot 'SHASUMS256.txt'
            Invoke-WebDownload ('https://nodejs.org/dist/' + $expectedNode + '/SHASUMS256.txt') $sumsFile
            $expectedSum = ''
            foreach ($line in (Get-Content -LiteralPath $sumsFile)) {
                if ($line -match ('^\s*([0-9a-f]{64})\s+\*?' + [regex]::Escape($nodeZipName) + '\s*$')) {
                    $expectedSum = $Matches[1]
                    break
                }
            }
            $actualSum = (Get-FileHash -LiteralPath $nodeZip -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($expectedSum -ne $actualSum) {
                throw "SHA-256 mismatch for $nodeZipName (expected $expectedSum, got $actualSum)."
            }
            Expand-Archive -LiteralPath $nodeZip -DestinationPath $nodeRoot -Force
            Remove-Item -LiteralPath $nodeZip, $sumsFile -Force
        }
        $env:PATH = $nodeDir + ';' + $env:PATH
        Write-Host "Using project-local Node.js ${expectedNode}: $nodeDir"
        $actualNode = [string](& node --version).Trim()
        if ($LASTEXITCODE -ne 0 -or $actualNode -ne $expectedNode) {
            throw "Use Node.js $expectedNode for this build (found $actualNode)."
        }
    }

    $rustChannel = ''
    if ((Get-Content -LiteralPath 'rust-toolchain.toml' -Raw) -match 'channel\s*=\s*"([^"]+)"') {
        $rustChannel = $Matches[1]
    }
    $actualCargo = "$(cmd /c 'cargo --version 2>nul')".Trim()
    $cargoMatches = ($LASTEXITCODE -eq 0 -and $rustChannel -and
        $actualCargo -match ('^cargo ' + [regex]::Escape($rustChannel) + '\s'))
    if (-not $cargoMatches) {
        # Prefer an existing project-local toolchain; download one only when absent.
        $localCargoBin = Join-Path $projectRoot '.build/cargo/bin'
        if (-not (Test-Path -LiteralPath (Join-Path $localCargoBin 'cargo.exe'))) {
            if (-not $rustChannel) {
                throw 'rust-toolchain.toml must pin a channel for the project-local Rust bootstrap.'
            }
            Write-Host "Installing project-local Rust $rustChannel into .build/ via rustup (--no-modify-path) ..."
            New-Item -ItemType Directory -Path (Join-Path $projectRoot '.build') -Force | Out-Null
            $rustupInit = Join-Path $projectRoot '.build/rustup-init.exe'
            Invoke-WebDownload 'https://win.rustup.rs/x86_64' $rustupInit
            $env:RUSTUP_HOME = Join-Path $projectRoot '.build/rustup'
            $env:CARGO_HOME = Join-Path $projectRoot '.build/cargo'
            & $rustupInit -y --no-modify-path --profile minimal --default-host x86_64-pc-windows-msvc --default-toolchain $rustChannel
            if ($LASTEXITCODE -ne 0) {
                throw "rustup-init failed with exit code ${LASTEXITCODE}."
            }
            Remove-Item -LiteralPath $rustupInit -Force
        }
        $env:RUSTUP_HOME = Join-Path $projectRoot '.build/rustup'
        $env:CARGO_HOME = Join-Path $projectRoot '.build/cargo'
        $env:PATH = $localCargoBin + ';' + $env:PATH
        Write-Host "Using project-local Rust toolchain: $localCargoBin"
    }
    Invoke-BuildStep 'cargo' @('--version')

    # Install pnpm directly: npx's temporary cache lock can fail on Windows runners.
    $packageManager = (Get-Content -LiteralPath 'client/package.json' -Raw | ConvertFrom-Json).packageManager
    if ($packageManager -notmatch '^pnpm@(\d+\.\d+\.\d+)(?:\+sha512\.[0-9a-f]+)?$') {
        throw 'client/package.json must pin an exact pnpm version in packageManager.'
    }
    $expectedPnpm = $Matches[1]
    $buildTools = Join-Path $projectRoot '.build/build-tools'
    $npmCache = Join-Path $projectRoot '.build/npm-cache'
    $pnpmBin = Join-Path $buildTools 'node_modules/.bin'
    $pnpmCommand = Join-Path $pnpmBin 'pnpm.cmd'
    $actualPnpm = ''
    if (Test-Path -LiteralPath $pnpmCommand) {
        $actualPnpm = [string](& $pnpmCommand --version)
        if ($LASTEXITCODE -ne 0) { $actualPnpm = '' }
    }
    if ($actualPnpm.Trim() -ne $expectedPnpm) {
        Invoke-BuildStep 'npm.cmd' @('install', '--prefix', $buildTools, '--cache', $npmCache,
            '--no-save', '--no-package-lock', '--ignore-scripts', '--no-audit', '--no-fund',
            "pnpm@$expectedPnpm")
        $actualPnpm = [string](& $pnpmCommand --version)
        if ($LASTEXITCODE -ne 0 -or $actualPnpm.Trim() -ne $expectedPnpm) {
            throw "Use pnpm $expectedPnpm for this build (found $actualPnpm)."
        }
    }
    # Tauri's beforeBuildCommand also needs the same pnpm on its inherited PATH.
    $env:PATH = $pnpmBin + ';' + $env:PATH
    Push-Location -LiteralPath (Join-Path $projectRoot 'client')
    try {
        $pnpmInstallArgs = @('install', '--frozen-lockfile')
        if ($PnpmStore) {
            $resolvedPnpmStore = if ([System.IO.Path]::IsPathRooted($PnpmStore)) {
                $PnpmStore
            } else {
                Join-Path $projectRoot $PnpmStore
            }
            $pnpmInstallArgs += @('--store-dir', $resolvedPnpmStore)
        }
        Invoke-BuildStep $pnpmCommand $pnpmInstallArgs
        Invoke-BuildStep $pnpmCommand @('build:app')
    } finally {
        Pop-Location
    }
    if ($Action -eq 'Local') {
        Update-LocalClient
    }
    if ($Action -eq 'Package') {
        $packageArgs = @('scripts/release.py', 'package', '--installer', $InstallerMode.ToLowerInvariant())
        if ($SaveClientCache) {
            $packageArgs += @('--save-client-cache', $SaveClientCache)
        }
        Invoke-BuildStep $Python $packageArgs
    }
} finally {
    $env:PATH = $originalPath
    $env:RUSTUP_HOME = $originalRustupHome
    $env:CARGO_HOME = $originalCargoHome
    Pop-Location
}
