"""Replacing a JSON file that another process may be reading: the spend
ledger, and on the live server the daily book."""

import json
import os
import tempfile
from pathlib import Path


def write_json(path: Path, value: dict, indent: int | None = None) -> None:
    """Written beside `path` and renamed over it, so that a crash or a full
    disk leaves the old file whole rather than half of the new one.

    A .part whose rename fails is left where it is. When an SMB server refuses
    a rename over a file with EACCES or EEXIST, as it may for a target that is
    busy, Linux's SMB client deletes the target and tries once more (the
    kernel's cifs_rename2), so if that try fails too, the .part is the only
    copy left. That is read from the client's source; nobody has seen it
    happen on the share.
    """
    target = path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, part = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".part", dir=target.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as sink:
            sink.write(json.dumps(value, indent=indent) + "\n")
    except BaseException:
        Path(part).unlink(missing_ok=True)
        raise
    os.replace(part, target)
