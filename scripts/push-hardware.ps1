<#
.SYNOPSIS
    Pushes the current repository state onto every MX5-Telemetry device.

.DESCRIPTION
    One command that gets your changes onto the car. Android runs in parallel with a
    single remote SSH transaction:

        android  build both MX5 Remote flavors. Parked installs with fastdeploy; Drive
                 goes through the parked app's system-installer helper with Google Play
                 attribution (confirm the normal Android Install/Update prompt once) so
                 Android Auto accepts the templated app without a Play Console track.
        arduino  build and upload the Nano LED firmware over local USB. If no Nano is
                 plugged into this PC, it automatically flashes the one wired to the Pi
                 instead (-RemoteArduino forces that).
        esp32    build and upload the round-display firmware via the Pi's USB.
        pi       `git pull` once on the Pi, install current service units/CAN script,
                 build before stopping, stop the display once, flash the selected
                 firmware, restart display + bt-agent + CAN once, then verify the
                 Bluetooth link is ready (adapter class/name, SDP, BLE advertising).

    The Pi and the ESP32 are updated from GitHub, so uncommitted work is committed and
    pushed first (disable with -NoGit, override the message with -CommitMessage).
    -NoGit never commits or pushes: remote targets are refused unless the tree is clean
    and HEAD matches origin/<branch>. Android-only (-Targets android -NoGit) still works
    from a dirty tree for fast local iteration.

    Only components whose sources changed since the last successful push are
    reflashed. That bookkeeping lives in .push-state.json (gitignored). Use -Force
    to reflash everything regardless, e.g. after swapping a board.

.PARAMETER Targets
    Which devices to update: all (default), android, arduino, esp32, pi.
    Accepts several, e.g. -Targets pi,esp32.

.PARAMETER PiHost
    Pi address to use instead of auto-discovery. Auto-discovery tries $env:PI_HOST,
    mx5pi.local, 192.168.1.23 and 10.62.26.67.

.PARAMETER PiUser
    SSH user on the Pi. Default pi.

.PARAMETER CommitMessage
    Commit message for the auto-commit. Defaults to a generated one that lists the
    areas that changed.

.PARAMETER NoGit
    Do not commit or push. Remote targets (Pi/ESP32/remote Nano) need the working tree
    clean and HEAD equal to origin/<branch>; otherwise they are refused. Android-only
    may run with a dirty tree and records a `dirty` state so the next clean deploy
    reinstalls it.

.PARAMETER AdbSerial
    Target a specific phone when several are attached (`adb devices` serial).

.PARAMETER ArduinoPort
    Explicit COM port for the Nano, e.g. COM5. Defaults to auto-detection.

.PARAMETER RemoteArduino
    Flash the Arduino through the Pi (/dev/ttyUSB0) instead of the local USB port.
    Also used automatically when no local Nano is detected.

.PARAMETER RemoteArduinoPort
    Serial port of the Nano on the Pi when flashing remotely. Default /dev/ttyUSB0.

.PARAMETER Esp32Port
    Serial port of the ESP32 on the Pi. Default /dev/ttyACM0.

.PARAMETER InstallPiDeps
    Also run `python3 -m pip install -r pi/ui/requirements.txt` on the Pi.

.PARAMETER Force
    Flash every selected device, even if its sources did not change.

.PARAMETER DryRun
    Print the commands without running them.

.EXAMPLE
    .\scripts\push-hardware.ps1

    Commit + push pending work, then update the phone, Nano, ESP32 and Pi.

.EXAMPLE
    .\scripts\push-hardware.ps1 -Targets esp32,pi -Force

    Reflash the display and restart the Pi UI without touching the phone or Nano.

.EXAMPLE
    .\scripts\push-hardware.ps1 -Targets android -NoGit

    Rebuild and reinstall the phone app from the current working tree.
#>
#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('all', 'android', 'arduino', 'esp32', 'pi')]
    [string[]]$Targets = @('all'),

    [string]$PiHost,
    [string]$PiUser = 'pi',
    [string]$CommitMessage,
    [switch]$NoGit,
    [string]$AdbSerial,
    [string]$ArduinoPort,
    [switch]$RemoteArduino,
    [string]$RemoteArduinoPort = '/dev/ttyUSB0',
    [string]$Esp32Port = '/dev/ttyACM0',
    [switch]$InstallPiDeps,
    [switch]$Force,
    [switch]$DryRun,
    [switch]$NoParallel,
    # Internal: child worker already had its plan decided by the parent.
    [switch]$SkipGitSync,
    [switch]$StrictAndroid,
    [string]$ResultFile
)

$ErrorActionPreference = 'Continue'

$RepoRoot    = Split-Path -Parent $PSScriptRoot
$StateFile   = Join-Path $RepoRoot '.push-state.json'
$PiRepoDir   = '~/MX5-Telemetry'
$PiService   = 'mx5-display.service'
$PiAgentService = 'mx5-bt-agent.service'
$ArduinoDir  = Join-Path $RepoRoot 'arduino'
$DisplayDir  = Join-Path $RepoRoot 'display'

# Source trees that belong to each device. A device is reflashed when anything
# under these paths changed since the last successful push.
$ComponentPaths = @{
    android = @('android/')
    arduino = @('arduino/', 'lib/', 'test/')
    esp32   = @('display/', 'lib/')
    pi      = @('pi/')
}

$script:StepNo   = 0
$script:Failures = New-Object System.Collections.ArrayList
$script:Warnings = New-Object System.Collections.ArrayList
$script:Status   = [ordered]@{}
$script:PiTarget = $null
$script:PiUnreachable = $false
$script:NeedsRemote   = $false
$script:NoGitDirty    = $false

# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------
function Write-Banner([string]$Text) {
    Write-Host ''
    Write-Host ('=' * 62) -ForegroundColor Cyan
    Write-Host "   $Text" -ForegroundColor Cyan
    Write-Host ('=' * 62) -ForegroundColor Cyan
}

function Write-Step([string]$Text) {
    $script:StepNo++
    Write-Host ''
    Write-Host ("[{0}] {1}" -f $script:StepNo, $Text) -ForegroundColor Cyan
}

function Write-Info([string]$Text) { Write-Host "    $Text" -ForegroundColor Gray }
function Write-Ok([string]$Text)   { Write-Host "    OK   $Text" -ForegroundColor Green }
function Write-Warn([string]$Text) {
    Write-Host "    WARN $Text" -ForegroundColor Yellow
    [void]$script:Warnings.Add($Text)
}
function Write-Fail([string]$Text) {
    Write-Host "    FAIL $Text" -ForegroundColor Red
    [void]$script:Failures.Add($Text)
}
function Write-Cmd([string]$Text)  { Write-Host "    > $Text" -ForegroundColor DarkGray }

function Set-Status([string]$Name, [string]$Text) {
    $script:Status[$Name] = $Text
}

