<#
.SYNOPSIS
    Mnemify - one-line installer and updater (Windows).

.DESCRIPTION
    Downloads the latest prebuilt Mnemify release ZIP (no git or Node.js
    required), installs the backend via setup.ps1, adds a `mnemify` command
    shim, registers the MCP server with any detected AI agents (Claude Code,
    Codex, Cursor, Antigravity), and starts Mnemify.

    One-line install from PowerShell:
      irm https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.ps1 | iex

    Update an existing install:
      $env:MNEMIFY_UPDATE='1'; irm https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.ps1 | iex

.NOTES
    Windows PowerShell 5.1 compatible: no ternaries, no null-coalescing.
#>
[CmdletBinding()]
param(
    [switch]$Update,
    [switch]$NoLaunch,
    [switch]$NoConnect
)

$ErrorActionPreference = 'Stop'

function Test-MnemifyInstalled {
    param([string]$Dir)
    return (Test-Path (Join-Path $Dir 'backend\.venv')) -and
           (Test-Path (Join-Path $Dir 'frontend\web\dist\index.html'))
}

function Resolve-MnemifyAppDir {
    if ($env:MNEMIFY_APP_DIR) {
        return $env:MNEMIFY_APP_DIR
    }
    return (Join-Path $env:USERPROFILE '.mnemify\app')
}

