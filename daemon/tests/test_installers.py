"""Daemon installer scripts (install.sh and install.ps1) and service naming.

    python -m pytest -q tests/test_installers.py

`install.sh` runs in a temporary checkout against stand-in tools on PATH so no
real launchd job, systemd unit or `~/.divan` folder is touched. `install.ps1`
is checked structurally (case-insensitive PowerShell variable bindings, the
ConstrainedLanguage-safe supervisor body, Python 3.11+ gating, per-home task
naming, and listener-bound `tailscale serve`), and parsed by `pwsh` when
PowerShell is present on the host.
"""
from __future__ import annotations

import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

DAEMON_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DAEMON_DIR))

from divan.__main__ import PLIST_LABEL, _uninstall_launchd, service_suffix  # noqa: E402


def _write_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _setup_unix_env(tmp_path: Path, *, py_ver: str = "3.12", os_name: str = "Darwin") -> tuple[Path, Path, dict]:
    """A scratch copy of install.sh with stand-ins for system commands."""
    checkout = tmp_path / "checkout"
    bin_dir = tmp_path / "bin"
    home = tmp_path / "home"
    logs = tmp_path / "calls.log"
    for d in (checkout, bin_dir, home):
        d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(DAEMON_DIR / "install.sh", checkout / "install.sh")

    major, minor = (int(x) for x in py_ver.split("."))
    real_py = sys.executable

    # Stand-in python3 reporting `py_ver` while running stdlib snippets on real Python.
    _write_exec(bin_dir / "python3", f"""#!/bin/sh
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
  v="$3"
  mkdir -p "$v/bin"
  cat > "$v/bin/python" <<'PYEOF'
#!/bin/sh
if [ "$1" = "-c" ]; then
  case "$2" in
    *version_info*)
      '{real_py}' -c "import sys; v = ({major}, {minor}); $(printf '%s' "$2" | sed 's/sys\\.version_info/v/g')"
      exit $?
      ;;
  esac
fi
exec '{real_py}' "$@"
PYEOF
  chmod 755 "$v/bin/python"
  cat > "$v/bin/pip" <<'PIPEOF'
#!/bin/sh
echo "pip $*" >> '{logs}'
exit 0
PIPEOF
  chmod 755 "$v/bin/pip"
  cat > "$v/bin/divan" <<'DIVEOF'
#!/bin/sh
echo "divan $*" >> '{logs}'
exit 0
DIVEOF
  chmod 755 "$v/bin/divan"
  exit 0
fi
if [ "$1" = "-c" ]; then
  case "$2" in
    *version_info*)
      '{real_py}' -c "import sys; v = ({major}, {minor}); $(printf '%s' "$2" | sed 's/sys\\.version_info/v/g')"
      exit $?
      ;;
  esac
fi
exec '{real_py}' "$@"
""")

    _write_exec(bin_dir / "uname", f"#!/bin/sh\necho '{os_name}'\n")
    _write_exec(bin_dir / "tailscale", "#!/bin/sh\nexit 0\n")
    _write_exec(bin_dir / "curl", "#!/bin/sh\nexit 0\n")
    _write_exec(bin_dir / "hostname", "#!/bin/sh\necho 'testbox'\n")
    _write_exec(bin_dir / "id", "#!/bin/sh\nif [ \"$1\" = \"-u\" ]; then echo 501; else echo ada; fi\n")
    for tool in ("launchctl", "systemctl", "loginctl"):
        _write_exec(bin_dir / tool, f"#!/bin/sh\necho '{tool} '\"$*\" >> '{logs}'\nexit 0\n")

    # Keep basic POSIX utilities reachable without exposing host uv or python3 first.
    for util in ("dirname", "pwd", "printf", "head", "mkdir", "chmod", "cat", "rm", "seq", "sleep", "sed"):
        found = shutil.which(util)
        if found and not (bin_dir / util).exists():
            (bin_dir / util).symlink_to(found)

    env = {
        "HOME": str(home),
        "PATH": str(bin_dir),
        "DIVAN_NO_CLIS": "1",
        "DIVAN_YES": "1",
    }
    return checkout, home, env


def test_install_sh_refuses_too_old_python_and_replaces_stale_venv(tmp_path):
    checkout, _home, env = _setup_unix_env(tmp_path, py_ver="3.9")
    r = subprocess.run(["/bin/bash", str(checkout / "install.sh")], env=env, capture_output=True, text=True)
    assert r.returncode != 0
    assert "3.11" in r.stderr
    assert not (checkout / ".venv").exists()

    # A stale 3.9 venv left from earlier is replaced once Python 3.12 is installed.
    stale_bin = checkout / ".venv" / "bin"
    stale_bin.mkdir(parents=True)
    _write_exec(stale_bin / "python", "#!/bin/sh\nexit 1\n")
    (checkout / ".venv" / "stale.marker").write_text("old")

    _checkout2, home2, env2 = _setup_unix_env(tmp_path, py_ver="3.12")
    old_umask = os.umask(0o022)
    try:
        r2 = subprocess.run(["/bin/bash", str(checkout / "install.sh")], env=env2, capture_output=True, text=True)
    finally:
        os.umask(old_umask)
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert not (checkout / ".venv" / "stale.marker").exists()
    assert stat.S_IMODE((home2 / ".divan").stat().st_mode) == 0o700