# ---------------------------------------------------------------------------
# Process helpers
# ---------------------------------------------------------------------------
function Invoke-Native {
    <#
        Runs a native executable, echoes its output, and returns the exit code.
        Output is captured (not piped) so native stderr cannot turn into a
        terminating error under $ErrorActionPreference.
    #>
    param(
        [Parameter(Mandatory)][string]$Exe,
        [string[]]$Arguments = @(),
        [switch]$QuietOnSuccess,
        [switch]$Silent
    )

    Write-Cmd ("{0} {1}" -f $Exe, ($Arguments -join ' '))
    if ($DryRun) { return 0 }

    $output = & $Exe @Arguments 2>&1
    $code = $LASTEXITCODE

    if ($code -eq 0 -and $Silent) {
        # callers print their own success line
    }
    elseif ($code -eq 0 -and $QuietOnSuccess) {
        $last = @($output) | Where-Object { "$_" -match '\S' } | Select-Object -Last 1
        if ($last) { Write-Info "$last" }
    }
    else {
        foreach ($line in @($output)) { Write-Host "    $line" -ForegroundColor DarkGray }
    }
    return $code
}

function Get-SshArgs {
    return @(
        '-o', 'ConnectTimeout=8',
        '-o', 'ConnectionAttempts=1',
        '-o', 'StrictHostKeyChecking=accept-new',
        '-o', 'ServerAliveInterval=15',
        '-o', 'LogLevel=ERROR'
    )
}

function Invoke-Ssh {
    # Runs a single shell command on the Pi. Returns the exit code.
    param([Parameter(Mandatory)][string]$Command)

    Write-Cmd "ssh $script:PiTarget `"$Command`""
    if ($DryRun) { return 0 }

    $sshArgs = Get-SshArgs
    $output = & ssh @sshArgs $script:PiTarget $Command 2>&1
    $code = $LASTEXITCODE
    foreach ($line in @($output)) { Write-Host "    $line" -ForegroundColor DarkGray }
    return $code
}

function Invoke-SshCapture {
    # Runs a command on the Pi and returns both its output and exit code.
    param([Parameter(Mandatory)][string]$Command)

    Write-Cmd "ssh $script:PiTarget `"$Command`""
    if ($DryRun) { return [pscustomobject]@{ Code = 0; Output = @() } }

    $sshArgs = Get-SshArgs
    $output = @(& ssh @sshArgs $script:PiTarget $Command 2>&1)
    $code = $LASTEXITCODE
    foreach ($line in $output) { Write-Host "    $line" -ForegroundColor DarkGray }
    return [pscustomobject]@{ Code = $code; Output = $output }
}

