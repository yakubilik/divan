#!/usr/bin/env python3
"""Verify the panel inside the exact wheel uploaded by release, without installing it."""
from __future__ import annotations

import argparse
import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths: set[str] = set()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key not in ("src", "href") or not value:
                continue
            url = urlsplit(value)
            if not url.scheme and not url.netloc and url.path:
                self.paths.add(unquote(url.path).removeprefix("/").removeprefix("./"))


def check_wheel(wheel: Path, panel: Path) -> int:
    with ZipFile(wheel) as archive:
        prefix = "divan/webui/"
        names = set(archive.namelist())

        def read(name):
            member = prefix + name
            if member not in names or not archive.getinfo(member).file_size:
                raise ValueError(f"missing or empty panel file: {name}")
            return archive.read(member)

        if prefix + "dev-host.json" in names:
            raise ValueError("dev-host.json shipped in the wheel")
        index = read("index.html").decode("utf-8")
        stamp = json.loads(read("build.json"))
        if not isinstance(stamp, dict) or not stamp.get("sha") or not stamp.get("built_at"):
            raise ValueError("build.json must identify the build commit and time")
        assets = Assets()
        assets.feed(index)
        if not any(path.endswith(".js") for path in assets.paths):
            raise ValueError("index.html has no built JavaScript entrypoint")
        for name in sorted(assets.paths):
            read(name)

        # Includes lazy chunks, fonts and office-steps.js which index.html does
        # not name. Compare bytes so a stale panel cannot pass a presence check.
        expected = [p for p in panel.rglob("*") if p.is_file()]
        if not expected:
            raise ValueError(f"no built panel to compare: {panel}")
        for file in expected:
            name = file.relative_to(panel).as_posix()
            if read(name) != file.read_bytes():
                raise ValueError(f"wheel differs from the built panel: {name}")
        return len(expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheels", nargs="+", type=Path)
    parser.add_argument("--panel", type=Path,
                        default=Path(__file__).resolve().parents[1] / "daemon/divan/webui")
    args = parser.parse_args()
    for wheel in args.wheels:
        count = check_wheel(wheel, args.panel)
        print(f"ok: {wheel.name}: {count} panel files match, entrypoint assets present")


if __name__ == "__main__":
    main()
