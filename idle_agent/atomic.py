"""Writing a file so that a reader never sees half of it: a temp file in the same folder, then a
rename. The one place that does it, for the status file, the configuration, the Notion token and the
agent's own records."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def write(path: Path, content: str | bytes, mode: int = 0o600, sync: bool = False) -> None:
    """Replace `path` with `content` (text is written as UTF-8). The folder is created when missing.
    `mode` is the file's permission bits; `sync` forces the bytes to disk before the rename, for
    what must survive a crash. Nothing is left behind when the write fails."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            if sync:
                out.flush()
                os.fsync(out.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
