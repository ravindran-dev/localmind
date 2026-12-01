"""Resolve privileged helpers from administrator-controlled paths."""

import os
import stat
from pathlib import Path


def trusted_system_executable(name: str) -> str:
    for directory in ("/usr/bin", "/usr/local/bin", "/bin"):
        candidate = Path(directory) / name
        try:
            resolved = candidate.resolve(strict=True)
            attributes = resolved.stat()
            if not stat.S_ISREG(attributes.st_mode) or not os.access(resolved, os.X_OK):
                continue
            parents = set(candidate.parents) | set(resolved.parents)
            chain = (attributes, *(parent.stat() for parent in parents))
            if candidate.lstat().st_uid == 0 and all(
                entry.st_uid == 0 and not entry.st_mode & 0o022 for entry in chain
            ):
                return str(resolved)
        except (OSError, RuntimeError):
            continue
    raise RuntimeError(f"{name} must be installed in an administrator-controlled system bin directory.")
