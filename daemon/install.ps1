# divan — set up the daemon on this Windows PC.
#
#   powershell -ExecutionPolicy Bypass -File .\daemon\install.ps1
#
# Works without administrator rights (Windows PowerShell 5.1 or newer):
#   * venv beside this script + `pip install -e .`
#   * reachability from the phone: `tailscale serve` forwards <tailscale-ip>:8790 to the
#     daemon on 127.0.0.1 (no firewall rule needed). Without the Tailscale CLI it falls
#     back to a firewall rule for the Tailscale range, which does need an elevated shell.
#   * autostart: a Scheduled Task at logon when allowed, else an HKCU Run entry. Both run
#     %USERPROFILE%\.divan\start.ps1, a hidden supervisor that restarts the daemon
#     if it crashes.
#   * prints a pairing link/QR for the phone.
#
# Undo everything:  .venv\Scripts\python.exe -m divan uninstall
$ErrorActionPreference = "Stop"
$Dir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $env:DIVAN_HOME) { $env:DIVAN_HOME = Join-Path $env:USERPROFILE ".divan" }
$ExplicitPort = [bool]$env:DIVAN_PORT
$Port = if ($ExplicitPort) { $env:DIVAN_PORT } else { "8790" }
if ($Port -notmatch '^\d+$' -or [int]$Port -lt 1 -or [int]$Port -gt 65535) {
  throw "DIVAN_PORT '$Port' is not a valid TCP port (1-65535)."
}
$RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"

function Say($m) { Write-Host "-> $m" -ForegroundColor Cyan }
function Warn($m) { Write-Host "!  $m" -ForegroundColor Yellow }
# Run a native command with stderr folded into the output. Under $ErrorActionPreference =
# "Stop", Windows PowerShell 5.1 would otherwise turn any stderr line into a terminating error.
function Quiet([scriptblock]$sb) { $ErrorActionPreference = "Continue"; & $sb 2>&1 }

function Get-PortListeners([string]$LocalPort) {
  @(Get-NetTCPConnection -LocalPort ([int]$LocalPort) -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -in @("127.0.0.1", "0.0.0.0", "::1", "::") })
}

function Test-ListenerOwned([string]$LocalPort, [int]$ExpectedPid = 0) {
  $conns = Get-PortListeners $LocalPort
  if ($conns.Count -eq 0) { return $false }
  foreach ($c in $conns) {
    if ($ExpectedPid -gt 0) {
      if ($c.OwningProcess -ne $ExpectedPid) { return $false }
    } else {
      $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $($c.OwningProcess)" -ErrorAction SilentlyContinue
      if (-not $proc) { return $false }
      $owner = Invoke-CimMethod -InputObject $proc -MethodName GetOwner -ErrorAction SilentlyContinue
      if (-not $owner -or $owner.User -ne $env:USERNAME) { return $false }
    }
  }
  return $true
}

# --- prerequisites ----------------------------------------------------------
$SysPy = Get-Command python -ErrorAction SilentlyContinue
if (-not $SysPy) { $SysPy = Get-Command python3 -ErrorAction SilentlyContinue }
if (-not $SysPy) { throw "python not found. Install Python 3.11-3.13 from python.org and re-run." }
$ver = (Quiet { & $SysPy.Source -c "import sys; print('%d.%d' % sys.version_info[:2])" } | Out-String).Trim()
if ($ver -notmatch '^\d+\.\d+$') { throw "'$($SysPy.Source)' is not a working Python (Microsoft Store alias?). Install Python 3.11-3.13 from python.org." }
$pyOk = (Quiet { & $SysPy.Source -c "import sys; print(int(sys.version_info >= (3, 11)))" } | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $pyOk -ne "1") {
  throw "Python 3.11 or newer is required (found $ver). Install Python 3.11-3.13 from python.org and re-run."
}
if ($ver -notmatch '^3\.(11|12|13)$') { Warn "python $ver - 3.11-3.13 is what this is tested on" }

