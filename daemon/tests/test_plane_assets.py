"""Dummy deployments, with real Compose configuration when it is available."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

OPS = Path(__file__).resolve().parents[2] / "ops" / "plane"
FAKE_TOOLS = r'''
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile

name, args = Path(sys.argv[0]).name, sys.argv[1:]
root = Path(os.environ["FIXTURE_ROOT"])
failure = os.environ.get("FAIL_PHASE")
with (root / "calls.jsonl").open("a") as f:
    f.write(json.dumps([name, args]) + "\n")
if name == "ssh":
    assert args[0] == "dummy-plane"
    sys.exit(subprocess.run(["sh", "-c", args[1]], cwd=root).returncode)
if name == "scp":
    assert args[0] == "-q" and args[-1].startswith("dummy-plane:plane/")
    target = root / args[-1].split(":", 1)[1]
    for source in args[1:-1]:
        if failure == "copy" and source.endswith(".jpg"):
            sys.exit(1)
        shutil.copy2(source, target)
    sys.exit(0)
if name == "nginx":
    print("server {\n  listen " + os.environ.get("TEST_NGINX_PORT", "3000") + ";\n}")
    sys.exit(0)
if name == "wget":
    assert args[-1] == "http://127.0.0.1:" + os.environ.get("TEST_NGINX_PORT", "3000") + "/"
    sys.exit(0)
assert name == "docker"
if args[0] == "run":
    if failure == "export":
        sys.exit(1)
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        for path in (root / "image").rglob("*"):
            if path.is_file():
                archive.add(path, arcname=str(path.relative_to(root / "image")))
    sys.exit(0)
assert args[0] == "compose"
command = next(x for x in ("config", "up", "exec") if x in args)
index = args.index(command)
assert "-f" not in args[index:], "Compose file flags must precede the command"
files = [args[i + 1] for i, a in enumerate(args) if a == "-f"]
project_dir = (Path(args[args.index("--project-directory") + 1]).resolve()
               if "--project-directory" in args else
               Path(files[0]).resolve().parent if files else Path.cwd())
model = None
if os.environ.get("REAL_COMPOSE") and command in ("config", "up"):
    # Only config is sent to the real CLI: no daemon, image, or container calls.
    result = subprocess.run([*json.loads(os.environ["REAL_COMPOSE"]), *args[1:index], "config", "--format", "json"],
                            capture_output=True, text=True)
    if result.returncode:
        sys.stderr.write(result.stderr)
        sys.exit(result.returncode)
    model = json.loads(result.stdout)
    assert model["services"]["web"]["environment"] == {"OPERATOR_SETTING": "keep"}
if command == "config" and not files:
    print(json.dumps(model or {"services": {"web": {
        "environment": {"OPERATOR_SETTING": "keep"},
        "volumes": [{"source": str(root / "plane/legacy/html"),
                     "target": "/usr/share/nginx/html", "type": "bind", "read_only": True}]
    }}}))
    sys.exit(0)
assert files[0].endswith("/base.json")
assert json.loads(Path(files[0]).read_text())["services"]["web"]["environment"] == {"OPERATOR_SETTING": "keep"}
if command == "config":
    sys.exit(1 if failure == "validation" else 0)
if command == "up":
    mount = None
    for file in ([] if model else files):
        content = Path(file).read_text()
        if content.startswith("{"):
            mount = json.loads(content)["services"]["web"]["volumes"][0]["source"]
        else:
            match = re.search(r"- \./([^:\n]+):/usr/share/nginx/html:ro", content)
            if match:
                mount = str(project_dir / match[1])
    if model:
        mount = next(v["source"] for v in model["services"]["web"]["volumes"]
                     if v["target"] == "/usr/share/nginx/html")
        with (root / "resolved-mounts.jsonl").open("a") as f:
            f.write(json.dumps(mount) + "\n")
    assert mount and (Path(mount) / "index.html").exists()
    if "releases/" in mount:
        assert (Path(mount) / "divan-logos/product.png").read_bytes() == b"dummy logo"
        assert (Path(mount) / "divan-logos/covers/product.jpg").read_bytes() == b"dummy cover"
    (root / "active").write_text(str(Path(mount).relative_to(root / "plane")))
    if failure == "up" and not (root / "failed-once").exists():
        (root / "failed-once").touch()
        sys.exit(1)
if command == "exec":
    if failure == "health":
        sys.exit(1)
    sys.exit(subprocess.run(["sh", "-s"], input=sys.stdin.read(), text=True).returncode)
'''


def fixture(tmp_path, previous=True):
    ops = tmp_path / "ops"
    ops.mkdir()
    for name in ("apply.sh", "deploy.sh", "patch_logo.py"):
        shutil.copy2(OPS / name, ops / name)
    (ops / "covers").mkdir()
    (ops / "covers/product.jpg").write_bytes(b"dummy cover")
    icons = tmp_path / ".divan/project-icons"
    icons.mkdir(parents=True)
    (icons / "product.png").write_bytes(b"dummy logo")
    plane = tmp_path / "plane"
    plane.mkdir()
    (plane / "plane.env").write_text("APP_RELEASE=dummy\n")
    (plane / "docker-compose.yml").write_text("services:\n  web:\n    image: dummy\n")
    (plane / "docker-compose.override.yml").write_text(
        "services:\n  web:\n    environment:\n      OPERATOR_SETTING: keep\n"
        "    volumes:\n      - ./legacy/html:/usr/share/nginx/html:ro\n")
    old = plane / ("previous/html" if previous else "legacy/html")
    old.mkdir(parents=True)
    (old / "index.html").write_text("previous site")
    (old / "old.js").write_text("previous asset")
    if previous:
        (plane / "docker-compose.divan.yml").write_text(
            "services:\n  web:\n    volumes:\n"
            "      - ./previous/html:/usr/share/nginx/html:ro\n")
    image = tmp_path / "image"
    (image / "assets").mkdir(parents=True)
    (image / "index.html").write_text('<script src="/assets/logo.js"></script>')
    (image / "assets/logo.js").write_text(
        'function Logo({logo:e,size:t=16}){let{in_use:a,emoji:o,icon:s}=e,c=a===`emoji`?o?.value:s?.name;'
        'if(!c)return i;if(a===`emoji`)return(0,j.jsx)(`span`,{});}')
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("ssh", "scp", "docker", "nginx", "wget"):
        path = bindir / name
        path.write_text(f"#!{sys.executable}\n" + FAKE_TOOLS)
        path.chmod(0o755)
    (bindir / "python3").symlink_to(sys.executable)
    env = {**os.environ, "HOME": str(tmp_path), "FIXTURE_ROOT": str(tmp_path),
           "PLANE_HOST": "dummy-plane", "PATH": str(bindir) + os.pathsep + os.defpath}
    env.pop("COMPOSE_FILE", None)
    return plane, old, env


def apply(tmp_path, env):
    return subprocess.run(["sh", str(tmp_path / "ops/apply.sh")], env=env,
                          capture_output=True, text=True, timeout=30)


def calls(tmp_path, command):
    return [args for name, args in map(json.loads, (tmp_path / "calls.jsonl").read_text().splitlines())
            if name == "docker" and command in args]


@pytest.mark.parametrize("previous", [False, True])
@pytest.mark.parametrize("phase", ["copy", "export", "patch", "validation", "up", "health"])
def test_failed_release_preserves_operator_files_and_previous_assets(tmp_path, previous, phase):
    plane, old, env = fixture(tmp_path, previous)
    override = (plane / "docker-compose.override.yml").read_bytes()
    divan = plane / "docker-compose.divan.yml"
    before = divan.read_bytes() if previous else None
    if phase == "patch":
        (tmp_path / "image/assets/logo.js").write_text("changed upstream component")
    result = apply(tmp_path, {**env, "FAIL_PHASE": phase})
    assert result.returncode != 0
    assert (plane / "docker-compose.override.yml").read_bytes() == override
    assert (divan.read_bytes() if divan.exists() else None) == before
    assert (old / "index.html").read_text() == "previous site"
    assert (old / "old.js").read_text() == "previous asset"
    if phase in ("up", "health"):
        assert len(calls(tmp_path, "up")) == 2
        assert (tmp_path / "active").read_text() == str(old.relative_to(plane))
    else:
        assert not calls(tmp_path, "up")


@pytest.mark.parametrize("port", ["80", "3000"])
def test_successful_releases_include_all_assets_and_keep_previous_releases(tmp_path, port):
    plane, old, env = fixture(tmp_path)
    env["TEST_NGINX_PORT"] = port
    override = (plane / "docker-compose.override.yml").read_bytes()
    first = apply(tmp_path, env)
    assert first.returncode == 0, first.stderr
    active = (tmp_path / "active").read_text()
    second = apply(tmp_path, env)
    assert second.returncode == 0, second.stderr
    assert (tmp_path / "active").read_text() != active
    assert (plane / active / "index.html").exists() and (old / "old.js").exists()
    assert (plane / "docker-compose.override.yml").read_bytes() == override
    assert len(calls(tmp_path, "exec")) == 2
    for args in calls(tmp_path, "up"):
        assert "--wait" in args and "--force-recreate" in args
    current = plane / (tmp_path / "active").read_text()
    assert current.stat().st_mode & 0o005 == 0o005
    assert (current / "index.html").stat().st_mode & 0o004
    assert "/dv-" in (current / "index.html").read_text()
    assert "o?.url" in next(current.glob("dv-*/*.js")).read_text()


@pytest.mark.parametrize("previous", [False, True])
@pytest.mark.parametrize("phase", ["up", "health"])
def test_real_compose_resolves_rollback_mounts_from_installation(tmp_path, previous, phase):
    standalone = shutil.which("docker-compose")
    docker = shutil.which("docker")
    if not standalone and not docker:
        pytest.skip("Docker Compose CLI is not installed")
    compose = [standalone] if standalone else [docker, "compose"]
    plane, old, env = fixture(tmp_path, previous)
    version = subprocess.run([*compose, "version"], env=env, capture_output=True, timeout=10)
    if version.returncode:
        pytest.skip("Docker Compose CLI is not installed")
    override = (plane / "docker-compose.override.yml").read_bytes()
    divan = plane / "docker-compose.divan.yml"
    before = divan.read_bytes() if previous else None
    result = apply(tmp_path, {**env, "REAL_COMPOSE": json.dumps(compose), "FAIL_PHASE": phase})
    assert result.returncode != 0
    assert (tmp_path / "resolved-mounts.jsonl").exists(), result.stderr
    mounts = list(map(json.loads, (tmp_path / "resolved-mounts.jsonl").read_text().splitlines()))
    assert len(mounts) == 2, result.stderr
    assert Path(mounts[0]).parent.parent == (plane / "divan-patch/releases").resolve()
    assert mounts[1] == str(old.resolve())
    assert (tmp_path / "active").read_text() == str(old.relative_to(plane))
    assert (plane / "docker-compose.override.yml").read_bytes() == override
    assert (divan.read_bytes() if divan.exists() else None) == before
    assert (old / "old.js").read_text() == "previous asset"
