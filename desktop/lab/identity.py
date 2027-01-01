import os, hashlib
from pathlib import Path


def manifest(paths):
    """Return the immutable file metadata used to pin a data run.

    The old fingerprint only used the last three path components. Two data
    roots with the same layout could therefore collide, and a replacement
    file could be mistaken for the original when its metadata was copied.
    Keeping the canonical path and complete nanosecond timestamp makes the
    run manifest self-describing while retaining the cheap preflight check.
    """
    rows = []
    for raw in sorted({os.fspath(p) for p in paths}):
        path = Path(raw).resolve(strict=True)
        st = path.stat()
        rows.append(
            {
                "path": path.as_posix(),
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
                "inode": getattr(st, "st_ino", 0),
            }
        )
    return rows


def version(paths):
    h = hashlib.sha256()
    for row in manifest(paths):
        h.update(repr(tuple(row.values())).encode())
    return h.hexdigest()
