"""Fixed, narrow filesystem operations launched by pkexec after OS auth."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("Expected operation and path")
    operation, raw_path = sys.argv[1:]
    path = Path(raw_path)
    payload = json.load(sys.stdin)
    if operation == "list":
        result = {"entries": sorted(item.name + ("/" if item.is_dir() else "")
                                    for item in path.iterdir())[:1000]}
    elif operation == "read":
        offset = max(0, int(payload.get("offset", 0)))
        limit = min(64_000, max(1, int(payload.get("limit", 48_000))))
        with path.open("rb") as stream:
            stream.seek(offset)
            data = stream.read(limit + 1)
        result = {"data": data[:limit].decode("utf-8", errors="replace"),
                  "byte_count": len(data[:limit]), "truncated": len(data) > limit}
    elif operation == "write":
        if payload.get("create_parents", True):
            path.parent.mkdir(parents=True, exist_ok=True)
        elif not path.parent.is_dir():
            raise FileNotFoundError(f"Parent directory does not exist: {path.parent}")
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
        fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".localmind-tmp",
                                    dir=path.parent)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload["content"])
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, mode)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        result = {"written": True}
    else:
        raise SystemExit("Unsupported filesystem operation")
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