@pytest.mark.parametrize("os_name", ["Darwin", "Linux"])
def test_install_sh_second_divan_home_keeps_first_service(tmp_path, os_name):
    checkout, home, env = _setup_unix_env(tmp_path, py_ver="3.12", os_name=os_name)
    r1 = subprocess.run(["/bin/bash", str(checkout / "install.sh")], env=env, capture_output=True, text=True)
    assert r1.returncode == 0, r1.stdout + r1.stderr

    second_home = home / ".divan-work"
    env2 = {**env, "DIVAN_HOME": str(second_home), "DIVAN_PORT": "8791"}
    r2 = subprocess.run(["/bin/bash", str(checkout / "install.sh")], env=env2, capture_output=True, text=True)
    assert r2.returncode == 0, r2.stdout + r2.stderr

    suffix = service_suffix(second_home, home)
    assert suffix and len(suffix) == 8
    calls = (tmp_path / "calls.log").read_text()

    if os_name == "Darwin":
        agents = home / "Library" / "LaunchAgents"
        first_plist = plistlib.loads((agents / f"{PLIST_LABEL}.plist").read_bytes())
        second_plist = plistlib.loads((agents / f"{PLIST_LABEL}.{suffix}.plist").read_bytes())
        assert first_plist["EnvironmentVariables"]["DIVAN_HOME"] == str(home / ".divan")
        assert "DIVAN_PORT" not in first_plist["EnvironmentVariables"]
        assert second_plist["Label"] == f"{PLIST_LABEL}.{suffix}"
        assert second_plist["EnvironmentVariables"]["DIVAN_HOME"] == str(second_home)
        assert second_plist["EnvironmentVariables"]["DIVAN_PORT"] == "8791"
        # Installing the second home never boots out the primary label after the first install.
        bootouts = [ln for ln in calls.splitlines() if "launchctl bootout" in ln]
        assert bootouts == [
            f"launchctl bootout gui/501/{PLIST_LABEL}",
            f"launchctl bootout gui/501/{PLIST_LABEL}.{suffix}",
        ]
        # Uninstalling the second home leaves the primary plist untouched.
        removed_calls: list[list[str]] = []
        removed = _uninstall_launchd(home, "501", "ada", lambda cmd, **kw: removed_calls.append(cmd),
                                     config_dir=second_home)
        assert removed == [f"{PLIST_LABEL}.{suffix}"]
        assert (agents / f"{PLIST_LABEL}.plist").exists()
    else:
        units = home / ".config" / "systemd" / "user"
        first_unit = (units / "divan.service").read_text()
        second_unit = (units / f"divan-{suffix}.service").read_text()
        assert f"Environment=DIVAN_HOME={home / '.divan'}" in first_unit
        assert "DIVAN_PORT" not in first_unit
        assert f"Environment=DIVAN_HOME={second_home}" in second_unit
        assert "Environment=DIVAN_PORT=8791" in second_unit


def test_install_ps1_variables_and_supervisor_guards():
    src = (DAEMON_DIR / "install.ps1").read_text(encoding="utf-8")

    # Separate the embedded start.ps1 template from the outer installer script.
    m = re.search(r'\$launcherBody\s*=\s*@"([\s\S]*?)"@', src)
    assert m, "install.ps1 must define $launcherBody as a here-string"
    launcher = m.group(1).replace("`$", "$").replace("``", "`")
    outer = src[:m.start()] + '$launcherBody = ""' + src[m.end():]

    # 1. PowerShell variables are case-insensitive: the variable holding Get-Command python
    #    must never be overwritten by a string path before `.Source -m venv` runs.
    sys_var = None
    kinds: dict[str, str] = {}
    for line in outer.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        for assign in re.finditer(r"\$([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^\r\n;]+)", stripped):
            var_key = assign.group(1).casefold()
            rhs = assign.group(2).strip()
            if "Get-Command " in rhs:
                if "Get-Command python" in rhs:
                    sys_var = var_key
                kinds[var_key] = "command"
            elif rhs.startswith("Join-Path"):
                kinds[var_key] = "path_string"
        for dot_src in re.finditer(r"\$([A-Za-z_][A-Za-z0-9_]*)\.Source\b", stripped):
            var_key = dot_src.group(1).casefold()
            assert kinds.get(var_key) == "command", (
                f"${dot_src.group(1)}.Source called when variable holds {kinds.get(var_key)!r}: {stripped}"
            )
    assert sys_var is not None

    # 2. Both system Python and an existing .venv Python are checked for >= 3.11.
    assert outer.count("sys.version_info >= (3, 11)") >= 2
    assert "Remove-Item -Recurse -Force $Venv" in outer

    # 3. Non-default DIVAN_HOME derives its own scheduled-task / Run-key name and passes DIVAN_PORT.
    assert 'if ($Suffix) { "divan-$Suffix" } else { "divan" }' in outer
    assert "$env:DIVAN_PORT" in src

    # 4. Outer installer turns off its tailscale serve probe immediately; supervisor enables
    #    tailscale serve only after verifying listener ownership and turns it off in `finally`.
    probe_idx = outer.index('serve --bg --tcp $Port')
    off_idx = outer.index('serve "--tcp=$Port" off', probe_idx)
    assert off_idx > probe_idx

    # Supervisor uses cmdlets only (no [Type]::Method calls) for ConstrainedLanguage mode.
    assert not re.search(r"\[[A-Za-z0-9_.]+\]::[A-Za-z0-9_]+", launcher)
    assert "Get-NetTCPConnection" in launcher
    assert "GetOwner" in launcher
    assert "Healthy $proc.Id" in launcher
    assert "WarnLog" in launcher
    assert re.search(r"finally\s*\{\s*Stop-Serve\s*\}", launcher)

    if shutil.which("pwsh"):
        chk = subprocess.run(
            ["pwsh", "-NoProfile", "-Command",
             f"$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile('{DAEMON_DIR / 'install.ps1'}', [ref]$null, [ref]$e); if ($e) {{ Write-Error ($e | Out-String); exit 1 }}"],
            capture_output=True, text=True,
        )
        assert chk.returncode == 0, chk.stderr
