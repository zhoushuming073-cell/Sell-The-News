import os, hashlib
from pathlib import Path


def version(paths):
    h = hashlib.sha256()
    for p in sorted(paths):
        st = os.stat(p)
        h.update(
            str((Path(p).parts[-3:], st.st_size, st.st_mtime_ns, st.st_ino)).encode()
        )
    return h.hexdigest()
