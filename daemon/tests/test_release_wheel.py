"""The release gate reads archive bytes, including entrypoint and lazy assets."""
import importlib.util
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

spec = importlib.util.spec_from_file_location(
    "check_wheel", Path(__file__).resolve().parents[2] / "scripts/check-wheel.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


def test_release_panel(tmp_path):
    files = {
        "index.html": b'<script src="/assets/main.js"></script><link href="/assets/main.css">',
        "build.json": json.dumps({"sha": "a" * 40, "built_at": 1}).encode(),
        "assets/main.js": b'import("./lazy.js");',
        "assets/main.css": b"body { color: black; }",
        "assets/lazy.js": b"export default 1;",
        "office-steps.js": b"export default {};",
    }
    panel = tmp_path / "panel"
    for name, data in files.items():
        path = panel / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    wheel = tmp_path / "dummy.whl"

    def write(entries):
        with ZipFile(wheel, "w") as archive:
            for name, data in entries.items():
                archive.writestr("divan/webui/" + name, data)

    write(files)
    assert checker.check_wheel(wheel, panel) == len(files)
    for missing in files:
        write({name: data for name, data in files.items() if name != missing})
        with pytest.raises(ValueError, match="missing or empty"):
            checker.check_wheel(wheel, panel)
    write({**files, "assets/lazy.js": b"stale"})
    with pytest.raises(ValueError, match="differs"):
        checker.check_wheel(wheel, panel)
    write({**files, "dev-host.json": b"dummy fixture"})
    with pytest.raises(ValueError, match="dev-host"):
        checker.check_wheel(wheel, panel)
    write({**files, "build.json": b"{}"})
    with pytest.raises(ValueError, match="build commit"):
        checker.check_wheel(wheel, panel)
    # A dangling reference must fail even when source and archive agree.
    files["index.html"] += b'<img src="/missing.png">'
    (panel / "index.html").write_bytes(files["index.html"])
    write(files)
    with pytest.raises(ValueError, match="missing.png"):
        checker.check_wheel(wheel, panel)