function Install-MnemifyCliShim {
    param([string]$AppDir)
    $exe = Join-Path $AppDir 'backend\.venv\Scripts\mnemify.exe'
    if (-not (Test-Path $exe)) { return }
    $binDir = Join-Path $env:USERPROFILE '.local\bin'
    try {
        if (-not (Test-Path $binDir)) {
            New-Item -ItemType Directory -Force -Path $binDir | Out-Null
        }
        $shim = Join-Path $binDir 'mnemify.cmd'
        $content = "@echo off`r`n`"$exe`" %*`r`n"
        Set-Content -Path $shim -Value $content -Encoding ascii
    } catch {
        # Non-fatal: users can still run via the Start Menu shortcut or mnemify.bat.
        $null = $_
    }
}

function Install-Mnemify {
    param(
        [bool]$DoUpdate,
        [bool]$SkipLaunch,
        [bool]$SkipConnect
    )

    if ($PSVersionTable.PSVersion.Major -lt 5) {
        throw 'Mnemify requires Windows PowerShell 5.1 or newer.'
    }

    # Older Windows PowerShell 5.1 defaults to TLS 1.0/1.1; GitHub requires TLS 1.2+.
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch {
        $null = $_
    }

    $repoSlug = 'mnemify-ai/mnemify'
    $appDir = Resolve-MnemifyAppDir
    $sw = [Diagnostics.Stopwatch]::StartNew()

    if ((-not $DoUpdate) -and (Test-MnemifyInstalled $appDir)) {
        Write-Host ("Mnemify is already installed in " + $appDir + " (set MNEMIFY_UPDATE=1 or pass -Update to refresh).")
    } else {
        if (Test-Path (Join-Path $appDir '.git')) {
            Write-Host ("Setting up the git checkout in " + $appDir)
        } else {
            Write-Host 'Finding the latest Mnemify release...'
            $headers = @{ 'User-Agent' = 'mnemify-installer' }
            $release = Invoke-RestMethod -Uri ("https://api.github.com/repos/" + $repoSlug + "/releases/latest") -Headers $headers
            $asset = $release.assets | Where-Object { $_.name -like 'mnemify-v*.zip' } | Select-Object -First 1
            if (-not $asset -or -not $asset.browser_download_url) {
                throw ("Could not find a release ZIP for " + $repoSlug + ". Download one from https://github.com/" + $repoSlug + "/releases/latest and run setup.bat.")
            }

            $tmp = Join-Path ([IO.Path]::GetTempPath()) ("mnemify-install-" + [Guid]::NewGuid().ToString('N'))
            New-Item -ItemType Directory -Force -Path $tmp | Out-Null
            try {
                $zipPath = Join-Path $tmp 'mnemify.zip'
                $extractDir = Join-Path $tmp 'x'
                Write-Host ("Downloading " + $asset.browser_download_url)
                Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zipPath -Headers $headers -UseBasicParsing
                Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force

                $srcDir = Get-ChildItem -Path $extractDir -Directory | Select-Object -First 1
                if (-not $srcDir -or -not (Test-Path (Join-Path $srcDir.FullName 'scripts\setup.ps1'))) {
                    throw 'The download does not look like a Mnemify release.'
                }

                if (-not (Test-Path $appDir)) {
                    New-Item -ItemType Directory -Force -Path $appDir | Out-Null
                }
                Copy-Item -Path (Join-Path $srcDir.FullName '*') -Destination $appDir -Recurse -Force
            } finally {
                if (Test-Path $tmp) {
                    Remove-Item -Path $tmp -Recurse -Force -ErrorAction SilentlyContinue
                }
            }
        }

        $prevNonInteractive = $env:MNEMIFY_NONINTERACTIVE
        $prevDesktopShortcut = $env:MNEMIFY_DESKTOP_SHORTCUT
        $env:MNEMIFY_NONINTERACTIVE = '1'
        $env:MNEMIFY_DESKTOP_SHORTCUT = '0'
        try {
            $ps51 = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
            $setupScript = Join-Path $appDir 'scripts\setup.ps1'
            & $ps51 -NoProfile -ExecutionPolicy Bypass -File $setupScript -NoLaunch
            if ($LASTEXITCODE -ne 0) {
                throw ("setup.ps1 exited with code " + $LASTEXITCODE)
            }
        } finally {
            $env:MNEMIFY_NONINTERACTIVE = $prevNonInteractive
            $env:MNEMIFY_DESKTOP_SHORTCUT = $prevDesktopShortcut
        }

        Write-Host ("`nMnemify installed in " + $appDir + " (" + [int]$sw.Elapsed.TotalSeconds + "s)")
    }

    Install-MnemifyCliShim -AppDir $appDir

    if (-not $SkipConnect) {
        $mnemifyExe = Join-Path $appDir 'backend\.venv\Scripts\mnemify.exe'
        if (Test-Path $mnemifyExe) {
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            try {
                & $mnemifyExe connect-agent --help 1>$null 2>$null
                $hasConnect = ($LASTEXITCODE -eq 0)
                if ($hasConnect) {
                    Write-Host "`nConnecting Mnemify MCP server to detected AI agents..."
                    # Non-fatal when no supported agent is installed yet; connect-agent
                    # still prints the manual stdio command for any MCP client.
                    & $mnemifyExe connect-agent
                } else {
                    Write-Host "`nNote: the downloaded Mnemify release does not include MCP (connect-agent) yet." -ForegroundColor Yellow
                    Write-Host 'Re-run with MNEMIFY_UPDATE=1 once a release with MCP support is published.' -ForegroundColor Yellow
                }
            } finally {
                $ErrorActionPreference = $prevEap
            }
            $global:LASTEXITCODE = 0
        }
    }

    if (-not $SkipLaunch) {
        Write-Host "`nStarting Mnemify. Your browser will open in a moment."
        $logHint = $env:MNEMIFY_LOG_DIR
        if (-not $logHint) { $logHint = Join-Path $env:LOCALAPPDATA 'Mnemify\logs' }
        Write-Host ("If nothing happens, look in " + (Join-Path $logHint 'launcher.log') + '.')
        $ps51 = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $launch = Join-Path $appDir 'scripts\mnemify.ps1'
        Start-Process -FilePath $ps51 -WorkingDirectory $appDir -WindowStyle Hidden -ArgumentList (
            '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $launch + '" -Gui'
        )
    }
}

$doUpdate = [bool]$Update -or ($env:MNEMIFY_UPDATE -eq '1')
$skipLaunch = [bool]$NoLaunch -or ($env:MNEMIFY_NO_LAUNCH -eq '1')
$skipConnect = [bool]$NoConnect -or ($env:MNEMIFY_NO_CONNECT -eq '1')

Install-Mnemify -DoUpdate $doUpdate -SkipLaunch $skipLaunch -SkipConnect $skipConnect