function Ask($q) {                       # $env:DIVAN_YES = "1" answers yes
  if ($env:DIVAN_YES -eq "1") { return $true }
  $a = Read-Host "$q [Y/n]"
  return ($a -eq "" -or $a -match '^[yY]')
}

function Ensure-Node {
  if (Get-Command npm -ErrorAction SilentlyContinue) { return $true }
  Warn "Node.js (npm) not found — it is needed to install the claude/codex CLIs"
  if (Get-Command winget -ErrorAction SilentlyContinue) {
    if (Ask "install Node.js LTS with winget?") {
      winget install --id OpenJS.NodeJS.LTS -e --accept-source-agreements --accept-package-agreements | Out-Host
      $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                  [Environment]::GetEnvironmentVariable("Path", "User")
      if (Get-Command npm -ErrorAction SilentlyContinue) { return $true }
      Warn "Node installed, but npm is not on PATH yet — close and reopen PowerShell, then re-run"
      return $false
    }
  }
  Warn "install Node.js yourself (nodejs.org), then re-run this script"
  return $false
}

function Ensure-Cli($bin, $pkg) {
  $existing = Get-Command $bin -ErrorAction SilentlyContinue
  if ($existing) { Say "$bin already installed"; return }
  if (-not (Ensure-Node)) { return }
  if (-not (Ask "install the $bin CLI (npm i -g $pkg)?")) {
    Warn "skipped $bin — those chats will fail until it is installed"; return
  }
  npm install -g $pkg | Out-Host
  if (Get-Command $bin -ErrorAction SilentlyContinue) { Say "$bin installed" }
  else { Warn "$bin installed by npm but not on PATH — the daemon finds it anyway" }
}

if ($env:DIVAN_NO_CLIS -ne "1") {
  Ensure-Cli "claude" "@anthropic-ai/claude-code"
  Ensure-Cli "codex"  "@openai/codex"
}
$ts = Get-Command tailscale -ErrorAction SilentlyContinue
if ($ts) { $Tailscale = $ts.Source }
elseif (Test-Path "C:\Program Files\Tailscale\tailscale.exe") { $Tailscale = "C:\Program Files\Tailscale\tailscale.exe" }
else { $Tailscale = $null; Warn "Tailscale not found - the phone can only reach this PC over Tailscale" }

# --- venv + package ---------------------------------------------------------
$Logs = Join-Path $env:DIVAN_HOME "logs"
New-Item -ItemType Directory -Force -Path $Logs | Out-Null
$Launcher = Join-Path $env:DIVAN_HOME "start.ps1"
$Suffix = (& $SysPy.Source -c "import hashlib, os, pathlib; b = (pathlib.Path(os.environ['USERPROFILE']).expanduser().resolve() / '.divan'); t = pathlib.Path(os.environ['DIVAN_HOME']).expanduser().resolve(); print('' if t == b else hashlib.sha256(str(t).encode('utf-8')).hexdigest()[:8])" | Out-String).Trim()
$TaskName = if ($Suffix) { "divan-$Suffix" } else { "divan" }

# Stop a daemon/supervisor from a previous install of this DIVAN_HOME before touching .venv.
$prevSups = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
  Where-Object { $_.ProcessId -ne $PID -and $_.Name -match '^powershell' -and $_.CommandLine -like "*$Launcher*" })
foreach ($sup in $prevSups) {
  Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.ParentProcessId -eq $sup.ProcessId } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Stop-Process -Id $sup.ProcessId -Force -ErrorAction SilentlyContinue
}

