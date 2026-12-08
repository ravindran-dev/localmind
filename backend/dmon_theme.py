"""Read Dmon's locally generated appearance, with a bundled Void palette."""

import json
import os
import re
import tomllib
from pathlib import Path

VOID_COLORS = json.loads(Path(__file__).with_name("dmon-void.json").read_text(encoding="utf-8"))["colors"]
HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def read_appearance() -> tuple[dict[str, str], bool]:
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "dmon"
    colors = dict(VOID_COLORS)
    try:
        source = json.loads((config / "theme/tokens.json").read_text(encoding="utf-8"))
        active = source["colors"]
        if all(isinstance(active.get(key), str) and HEX_COLOR.fullmatch(active[key]) for key in colors):
            colors = {key: active[key] for key in colors}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    motion = "full"
    try:
        with (config / "config.toml").open("rb") as settings:
            motion = tomllib.load(settings).get("appearance", {}).get("motion", "full")
    except (OSError, ValueError, AttributeError):
        pass
    return colors, motion in ("reduced", "off")
