"""Atomic whole-file writes through a private temporary sibling."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def write_atomic(path: Path, data: str | bytes, *, mode: int = 0o600,
                 dir_mode: int | None = None) -> None:
    """Write `data` to `path` whole, through a unique temporary file beside it."""
    if dir_mode is None:
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        path.parent.mkdir(mode=dir_mode, parents=True, exist_ok=True)
    fd, raw_tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    os.close(fd)
    tmp = Path(raw_tmp)
    try:
        if isinstance(data, str):
            tmp.write_text(data, encoding="utf-8", newline="")
        else:
            tmp.write_bytes(data)
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