$Venv = Join-Path $Dir ".venv"
$Seed = Join-Path $Dir ".venv-initial"
$Py = Join-Path $Venv "Scripts\python.exe"
$venvOk = $false
if (Test-Path $Py) {
  $vOk = (Quiet { & $Py -c "import sys; print(int(sys.version_info >= (3, 11)))" } | Out-String).Trim()
  $venvOk = ($LASTEXITCODE -eq 0 -and $vOk -eq "1")
}
if (-not $venvOk) {
  if (Test-Path $Venv) {
    Say "recreating venv at $Venv (requires Python 3.11 or newer)"
    $item = Get-Item -LiteralPath $Venv -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
      cmd /c rmdir "$Venv" | Out-Null
    } else {
      Remove-Item -Recurse -Force $Venv
    }
  } else {
    Say "creating venv at $Venv"
  }
  if (Test-Path $Seed) { Remove-Item -Recurse -Force $Seed }
  & $SysPy.Source -m venv $Seed
  cmd /c mklink /J "$Venv" "$Seed" | Out-Null
} else {
  # Turn an existing plain .venv folder into a junction so future dependency
  # updates can repoint .venv while the running process holds handles in the target.
  $item = Get-Item -LiteralPath $Venv -Force -ErrorAction SilentlyContinue
  if ($item -and -not ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    if (-not (Test-Path $Seed)) {
      Move-Item -Force -Path $Venv -Destination $Seed
      cmd /c mklink /J "$Venv" "$Seed" | Out-Null
    }
  }
}
Say "installing the daemon"
& $Py -m pip install --quiet --upgrade pip | Out-Host
& $Py -m pip install --quiet -e $Dir | Out-Host
# Always go through `python -m`: the generated divan.exe is an unsigned
# launcher that AppLocker-managed PCs refuse to run.
Quiet { & $Py -c "import divan" } | Out-Null
if ($LASTEXITCODE -ne 0) { throw "install finished but 'import divan' fails" }

if ((Get-PortListeners $Port).Count -gt 0 -and -not (Test-ListenerOwned $Port)) {
  if ($Tailscale) { Quiet { & $Tailscale serve "--tcp=$Port" off } | Out-Null }
  throw "Port $Port is held by another local user. Set DIVAN_PORT to a free port and re-run."
}

# Claude Code login is per-machine; the SDK ships its own CLI so PATH does not matter.
$ClaudeCli = (& $Py -c "import claude_agent_sdk, pathlib; p = pathlib.Path(claude_agent_sdk.__file__).parent / '_bundled' / 'claude.exe'; print(p if p.is_file() else '')" | Out-String).Trim()
if ($ClaudeCli) {
  $st = Quiet { & $ClaudeCli auth status } | Out-String
  if ($st -notmatch '"loggedIn":\s*true') {
    Warn "Claude Code is not logged in on this PC - Claude chats will fail until you sign in,"
    Warn "either from the phone app (Settings > Account) or here:  & '$ClaudeCli' login"
  }
} else { Warn "bundled claude CLI not found - Claude chats need 'claude' on PATH and logged in" }
if (-not (Get-Command codex -ErrorAction SilentlyContinue)) { Warn "'codex' not on PATH - Codex chats will fail until it is" }

# --- reachability from the phone --------------------------------------------
# Preferred: tailscaled owns <tailscale-ip>:$Port and forwards to the daemon on loopback
# while this user's daemon holds the port. Needs no firewall change and no admin.
$BindArgs = @()
$Reach = ""
$ServeTs = ""
if ($Tailscale) {
  Quiet { & $Tailscale serve --bg --tcp $Port "tcp://127.0.0.1:$Port" } | Out-Null
  $serveOk = ($LASTEXITCODE -eq 0)
  Quiet { & $Tailscale serve "--tcp=$Port" off } | Out-Null
  if ($serveOk) {
    $ServeTs = $Tailscale
    $BindArgs = @("--bind", "127.0.0.1")
    $Reach = "tailscale serve -> 127.0.0.1:$Port"
    Say "tailscale serve available for port $Port (enabled by supervisor once the daemon listens)"
  } else { Warn "tailscale serve failed - falling back to a firewall rule" }
}
if (-not $Reach) {
  $RuleName = if ($Suffix) { "divan-$Suffix (Tailscale only)" } else { "divan (Tailscale only)" }
  try {
    Remove-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue
    New-NetFirewallRule -DisplayName $RuleName -Direction Inbound -Action Allow `
      -Protocol TCP -LocalPort $Port -RemoteAddress 100.64.0.0/10 `
      -Profile Any -Description "Lets paired phones reach the divan daemon over Tailscale" | Out-Null
    $Reach = "firewall rule for 100.64.0.0/10"
    Say "firewall rule added for port $Port (Tailscale addresses only)"
  } catch {
    Warn "could not add the firewall rule (needs an elevated PowerShell). Either re-run elevated, or add it by hand:"
    Warn "  New-NetFirewallRule -DisplayName '$RuleName' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -RemoteAddress 100.64.0.0/10"
  }
}

