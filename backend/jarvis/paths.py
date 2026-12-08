"""Recognize local project paths in prompts without loading the runtime."""

import re

PATH_PATTERN = re.compile(r"""(?<![\w:/])(?:(?P<q>[`"'])(?P<quoted>(?:~/|\./|/)[^\r\n]+?)(?P=q)|(?P<plain>(?:~/|\./|/)[^\s`"'<>|()\[\]{}]+))""")


def standalone_path(prompt: str) -> str | None:
    """Recognize a path-only message while reserving bare /names for commands."""
    match = PATH_PATTERN.fullmatch(prompt.strip())
    if not match:
        return None
    path = match["quoted"] or match["plain"]
    if match["quoted"] or path.startswith(("~/", "./")) or "/" in path.rstrip("/")[1:]:
        return path
    return None
