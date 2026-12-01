"""Optional, local text capture for screenshots."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path


def asks_for_text_explanation(question: str) -> bool:
    return bool(
        re.search(r"\b(?:explain|describe|read|summarize|transcribe|content|table|text)\b", question, re.I)
        and not re.search(r"\b(?:color|colour|layout|alignment|spacing|position|visual style|design)\b", question, re.I)
    )


def read_screenshot_text(image: bytes) -> str | None:
    """Return a line-preserving transcription when OCR finds readable text."""
    executable = shutil.which("tesseract")
    if not executable:
        return None
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    bundled_data = data_home / "localmind" / "tessdata"
    argv = [executable, "stdin", "stdout", "--psm", "6",
            "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=0"]
    if not os.environ.get("TESSDATA_PREFIX") and (bundled_data / "eng.traineddata").is_file():
        argv.extend(["--tessdata-dir", str(bundled_data)])
    try:
        result = subprocess.run(
            argv, input=image, capture_output=True, check=False, timeout=6,
            env={**os.environ, "OMP_THREAD_LIMIT": "2"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None

    lines: dict[tuple[str, ...], list[str]] = {}
    previous_right = 0
    previous_line: tuple[str, ...] = ()
    confidence = []
    for row in result.stdout.decode(errors="replace").splitlines():
        fields = row.split("\t", 11)
        if len(fields) != 12 or fields[0] != "5" or not fields[-1].strip():
            continue
        line = tuple(fields[1:5])
        try:
            left, width, height = (int(fields[index]) for index in (6, 8, 9))
            confidence.append(float(fields[10]))
        except ValueError:
            return None
        words = lines.setdefault(line, [])
        if line == previous_line and left - previous_right >= max(24, height * 2):
            words.append("|")
        words.append(fields[11])
        previous_line, previous_right = line, left + width
    if len(confidence) < 15 or len(lines) < 3 or sum(confidence) / len(confidence) < 80:
        return None
    return "\n".join(" ".join(words) for words in lines.values())[:4800]