# --- supervisor script ------------------------------------------------------
$BindLine = ""
if ($BindArgs.Count -gt 0) { $BindLine = ', "' + ($BindArgs -join '", "') + '"' }
$PortEnvLine = if ($ExplicitPort) { "`$env:DIVAN_PORT = `"$Port`"" } else { "" }
$launcherBody = @"
# divan supervisor - written by install.ps1, runs hidden at logon.
# Starts the daemon, forwards tailscale serve only while this user's process holds the port,
# and restarts it if it exits; quits if another instance of this user's daemon is already healthy.
`$Py        = "$Py"
`$Dir       = "$Dir"
`$Port      = "$Port"
`$Logs      = "$Logs"
`$Tailscale = "$ServeTs"
`$env:DIVAN_HOME = "$($env:DIVAN_HOME)"
$PortEnvLine
`$env:PYTHONUTF8 = "1"
`$DaemonArgs = @("-m", "divan", "serve"$BindLine)
# Cmdlets only (no .NET method calls): corporate PCs run PowerShell in ConstrainedLanguage mode.
function Quiet([scriptblock]`$sb) { `$ErrorActionPreference = "Continue"; & `$sb 2>&1 }
function WarnLog([string]`$msg) {
  Write-Warning `$msg
  `$stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
  Add-Content -Path (Join-Path `$Logs "serve.err.log") -Value "`$stamp ! `$msg" -ErrorAction SilentlyContinue
}
function Stop-Serve {
  if (`$Tailscale) { Quiet { & `$Tailscale serve "--tcp=`$Port" off } | Out-Null }
}
function Get-PortListeners {
  @(Get-NetTCPConnection -LocalPort ([int]`$Port) -State Listen -ErrorAction SilentlyContinue |
    Where-Object { `$_.LocalAddress -in @("127.0.0.1", "0.0.0.0", "::1", "::") })
}
function ListenerOwned([int]`$ExpectedPid = 0) {
  `$conns = Get-PortListeners
  if (`$conns.Count -eq 0) { return `$false }
  foreach (`$c in `$conns) {
    if (`$ExpectedPid -gt 0) {
      if (`$c.OwningProcess -ne `$ExpectedPid) { return `$false }
    } else {
      `$proc = Get-CimInstance Win32_Process -Filter "ProcessId = `$(`$c.OwningProcess)" -ErrorAction SilentlyContinue
      if (-not `$proc) { return `$false }
      `$owner = Invoke-CimMethod -InputObject `$proc -MethodName GetOwner -ErrorAction SilentlyContinue
      if (-not `$owner -or `$owner.User -ne `$env:USERNAME) { return `$false }
    }
  }
  return `$true
}
function Healthy([int]`$ExpectedPid = 0) {
  if (-not (ListenerOwned `$ExpectedPid)) { return `$false }
  try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://127.0.0.1:`$Port/health" | Out-Null; `$true } catch { `$false }
}
if (Healthy) { exit 0 }
Stop-Serve
if ((Get-PortListeners).Count -gt 0 -and -not (ListenerOwned)) {
  WarnLog "port `$Port is held by another local user; keeping tailscale serve off"
}
while (`$true) {
  `$PendingSwitch = Join-Path `$Dir ".venv-switch.json"
  if (Test-Path `$PendingSwitch) {
    try {
      `$sw = Get-Content `$PendingSwitch -Raw | ConvertFrom-Json
      if ((Test-Path `$sw.staged) -and (Test-Path `$sw.active)) {
        Move-Item -Force -Path `$sw.active -Destination `$sw.previous
        cmd /c mklink /J "`$(`$sw.active)" "`$(`$sw.staged)" | Out-Null
        if (-not (Test-Path `$sw.active)) { Move-Item -Force -Path `$sw.previous -Destination `$sw.active }
      }
    } catch {}
    Remove-Item -Force `$PendingSwitch -ErrorAction SilentlyContinue
  }
  if ((Get-PortListeners).Count -gt 0 -and -not (ListenerOwned)) {
    Stop-Serve
    WarnLog "port `$Port is held by another local user; retrying in 10s"
    Start-Sleep -Seconds 10
    continue
  }
  `$proc = Start-Process -FilePath `$Py -ArgumentList `$DaemonArgs -WorkingDirectory `$Dir -WindowStyle Hidden -PassThru ``
    -RedirectStandardOutput (Join-Path `$Logs "serve.out.log") -RedirectStandardError (Join-Path `$Logs "serve.err.log")
  `$served = `$false
  try {
    while (Get-Process -Id `$proc.Id -ErrorAction SilentlyContinue) {
      if (-not `$served -and (Healthy `$proc.Id)) {
        if (`$Tailscale) {
          Quiet { & `$Tailscale serve --bg --tcp `$Port "tcp://127.0.0.1:`$Port" } | Out-Null
        }
        `$served = `$true
        break
      }
      Start-Sleep -Milliseconds 500
    }
    if (Get-Process -Id `$proc.Id -ErrorAction SilentlyContinue) {
      Wait-Process -Id `$proc.Id -ErrorAction SilentlyContinue
    }
  } finally {
    Stop-Serve
  }
  Start-Sleep -Seconds 5
  if (Healthy) { exit 0 }
}
"@
$launcherBody | Set-Content -Path $Launcher -Encoding UTF8
$LaunchCmd = "powershell.exe"
$LaunchArgs = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Launcher`""

# --- start with Windows -----------------------------------------------------
$registered = ""
try {
  $action  = New-ScheduledTaskAction -Execute $LaunchCmd -Argument $LaunchArgs -WorkingDirectory $Dir
  $trigger = New-ScheduledTaskTrigger -AtLogOn
  $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "divan daemon" -ErrorAction Stop | Out-Null
  Remove-ItemProperty -Path $RunKey -Name $TaskName -ErrorAction SilentlyContinue
  $registered = "scheduled task '$TaskName'"
} catch {
  # Group policy often forbids task creation for standard users; a Run entry needs nothing.
  Set-ItemProperty -Path $RunKey -Name $TaskName -Value "$LaunchCmd $LaunchArgs"
  $registered = "HKCU Run entry '$TaskName'"
}
Say "autostart registered: $registered"

Start-Process -FilePath $LaunchCmd -ArgumentList $LaunchArgs -WindowStyle Hidden

# --- first pairing ----------------------------------------------------------
$up = $false
for ($i = 0; $i -lt 30; $i++) {
  if (Test-ListenerOwned $Port) {
    try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 "http://127.0.0.1:$Port/health" | Out-Null; $up = $true; break }
    catch {}
  }
  Start-Sleep -Seconds 1
}
if (-not $up) { Warn "daemon did not answer on 127.0.0.1:$Port - see $Logs\serve.err.log" }
Write-Host ""
Say "reachability: $Reach"
Say "pair your phone (open this link on the phone, or scan the QR):"
Write-Host ""
$env:PYTHONUTF8 = "1"
& $Py -m divan pair --name "$env:COMPUTERNAME phone"