# ---------------------------------------------------------------------------
# Tool discovery
# ---------------------------------------------------------------------------
function Resolve-PlatformIO {
    $candidates = @(
        (Join-Path $env:USERPROFILE '.platformio\penv\Scripts\pio.exe'),
        (Get-Command pio -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
        (Get-Command platformio -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue)
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    return $null
}

function Resolve-Adb {
    $roots = @($env:ANDROID_HOME, $env:ANDROID_SDK_ROOT, (Join-Path $env:LOCALAPPDATA 'Android\Sdk'))
    foreach ($r in $roots) {
        if (-not $r) { continue }
        $exe = Join-Path $r 'platform-tools\adb.exe'
        if (Test-Path $exe) { return $exe }
    }
    $onPath = Get-Command adb -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    return $null
}

function Resolve-Gradle {
    # Prefer the pinned Gradle the Android README uses, then the repo wrapper.
    $pinned = Join-Path $env:LOCALAPPDATA 'Android\gradle-8.11.1\bin\gradle.bat'
    if (Test-Path $pinned) { return $pinned }
    $wrapper = Join-Path $RepoRoot 'android\gradlew.bat'
    if (Test-Path $wrapper) { return $wrapper }
    $onPath = Get-Command gradle -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    return $null
}

function Resolve-JdkHome {
    # Gradle needs JAVA_HOME, and this machine has no java on PATH and no JAVA_HOME set,
    # so the build died with "JAVA_HOME is not set" after the script had already located
    # the SDK. Look for a JDK the same way the SDK is found instead of demanding setup.
    if ($env:JAVA_HOME -and (Test-Path (Join-Path $env:JAVA_HOME 'bin\java.exe'))) {
        return $env:JAVA_HOME
    }

    $onPath = Get-Command java -ErrorAction SilentlyContinue
    if ($onPath) {
        # <jdk>\bin\java.exe -> <jdk>
        $home = Split-Path (Split-Path $onPath.Source -Parent) -Parent
        if (Test-Path (Join-Path $home 'bin\java.exe')) { return $home }
    }

    $candidates = New-Object System.Collections.ArrayList
    if ($env:ANDROID_HOME) {
        # The SDK and a JDK unpacked side by side, which is what this repo's setup does.
        $sdkParent = Split-Path $env:ANDROID_HOME -Parent
        foreach ($name in @('jdk', 'jre')) {
            $dir = Join-Path $sdkParent $name
            [void]$candidates.Add($dir)
            if (Test-Path $dir) {
                foreach ($sub in @(Get-ChildItem $dir -Directory -ErrorAction SilentlyContinue)) {
                    [void]$candidates.Add($sub.FullName)
                }
            }
        }
    }
    foreach ($root in @(
        (Join-Path $env:ProgramFiles 'Android\Android Studio\jbr'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Android Studio\jbr'),
        (Join-Path $env:ProgramFiles 'Java'),
        (Join-Path $env:ProgramFiles 'Eclipse Adoptium'),
        (Join-Path $env:ProgramFiles 'Microsoft')
    )) {
        if (-not (Test-Path $root)) { continue }
        if (Test-Path (Join-Path $root 'bin\java.exe')) { [void]$candidates.Add($root); continue }
        # Versioned containers: take the newest first.
        foreach ($sub in @(Get-ChildItem $root -Directory -ErrorAction SilentlyContinue |
                           Sort-Object Name -Descending)) {
            [void]$candidates.Add($sub.FullName)
        }
    }

    foreach ($c in $candidates) {
        if ($c -and (Test-Path (Join-Path $c 'bin\java.exe'))) { return $c }
    }
    return $null
}

function Ensure-AndroidSdkEnv {
    if (-not $env:ANDROID_HOME) {
        $localProps = Join-Path $RepoRoot 'android\local.properties'
        if (Test-Path $localProps) {
            $line = Get-Content $localProps | Where-Object { $_ -match '^\s*sdk\.dir\s*=' } | Select-Object -First 1
            if ($line) {
                # local.properties is a Java properties file, so the path arrives escaped:
                # `sdk.dir=C\:\\Users\\me\\AndroidBuild\\sdk`. Replacing only the separators
                # left `C\:\Users\...` behind, and Join-Path then reported
                # "Cannot find drive C\", which surfaced as "adb not found" - the APKs were
                # built and never installed.
                $value = ($line -replace '^\s*sdk\.dir\s*=', '').Trim()
                $value = $value.Replace('/', '\')
                $value = $value -replace '\\\\', '\'
                $value = $value -replace '\\:', ':'
                $env:ANDROID_HOME = $value.TrimEnd('\')
                Write-Info "ANDROID_HOME=$env:ANDROID_HOME (from android/local.properties)"
            }
        }
        if (-not $env:ANDROID_HOME) {
            $fallback = Join-Path $env:LOCALAPPDATA 'Android\Sdk'
            if (Test-Path $fallback) { $env:ANDROID_HOME = $fallback }
        }
    }

    $jdk = Resolve-JdkHome
    if ($jdk) {
        $env:JAVA_HOME = $jdk
        Write-Info "JAVA_HOME=$env:JAVA_HOME"
    }
    elseif (-not $env:JAVA_HOME) {
        Write-Warn 'No JDK found (set JAVA_HOME); Gradle will fail without one.'
    }
}

# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------
function Invoke-Git {
    param([string[]]$Arguments)
    $output = & git -C $RepoRoot @Arguments 2>&1
    $code = $LASTEXITCODE
    return [pscustomobject]@{ Code = $code; Output = @($output) }
}

function Get-HeadSha {
    if ($DryRun) { return 'HEAD' }
    $r = Invoke-Git @('rev-parse', 'HEAD')
    if ($r.Code -ne 0) { return $null }
    return ("$($r.Output[0])").Trim()
}

function Get-CurrentBranch {
    $r = Invoke-Git @('rev-parse', '--abbrev-ref', 'HEAD')
    if ($r.Code -ne 0) { return 'HEAD' }
    return ("$($r.Output[0])").Trim()
}

function Get-ChangedAreas([string[]]$Porcelain) {
    $areas = New-Object System.Collections.ArrayList
    $map = @(
        @{ Pattern = 'android/'; Label = 'Android' },
        @{ Pattern = 'display/'; Label = 'ESP32' },
        @{ Pattern = 'arduino/'; Label = 'Arduino' },
        @{ Pattern = 'lib/';     Label = 'FirmwareLibs' },
        @{ Pattern = 'pi/';      Label = 'Pi' },
        @{ Pattern = 'tools/';   Label = 'Tools' },
        @{ Pattern = 'scripts/'; Label = 'Scripts' },
        @{ Pattern = 'docs/';    Label = 'Docs' }
    )
    foreach ($m in $map) {
        if ($Porcelain -match ([regex]::Escape($m.Pattern))) { [void]$areas.Add($m.Label) }
    }
    if ($areas.Count -eq 0) { [void]$areas.Add('misc') }
    return ($areas | Select-Object -Unique)
}

function Invoke-GitSync {
    <#
        Commits pending work and pushes it, because the Pi deploys by pulling from
        GitHub. Returns the commit SHA that the devices should end up running.
    #>
    $porcelain = @()
    $st = Invoke-Git @('status', '--porcelain')
    if ($st.Code -ne 0) {
        Write-Fail "git status failed: $($st.Output -join ' ')"
        return $null
    }
    $porcelain = @($st.Output | Where-Object { "$_" -match '\S' })
    $script:NoGitDirty = [bool]($NoGit -and $porcelain.Count -gt 0)

    if ($porcelain.Count -gt 0) {
        $areas = Get-ChangedAreas $porcelain
        Write-Info ("{0} uncommitted path(s) detected: {1}" -f $porcelain.Count, ($areas -join ', '))

        $message = if ($CommitMessage) {
            $CommitMessage
        } else {
            "Deploy: {0} - {1}" -f ($areas -join ', '), (Get-Date -Format 'yyyy-MM-dd HH:mm')
        }

        if ($NoGit) {
            if ($script:NeedsRemote) {
                Write-Fail "Working tree is dirty and -NoGit was used with remote targets: the Pi only pulls committed code from origin and cannot see local changes. Commit and push first, or run Android-only with -NoGit."
                return $null
            }
            else {
                Write-Info 'Working tree changes stay local (-NoGit).'
            }
        }
        elseif ($DryRun) {
            Write-Info "Would commit all changes as: $message"
        }
        else {
            $add = Invoke-Git @('add', '-A')
            if ($add.Code -ne 0) {
                Write-Fail "git add failed: $($add.Output -join ' ')"
                return $null
            }

            $commitCode = Invoke-Native -Exe 'git' -Arguments @('-C', $RepoRoot, 'commit', '-m', $message) -QuietOnSuccess
            if ($commitCode -ne 0) {
                Write-Fail "git commit failed"
                return $null
            }
            Write-Ok "Committed: $message"
        }
    }
    else {
        Write-Info 'Working tree is clean.'
    }

    if ($NoGit -and $script:NeedsRemote) {
        # Clean tree is not enough: if HEAD has unpushed commits, the Pi's `git pull`
        # would silently deploy a different commit than the one this plan measured.
        $branchName = Get-CurrentBranch
        $localSha = Get-HeadSha
        $remote = Invoke-Git @('rev-parse', '--verify', '--quiet', "origin/$branchName")
        $remoteSha = if ($remote.Code -eq 0 -and $remote.Output.Count -gt 0) { ("$($remote.Output[0])").Trim() } else { '' }
        if (-not $localSha -or -not $remoteSha -or $remoteSha -ne $localSha) {
            Write-Fail "-NoGit: HEAD is not the commit on origin/$branchName (local $($localSha -replace '(.{7}).*','$1'), origin $($remoteSha -replace '(.{7}).*','$1')). The Pi would deploy different code. Push first or drop -NoGit."
            return $null
        }
        Write-Info "-NoGit: HEAD $($localSha.Substring(0, [Math]::Min(7, $localSha.Length))) is already on origin/$branchName; remote will deploy that commit."
    }

    if (-not $NoGit) {
        $branch = Get-CurrentBranch
        $ahead = 0
        if (-not $DryRun) {
            $count = Invoke-Git @('rev-list', '--count', "origin/$branch..HEAD")
            if ($count.Code -eq 0) { $ahead = [int]("$($count.Output[0])").Trim() }
            else { $ahead = 1 }   # no upstream tracking branch yet
        }

        if ($ahead -eq 0) {
            if ($DryRun -and $porcelain.Count -gt 0 -and -not $NoGit) {
                Write-Info "Would push the new commit to origin/$branch."
            }
            else {
                Write-Info "Nothing to push; origin/$branch is up to date."
            }
        }
        else {
            $pushArgs = @('-C', $RepoRoot, 'push')
            if ($DryRun) { $pushArgs = @('-C', $RepoRoot, 'push', '-u', 'origin', $branch) }
            elseif ($ahead -eq 1) {
                $hasUpstream = (Invoke-Git @('rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{u}')).Code -eq 0
                if (-not $hasUpstream) { $pushArgs = @('-C', $RepoRoot, 'push', '-u', 'origin', $branch) }
            }

            $pushCode = Invoke-Native -Exe 'git' -Arguments $pushArgs -QuietOnSuccess
            if ($pushCode -ne 0) {
                Write-Fail "git push failed; the Pi would deploy stale code."
                return $null
            }
            Write-Ok "Pushed to origin/$branch."
        }
    }

    return (Get-HeadSha)
}

# ---------------------------------------------------------------------------
# Change detection
# ---------------------------------------------------------------------------
function Read-PushState {
    if (-not (Test-Path $StateFile)) { return [pscustomobject]@{} }
    try {
        $parsed = Get-Content $StateFile -Raw | ConvertFrom-Json
        if ($null -eq $parsed) { return [pscustomobject]@{} }
        return $parsed
    }
    catch { return [pscustomobject]@{} }
}

function Save-PushState($State) {
    if ($DryRun) { return }
    try {
        $State | ConvertTo-Json -Depth 5 | Set-Content -Path $StateFile -Encoding UTF8
    }
    catch {
        Write-Warn "Could not write $StateFile ($($_.Exception.Message))"
    }
}

function Test-ComponentChanged {
    <#
        True when any path owned by $Component differs between the last successful
        push of that component and $HeadSha. Unknown/absent state means "changed".
    #>
    param([string]$Component, [string]$HeadSha, $State)

    if ($Force) { return $true }
    if ($DryRun) { return $true }

    $paths = $ComponentPaths[$Component]
    if (-not $paths) { return $true }

    # Uncommitted or untracked work under this component always counts as a change
    # (matters for -NoGit, where HEAD does not move).
    $dirty = Invoke-Git (@('status', '--porcelain', '--') + $paths)
    if ($dirty.Code -eq 0 -and @($dirty.Output | Where-Object { "$_" -match '\S' }).Count -gt 0) {
        return $true
    }

    $lastSha = $null
    if ($State -and $State.PSObject.Properties.Name -contains $Component) {
        $lastSha = $State.$Component.sha
    }
    if (-not $lastSha) { return $true }
    # A dirty -NoGit local build is never a clean commit; force the next clean deploy
    # to reinstall rather than trusting stale state.
    if ($lastSha -eq 'dirty') { return $true }

    $exists = Invoke-Git @('rev-parse', '--verify', '--quiet', "$lastSha^{commit}")
    if ($exists.Code -ne 0) { return $true }

    $diff = Invoke-Git (@('diff', '--name-only', $lastSha, $HeadSha, '--') + $paths)
    if ($diff.Code -ne 0) { return $true }
    return (@($diff.Output | Where-Object { "$_" -match '\S' }).Count -gt 0)
}

function Set-ComponentDeployed {
    param([string]$Component, [string]$HeadSha, $State)
    if (-not $State) { return }
    $entry = [pscustomobject]@{ sha = $HeadSha; at = (Get-Date).ToString('o') }
    if ($State.PSObject.Properties.Name -contains $Component) { $State.$Component = $entry }
    else { $State | Add-Member -NotePropertyName $Component -NotePropertyValue $entry -Force }
}

# ---------------------------------------------------------------------------
# Pi connectivity
# ---------------------------------------------------------------------------
function Test-TcpPortFast {
    param([string]$HostName, [int]$Port = 22, [int]$TimeoutMs = 900)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $ar = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $ar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) { return $false }
        $client.EndConnect($ar)
        return $true
    }
    catch { return $false }
    finally { try { $client.Close() } catch { } }
}

function Resolve-PiTarget {
    if ($script:PiTarget) { return $script:PiTarget }
    if ($script:PiUnreachable) { return $null }

    $candidates = New-Object System.Collections.ArrayList
    if ($PiHost) {
        [void]$candidates.Add($PiHost)
    }
    else {
        foreach ($c in @($env:PI_HOST, '192.168.1.23', 'mx5pi.local', '10.62.26.67')) {
            if ($c -and -not $candidates.Contains($c)) { [void]$candidates.Add($c) }
        }
    }

    if ($DryRun) {
        $first = "$($candidates[0])"
        $script:PiTarget = if ($first -match '@') { $first } else { "$PiUser@$first" }
        Write-Info "Dry run: assuming Pi at $script:PiTarget"
        return $script:PiTarget
    }

    # Accept both `host` and `user@host` in -PiHost / PI_HOST.
    $endpoints = @($candidates | ForEach-Object {
        $text = "$_"
        if ($text -match '^([^@]+)@(.+)$') {
            [pscustomobject]@{ HostName = $Matches[2]; Target = $text; Label = $text }
        }
        else {
            [pscustomobject]@{ HostName = $text; Target = "$PiUser@$text"; Label = $text }
        }
    })

    # A dead address with ssh ConnectTimeout=8 used to cost 8 seconds before the
    # next candidate was tried. A sub-second TCP probe filters those out first.
    $reachable = @($endpoints | Where-Object { Test-TcpPortFast -HostName $_.HostName -Port 22 })
    if ($reachable.Count -eq 0) {
        Write-Warn "No SSH port open on: $($endpoints.Label -join ', ')"
        $script:PiUnreachable = $true
        return $null
    }

    $sshArgs = Get-SshArgs
    foreach ($c in $reachable) {
        Write-Info "Probing $($c.Label) ..."
        $null = & ssh @sshArgs $c.Target 'echo ok' 2>&1
        if ($LASTEXITCODE -eq 0) {
            $script:PiTarget = $c.Target
            Write-Ok "Pi reachable at $script:PiTarget"
            return $script:PiTarget
        }
    }
    $script:PiUnreachable = $true
    return $null
}

# ---------------------------------------------------------------------------
# Device phases
# ---------------------------------------------------------------------------
function Install-DriveWithPlayAttribution {
    <#
        Android Auto refuses a Car App Library app whose install source is not
        Google Play (CAR.AUTH isPackageAllowed=false), and the developer "Unknown
        sources" toggle does not cover templated apps. A normal adb install is
        recorded as com.android.shell.

        The parked app ships a tiny helper (InstallDriveActivity) that hands the
        APK to the phone's system package installer with Play attribution. adb
        stages the APK, launches that helper, and waits for the user to confirm
        the normal Android install/update prompt once.
    #>
    param(
        [Parameter(Mandatory)][string]$Adb,
        [string[]]$AdbPrefix = @(),
        [Parameter(Mandatory)][string]$ApkPath
    )

    $pkg = 'com.mx5.remote.drive'
    $staged = '/sdcard/Android/data/com.mx5.remote/files/install/mx5-drive.apk'

    if ($DryRun) {
        Write-Cmd "adb push $ApkPath $staged"
        Write-Cmd 'adb shell am start -n com.mx5.remote/.InstallDriveActivity  # confirms Play-attributed install on the phone'
        return $true
    }

    $dumpBefore = @(& $Adb @($AdbPrefix + @('shell', 'dumpsys', 'package', $pkg)) 2>&1) -join "`n"
    $m = [regex]::Match($dumpBefore, 'lastUpdateTime=([^\r\n]+)')
    $oldUpdate = if ($m.Success) { $m.Groups[1].Value.Trim() } else { '' }

    Write-Info 'Staging MX5 Drive for the system installer (Play install attribution)'
    $null = & $Adb @($AdbPrefix + @('shell', 'mkdir', '-p', '/sdcard/Android/data/com.mx5.remote/files/install')) 2>&1
    $null = & $Adb @($AdbPrefix + @('shell', 'appops', 'set', 'com.mx5.remote', 'REQUEST_INSTALL_PACKAGES', 'allow')) 2>&1
    $pushOut = @(& $Adb @($AdbPrefix + @('push', $ApkPath, $staged)) 2>&1) -join "`n"
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "Could not stage MX5 Drive: $pushOut"
        return $false
    }

    $launchOut = @(& $Adb @($AdbPrefix + @('shell', 'am', 'start', '-n', 'com.mx5.remote/.InstallDriveActivity')) 2>&1) -join "`n"
    if ($LASTEXITCODE -ne 0 -or $launchOut -match 'Error:') {
        Write-Warn "Could not launch the MX5 Drive installer helper: $launchOut"
        return $false
    }

    Write-Info 'Tap Install/Update on the phone to finish MX5 Drive (Play-attributed install)...'
    $deadline = (Get-Date).AddSeconds(180)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 2
        $dump = @(& $Adb @($AdbPrefix + @('shell', 'dumpsys', 'package', $pkg)) 2>&1) -join "`n"
        $mLast = [regex]::Match($dump, 'lastUpdateTime=([^\r\n]+)')
        $last = if ($mLast.Success) { $mLast.Groups[1].Value.Trim() } else { '' }
        $installer = [regex]::Match($dump, 'installerPackageName=([^\r\n]+)')
        $inst = if ($installer.Success) { $installer.Groups[1].Value.Trim() } else { '' }
        if ($last -and $last -ne $oldUpdate -and $inst -eq 'com.android.vending') {
            Write-Ok "MX5 Drive installed with Play attribution (installer=$inst)."
            return $true
        }
    }

    Write-Warn 'MX5 Drive install was not confirmed within 180s (tap Install/Update on the phone, then rerun).'
    return $false
}

function Invoke-AndroidDeploy {
    Write-Step 'Android app (MX5 Remote + MX5 Drive)'
    $strictAndroid = [bool]($script:NeedsRemote -or $StrictAndroid)
    Ensure-AndroidSdkEnv

    $gradle = Resolve-Gradle
    if (-not $gradle) {
        Write-Fail 'Gradle not found (looked in %LOCALAPPDATA%\Android, android\gradlew.bat, PATH).'
        Set-Status 'Android' 'FAILED (no gradle)'
        return $false
    }

    $apks = @(
        @{ Flavor = 'parked'; Path = Join-Path $RepoRoot 'android\mx5-remote\build\outputs\apk\parked\debug\mx5-remote-parked-debug.apk' },
        @{ Flavor = 'drive';  Path = Join-Path $RepoRoot 'android\mx5-remote\build\outputs\apk\drive\debug\mx5-remote-drive-debug.apk' }
    )

    Write-Info 'Building both flavors...'
    $buildArgs = @('-p', (Join-Path $RepoRoot 'android'), '--console=plain', '-q',
                   ':mx5-remote:assembleParkedDebug', ':mx5-remote:assembleDriveDebug')
    $buildWatch = [System.Diagnostics.Stopwatch]::StartNew()
    $buildCode = Invoke-Native -Exe $gradle -Arguments $buildArgs -Silent
    $buildWatch.Stop()
    if ($buildCode -ne 0) {
        Write-Fail 'Gradle build failed.'
        Set-Status 'Android' 'FAILED (build)'
        return $false
    }
    Write-Ok ("Build succeeded in {0:N1}s." -f $buildWatch.Elapsed.TotalSeconds)

    foreach ($apk in $apks) {
        if (-not $DryRun -and -not (Test-Path $apk.Path)) {
            Write-Fail "Missing APK: $($apk.Path)"
            Set-Status 'Android' 'FAILED (missing apk)'
            return $false
        }
    }

    $adb = Resolve-Adb
    if (-not $adb) {
        if ($strictAndroid) {
            Write-Fail 'adb not found; cannot install the phone apps for a full deployment.'
            Set-Status 'Android' 'FAILED (adb missing)'
        }
        else {
            Write-Warn 'adb not found; APKs were built but cannot be installed.'
            Set-Status 'Android' 'BUILT (adb missing)'
        }
        return $false
    }

    $adbPrefix = @()
    if ($AdbSerial) { $adbPrefix = @('-s', $AdbSerial) }
    elseif (-not $DryRun) {
        # Match the device rows directly instead of skipping a fixed number of lines:
        # adb can print "daemon started" lines on stderr, which changes the header index.
        $adbLines = @(& $adb devices 2>&1)
        $devices = @($adbLines | Where-Object { "$_" -match '^\S+\s+device(\s|$)' })
        $unauthorized = @($adbLines | Where-Object { "$_" -match '^\S+\s+unauthorized(\s|$)' })
        if ($devices.Count -eq 0) {
            if ($unauthorized.Count -gt 0) {
                $reason = 'Phone is connected but unauthorized; accept the USB debugging prompt on the phone.'
                $failStatus = 'FAILED (phone unauthorized)'
            }
            else {
                $reason = 'No phone detected by adb; plug in USB or run adb connect.'
                $failStatus = 'FAILED (no phone)'
            }
            if ($strictAndroid) {
                Write-Fail $reason
                Set-Status 'Android' $failStatus
            }
            else {
                Write-Warn "$reason APKs were built but not installed."
                Set-Status 'Android' 'BUILT (no device)'
            }
            return $false
        }
        if ($devices.Count -gt 1) {
            Write-Warn ("{0} devices attached; use -AdbSerial to pick one. Using the first." -f $devices.Count)
        }
        $serial = ("$($devices[0])").Split()[0]
        $adbPrefix = @('-s', $serial)
        Write-Info "Installing to $serial"
    }

    $installed = New-Object System.Collections.ArrayList
    $drivePending = $false
    foreach ($apk in $apks) {
        $installWatch = [System.Diagnostics.Stopwatch]::StartNew()
        if ($apk.Flavor -eq 'drive') {
            # The drive flavor is a Car App Library app; Android Auto only accepts it
            # when the system installer records Google Play as the installer package.
            $play = Install-DriveWithPlayAttribution -Adb $adb -AdbPrefix $adbPrefix -ApkPath $apk.Path
            if ($play) {
                $installWatch.Stop()
                [void]$installed.Add($apk.Flavor)
                Write-Ok ("Installed drive flavor with Play attribution in {0:N1}s." -f $installWatch.Elapsed.TotalSeconds)
                continue
            }
            $drivePending = $true
            Write-Warn 'Falling back to a normal adb install for MX5 Drive; Android Auto may refuse it until installed via the helper prompt.'
        }

        # Fast deploy patches an existing install instead of pushing the whole APK; fall
        # back to a pushed (non-streaming) install when the phone has no existing copy or
        # the deploy agent is unavailable.
        $installArgs = $adbPrefix + @('install', '-r', '-d', '--fastdeploy', $apk.Path)
        $code = Invoke-Native -Exe $adb -Arguments $installArgs -Silent
        if ($code -ne 0) {
            Write-Info "Fast deploy unavailable for $($apk.Flavor); retrying with --no-streaming."
            $installArgs = $adbPrefix + @('install', '-r', '-d', '--no-streaming', $apk.Path)
            $code = Invoke-Native -Exe $adb -Arguments $installArgs -Silent
        }
        $installWatch.Stop()
        if ($code -ne 0) {
            Write-Fail "Failed to install $($apk.Flavor) flavor."
            Set-Status 'Android' "FAILED ($($apk.Flavor) install)"
            return $false
        }
        [void]$installed.Add($apk.Flavor)
        Write-Ok ("Installed {0} flavor in {1:N1}s." -f $apk.Flavor, $installWatch.Elapsed.TotalSeconds)
    }

    if ($drivePending) {
        Write-Fail 'MX5 Drive was not confirmed as a Play-attributed install; Android Auto may hide it. Unlock the phone, tap Install/Update on the prompt, and rerun -Targets android.'
        Set-Status 'Android' ('FAILED (drive Play attribution not confirmed; parked installed)')
        return $false
    }
    Set-Status 'Android' ('INSTALLED (' + ($installed -join ' + ') + ')')
    return $true
}

function Get-LocalArduinoPort {
    if ($ArduinoPort) { return $ArduinoPort }

    $pio = Resolve-PlatformIO
    $ports = @()
    if ($pio) {
        $raw = & $pio device list --json-output 2>$null
        if ($raw) {
            # -InputObject, not a pipe: piping the JSON text into ConvertFrom-Json on
            # PowerShell 5.1 yields ONE object whose members are arrays, so `port` came
            # back as "COM4 COM3 COM5" and the upload was attempted on all three at once.
            try { $ports = @(ConvertFrom-Json -InputObject ($raw -join "`n")) } catch { $ports = @() }
        }
    }

    if ($ports.Count -eq 0) {
        # Fall back to whatever Windows reports.
        foreach ($name in [System.IO.Ports.SerialPort]::GetPortNames()) {
            $ports += [pscustomobject]@{ port = $name; description = ''; hwid = '' }
        }
    }

    $ports = @($ports | Where-Object { $_.port })
    # A Bluetooth serial device is never an Arduino, and listing it only makes the
    # "is there exactly one unknown port?" fallback below guess wrong.
    $ports = @($ports | Where-Object { "$($_.hwid)" -notmatch 'BTHENUM' })
    if ($ports.Count -eq 0) { return $null }

    # CH340 (1A86) / FTDI (0403) / genuine USB serial are what Nanos show up as.
    $known = @($ports | Where-Object {
        "$($_.hwid) $($_.description)" -match '1A86|CH340|0403|FTDI|USB.?SERIAL|Arduino'
    })

    if ($known.Count -ge 1) { return $known[0].port }
    # Do not guess an arbitrary lone COM port: an onboard/other serial device is not a
    # Nano and flashing it would fail (or worse). No match means flash the Pi's Nano.
    return $null
}

function Invoke-ArduinoLocalDeploy {
    param([Parameter(Mandatory)][string]$Port)
    Write-Step 'Arduino Nano (RPM LED strip, local USB)'

    $pio = Resolve-PlatformIO
    if (-not $pio) {
        Write-Fail 'PlatformIO not found; cannot build the Nano firmware.'
        Set-Status 'Arduino' 'FAILED (no pio)'
        return $false
    }

    Write-Info "Local Nano detected on $Port"
    $code = Invoke-Native -Exe $pio -Arguments @('run', '-d', $ArduinoDir, '-e', 'nano', '--target', 'upload', '--upload-port', $Port)
    if ($code -ne 0) {
        Write-Fail "Upload to $Port failed (close the serial monitor, or try -RemoteArduino)."
        Set-Status 'Arduino' "FAILED (upload $Port)"
        return $false
    }
    Write-Ok "Flashed over USB on $Port."
    Set-Status 'Arduino' "UPLOADED ($Port)"
    return $true
}

function Copy-ToPi {
    param(
        [Parameter(Mandatory)][string]$LocalPath,
        [Parameter(Mandatory)][string]$RemotePath
    )
    Write-Cmd "scp $LocalPath $script:PiTarget`:$RemotePath"
    if ($DryRun) { return 0 }
    $scpArgs = Get-SshArgs
    $output = & scp @scpArgs $LocalPath "$script:PiTarget`:$RemotePath" 2>&1
    $code = $LASTEXITCODE
    foreach ($line in @($output)) { Write-Host "    $line" -ForegroundColor DarkGray }
    return $code
}

function ConvertTo-ShSingleQuoted([string]$Value) {
    if ($null -eq $Value) { return "''" }
    return "'" + ($Value -replace "'", "'\''") + "'"
}

function Invoke-RemoteDeploy {
    <#
        One SSH transaction for the Pi, ESP32 and (when not plugged into this PC)
        the Nano. The remote script pulls git once, builds before stopping the
        display, flashes what was requested, restarts CAN + bt-agent + display once
        and verifies the link is ready. This replaces three separate SSH round trips
        and duplicate service restarts.
    #>
    param(
        [switch]$FlashEsp32,
        [switch]$FlashArduino,
        [switch]$DeployPi,
        [switch]$InstallDeps,
        [string]$HeadSha,
        [string]$Branch
    )

    Write-Step 'Raspberry Pi / ESP32 / remote Nano (single transaction)'

    $target = Resolve-PiTarget
    if (-not $target) {
        Write-Fail 'Pi unreachable.'
        if ($FlashEsp32) { Set-Status 'ESP32' 'FAILED (no Pi)' }
        if ($FlashArduino) { Set-Status 'Arduino' 'FAILED (no Pi)' }
        if ($DeployPi) { Set-Status 'Pi' 'FAILED (no Pi)' }
        return $false
    }

    $scriptPath = Join-Path $RepoRoot 'pi\scripts\deploy_remote.sh'
    if (-not (Test-Path $scriptPath)) {
        Write-Fail "Missing remote deploy script: $scriptPath"
        if ($FlashEsp32) { Set-Status 'ESP32' 'FAILED (missing remote script)' }
        if ($FlashArduino) { Set-Status 'Arduino' 'FAILED (missing remote script)' }
        if ($DeployPi) { Set-Status 'Pi' 'FAILED (missing remote script)' }
        return $false
    }

    $suffix = [guid]::NewGuid().ToString('N').Substring(0, 8)
    $remoteScript = "/tmp/mx5-deploy-remote-$suffix.sh"
    $normalized = Join-Path $env:TEMP ("mx5-deploy-remote-$suffix.sh")
    $copyOk = $false
    try {
        # The PC checkout can be CRLF (core.autocrlf=true). The Pi is Linux: send a
        # normalized LF copy so bash never sees \r in commands or comparisons.
        $raw = [System.IO.File]::ReadAllText($scriptPath)
        $lf = ($raw -replace "`r`n", "`n") -replace "`r", "`n"
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($normalized, $lf, $utf8NoBom)
        $copyOk = ((Copy-ToPi -LocalPath $normalized -RemotePath $remoteScript) -eq 0)
    }
    catch {
        Write-Fail "Could not prepare deploy_remote.sh: $($_.Exception.Message)"
        $copyOk = $false
    }
    finally {
        if (Test-Path -LiteralPath $normalized) {
            Remove-Item -LiteralPath $normalized -Force -ErrorAction SilentlyContinue
        }
    }
    if (-not $copyOk) {
        Write-Fail 'Could not copy deploy_remote.sh to the Pi.'
        if ($FlashEsp32) { Set-Status 'ESP32' 'FAILED (scp)' }
        if ($FlashArduino) { Set-Status 'Arduino' 'FAILED (scp)' }
        if ($DeployPi) { Set-Status 'Pi' 'FAILED (scp)' }
        return $false
    }

    $expectedBranch = if ($Branch) { $Branch } else { Get-CurrentBranch }
    $envArgs = @(
        "MX5_FLASH_ESP32=$(if ($FlashEsp32) { 1 } else { 0 })",
        "MX5_FLASH_ARDUINO=$(if ($FlashArduino) { 1 } else { 0 })",
        "MX5_ESP32_PORT=$(ConvertTo-ShSingleQuoted $Esp32Port)",
        "MX5_ARDUINO_PORT=$(ConvertTo-ShSingleQuoted $RemoteArduinoPort)",
        "MX5_INSTALL_DEPS=$(if ($InstallDeps) { 1 } else { 0 })",
        "MX5_PULL=1",
        "MX5_HEALTH_WAIT=40",
        "MX5_EXPECT_SHA=$(ConvertTo-ShSingleQuoted $HeadSha)",
        "MX5_EXPECT_BRANCH=$(ConvertTo-ShSingleQuoted $expectedBranch)"
    )
    $quotedRemote = ConvertTo-ShSingleQuoted $remoteScript
    $cmd = "chmod +x $quotedRemote && $($envArgs -join ' ') bash $quotedRemote"
    $captured = Invoke-SshCapture -Command $cmd
    $code = $captured.Code
    $text = ($captured.Output -join "`n")

    if ($code -ne 0) {
        $failLine = @($captured.Output | Where-Object { "$_" -match '^\s*\[deploy\]\s*FAIL\s+' } | Select-Object -Last 1)
        $detail = if ($failLine.Count -gt 0) {
            ("$($failLine[0])" -replace '^\s*\[deploy\]\s*FAIL\s+', '').Trim()
        }
        else {
            "remote script exited $code"
        }
        Write-Fail "Remote deploy failed on ${target}: $detail (see log above)."
        if ($FlashEsp32) { Set-Status 'ESP32' 'FAILED (see remote log)' }
        if ($FlashArduino) { Set-Status 'Arduino' 'FAILED (see remote log)' }
        if ($DeployPi) { Set-Status 'Pi' 'FAILED (see remote log)' }
        return $false
    }

    $okAll = $true
    if ($FlashEsp32) {
        Write-Ok "ESP32 firmware flashed via $target ($Esp32Port)."
        Set-Status 'ESP32' "UPLOADED (via $target)"
    }
    if ($FlashArduino) {
        Write-Ok "Nano firmware flashed via $target ($RemoteArduinoPort)."
        Set-Status 'Arduino' "UPLOADED (via $target)"
    }
    if ($DeployPi) {
        $btReady = $DryRun -or (($text -match 'Ready:\s+yes') -and ($text -match 'Result:\s+HEALTHY') -and ($text -match 'OK\s+Adapter name matches MX5 Pi Link'))
        if (-not $btReady) {
            Write-Fail 'Pi restarted, but the health check did not report Ready: yes; see log above.'
            Set-Status 'Pi' "FAILED (health not ready) ($target)"
            $okAll = $false
        }
        else {
            Write-Ok "Pi updated, restarted and checked via $target."
            Set-Status 'Pi' "UPDATED + RESTARTED ($target) + BT READY"
        }
    }
    return $okAll
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
Write-Banner 'MX5 Telemetry - Push to Hardware'

$selected = $Targets
if ($selected -contains 'all') { $selected = @('android', 'arduino', 'esp32', 'pi') }
$selected = @($selected | Select-Object -Unique)

$wantsAndroid = $selected -contains 'android'
$wantsArduino = $selected -contains 'arduino'
$wantsEsp32   = $selected -contains 'esp32'
$wantsPi      = $selected -contains 'pi'

# Decide where the Nano is attached before planning the remote transaction.
$localArduinoPort = $null
if ($wantsArduino -and -not $RemoteArduino) {
    $localArduinoPort = Get-LocalArduinoPort
}
$remoteArduino = $wantsArduino -and ($RemoteArduino -or -not $localArduinoPort)
$needsRemote = $wantsEsp32 -or $wantsPi -or $remoteArduino

Write-Info "Targets : $($selected -join ', ')"
Write-Info "Repo    : $RepoRoot"
if ($wantsArduino) {
    if ($localArduinoPort) { Write-Info "Nano    : local $localArduinoPort" }
    elseif ($remoteArduino) { Write-Info "Nano    : remote via Pi ($RemoteArduinoPort)" }
}
if ($wantsEsp32) { Write-Info "ESP32   : remote via Pi ($Esp32Port)" }
if ($DryRun)    { Write-Info 'Mode    : DRY RUN (no changes are made)' }
if ($Force)     { Write-Info 'Mode    : FORCE (every selected device is reflashed)' }
if ($NoGit)     { Write-Info 'Mode    : NO GIT (nothing committed or pushed)' }
if (-not $NoParallel -and $wantsAndroid -and $needsRemote -and -not $DryRun) {
    Write-Info 'Mode    : PARALLEL (Android builds while the Pi transaction runs)'
}

$started = Get-Date
$script:NeedsRemote = $needsRemote

# --- 1. Git sync -----------------------------------------------------------
if ($SkipGitSync) {
    $headSha = Get-HeadSha
    Write-Info 'Worker mode: reusing the parent checkout HEAD.'
}
else {
    Write-Step 'Syncing the repository'
    $headSha = Invoke-GitSync
}
$gitOk = [bool]$headSha

if (-not $gitOk) {
    if ($needsRemote) {
        Write-Fail 'Cannot update the Pi/ESP32 without a pushed commit.'
    }
    if ($wantsEsp32) { Set-Status 'ESP32' 'FAILED (git sync)' }
    if ($wantsPi)    { Set-Status 'Pi'    'FAILED (git sync)' }
    if ($remoteArduino) { Set-Status 'Arduino' 'FAILED (git sync)' }
    $wantsEsp32 = $false
    $wantsPi = $false
    if ($remoteArduino) { $remoteArduino = $false; $wantsArduino = $false }
}

# --- 2. Change detection ---------------------------------------------------
$state = Read-PushState
$plan = @{}
foreach ($c in @('android', 'arduino', 'esp32', 'pi')) {
    $wanted = ($c -eq 'android' -and $wantsAndroid) -or
              ($c -eq 'arduino' -and $wantsArduino) -or
              ($c -eq 'esp32' -and $wantsEsp32) -or
              ($c -eq 'pi' -and $wantsPi)
    if (-not $wanted) { continue }
    if ($SkipGitSync) { $plan[$c] = $true; continue }
    $plan[$c] = Test-ComponentChanged -Component $c -HeadSha $headSha -State $state
}

$skipped = @($plan.Keys | Where-Object { -not $plan[$_] })
if ($skipped.Count -gt 0) {
    Write-Info "Unchanged since last push (use -Force to reflash): $($skipped -join ', ')"
    foreach ($c in $skipped) {
        $label = @{ android = 'Android'; arduino = 'Arduino'; esp32 = 'ESP32'; pi = 'Pi' }[$c]
        Set-Status $label 'SKIPPED (unchanged)'
    }
}

# --- 3. Devices ------------------------------------------------------------
$deployed = @{}
$durations = [ordered]@{}

$remoteWanted = $plan['esp32'] -or $plan['pi'] -or ($plan['arduino'] -and $remoteArduino)
$canParallel = (-not $NoParallel) -and (-not $DryRun) -and (-not $SkipGitSync) -and
               $plan['android'] -and $remoteWanted

$androidProc = $null
$androidOutLog = $null
$androidErrLog = $null
$androidResultFile = $null
$androidWatch = $null

if ($canParallel) {
    $androidOutLog = Join-Path $env:TEMP ("mx5-android-out-" + [guid]::NewGuid().ToString('N') + '.log')
    $androidErrLog = Join-Path $env:TEMP ("mx5-android-err-" + [guid]::NewGuid().ToString('N') + '.log')
    $androidResultFile = Join-Path $env:TEMP ("mx5-android-result-" + [guid]::NewGuid().ToString('N') + '.json')
    $psExe = (Get-Process -Id $PID).Path
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"",
                 '-Targets', 'android', '-NoGit', '-Force', '-SkipGitSync', '-StrictAndroid',
                 '-ResultFile', "`"$androidResultFile`"")
    if ($AdbSerial) { $argList += @('-AdbSerial', $AdbSerial) }
    Write-Info 'IMPORTANT: Watch the phone. Tap Install/Update on the MX5 Drive system prompt as soon as it appears.'
    Write-Info 'Starting Android build/install in parallel with the remote transaction (Android log prints when the Pi finishes)...'
    $androidWatch = [System.Diagnostics.Stopwatch]::StartNew()
    $androidProc = Start-Process -FilePath $psExe -ArgumentList $argList -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $androidOutLog -RedirectStandardError $androidErrLog
}

if ($plan['arduino'] -and -not $remoteArduino) {
    $w = [System.Diagnostics.Stopwatch]::StartNew()
    $deployed['arduino'] = Invoke-ArduinoLocalDeploy -Port $localArduinoPort
    $w.Stop(); $durations['Arduino'] = $w.Elapsed.TotalSeconds
}

if ($remoteWanted) {
    $w = [System.Diagnostics.Stopwatch]::StartNew()
    $okRemote = Invoke-RemoteDeploy -FlashEsp32:([bool]$plan['esp32']) `
        -FlashArduino:([bool]($plan['arduino'] -and $remoteArduino)) `
        -DeployPi:([bool]$plan['pi']) `
        -InstallDeps:$InstallPiDeps `
        -HeadSha $headSha `
        -Branch (Get-CurrentBranch)
    $w.Stop()
    $remoteSec = $w.Elapsed.TotalSeconds
    if ($plan['esp32'])   { $deployed['esp32']   = [bool]($okRemote -and $script:Status['ESP32'] -notmatch 'FAILED'); $durations['ESP32']   = $remoteSec }
    if ($plan['pi'])      { $deployed['pi']      = [bool]($okRemote -and $script:Status['Pi'] -notmatch 'FAILED');    $durations['Pi']      = $remoteSec }
    if ($plan['arduino'] -and $remoteArduino) {
        $deployed['arduino'] = [bool]($okRemote -and $script:Status['Arduino'] -notmatch 'FAILED')
        $durations['Arduino'] = $remoteSec
    }
}

if ($androidProc) {
    $workerTimedOut = $false
    $finished = $androidProc.WaitForExit(600000)
    if (-not $finished) {
        $workerTimedOut = $true
        try { $androidProc.Kill() } catch { }
        Write-Fail 'Parallel Android worker timed out after 10 minutes.'
    }
    $androidWatch.Stop()
    foreach ($logPath in @($androidOutLog, $androidErrLog)) {
        if ($logPath -and (Test-Path $logPath)) {
            foreach ($line in @(Get-Content -Path $logPath -ErrorAction SilentlyContinue)) {
                Write-Host "    $line" -ForegroundColor DarkGray
            }
        }
    }
    $workerResult = $null
    if ($androidResultFile -and (Test-Path $androidResultFile)) {
        try { $workerResult = Get-Content $androidResultFile -Raw | ConvertFrom-Json } catch { }
    }
    $durations['Android'] = $androidWatch.Elapsed.TotalSeconds
    if ($workerResult) {
        $deployed['android'] = (-not $workerTimedOut) -and [bool]$workerResult.deployed
        if ($workerResult.status) { $script:Status['Android'] = [string]$workerResult.status }
        if (-not $workerTimedOut) {
            if (-not $deployed['android']) {
                $statusText = if ($workerResult.status) { [string]$workerResult.status } else { 'unknown failure' }
                Write-Fail "Android deploy did not complete ($statusText)."
            }
            elseif ($null -ne $androidProc.ExitCode -and $androidProc.ExitCode -ne 0) {
                # Only a known, non-zero code is a failure. Windows PowerShell leaves
                # ExitCode empty on a Start-Process -PassThru object once the child has
                # already exited (it depends on when the handle was cached), and treating
                # that unknown as a failure turned a clean parallel deploy into exit 1
                # while every component had in fact been installed and recorded.
                Write-Fail "Parallel Android worker exited with code $($androidProc.ExitCode) despite reporting success."
            }
        }
    }
    else {
        $deployed['android'] = $false
        Set-Status 'Android' 'FAILED (parallel worker)'
        if (-not $workerTimedOut) {
            Write-Fail 'Parallel Android worker did not report a result.'
        }
    }
    foreach ($tmp in @($androidOutLog, $androidErrLog, $androidResultFile)) {
        if ($tmp -and (Test-Path $tmp)) { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
    }
}
elseif ($plan['android']) {
    $w = [System.Diagnostics.Stopwatch]::StartNew()
    $deployed['android'] = Invoke-AndroidDeploy
    $w.Stop(); $durations['Android'] = $w.Elapsed.TotalSeconds
}

# --- 4. Remember what succeeded -------------------------------------------
# The parallel worker (SkipGitSync) never writes state; the parent records every
# component after both branches finish, so concurrent writers cannot clobber it.
if (-not $DryRun -and $headSha -and -not $SkipGitSync) {
    $stateSha = if ($script:NoGitDirty) { 'dirty' } else { $headSha }
    $changed = $false
    foreach ($c in $deployed.Keys) {
        if ($deployed[$c]) {
            Set-ComponentDeployed -Component $c -HeadSha $stateSha -State $state
            $changed = $true
        }
    }
    if ($changed) { Save-PushState $state }
}

# --- 5. Summary ------------------------------------------------------------
$elapsed = [int]((Get-Date) - $started).TotalSeconds

Write-Host ''
Write-Host ('-' * 62) -ForegroundColor Cyan
Write-Host '  Summary' -ForegroundColor Cyan
Write-Host ('-' * 62) -ForegroundColor Cyan

$order = @('Android', 'Arduino', 'ESP32', 'Pi')
foreach ($name in $order) {
    if (-not $script:Status.Contains($name)) { continue }
    $value = $script:Status[$name]
    $color = if ($value -match 'FAILED') { 'Red' } elseif ($value -match 'SKIPPED|BUILT') { 'Yellow' } else { 'Green' }
    $timing = if ($durations.Contains($name)) { "  ({0:N1}s)" -f $durations[$name] } else { '' }
    Write-Host ("  {0,-9} {1}{2}" -f $name, $value, $timing) -ForegroundColor $color
}

Write-Host ''
if ($script:Failures.Count -eq 0 -and $script:Warnings.Count -eq 0) {
    if ($DryRun) {
        Write-Host "  Dry run complete - no changes were made ($elapsed s)." -ForegroundColor Green
    }
    else {
        Write-Host "  Everything is on the hardware ($elapsed s)." -ForegroundColor Green
    }
}
else {
    if ($script:Warnings.Count -gt 0) {
        Write-Host "  Warnings:" -ForegroundColor Yellow
        foreach ($w in $script:Warnings) { Write-Host "    - $w" -ForegroundColor Yellow }
    }
    if ($script:Failures.Count -gt 0) {
        Write-Host "  Failures:" -ForegroundColor Red
        foreach ($f in $script:Failures) { Write-Host "    - $f" -ForegroundColor Red }
        Write-Host "  Finished with errors ($elapsed s)." -ForegroundColor Red
    }
    else {
        Write-Host "  Finished with warnings ($elapsed s)." -ForegroundColor Yellow
    }
}
Write-Host ''

if ($ResultFile) {
    try {
        @{
            deployed = [bool]($deployed['android'])
            status   = [string]$script:Status['Android']
            duration = if ($durations.Contains('Android')) { [double]$durations['Android'] } else { 0 }
        } | ConvertTo-Json -Compress | Set-Content -Path $ResultFile -Encoding UTF8
    }
    catch { }
}

if ($script:Failures.Count -gt 0) { exit 1 }
exit 0
