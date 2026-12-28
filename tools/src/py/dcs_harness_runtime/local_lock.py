"""OS releases a workspace lock even after an unclean resident exit."""

import os
from .result import ErrorCode, HarnessError


def acquire(root, name):
    path = root / "runtime" / "v2" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    f = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            if not f.tell():
                f.write(b"x")
                f.flush()
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        f.close()
        raise HarnessError(
            ErrorCode.RESOURCE_BUSY,
            "Another resident owns this workspace. Check its health.",
        ) from exc
    return f
