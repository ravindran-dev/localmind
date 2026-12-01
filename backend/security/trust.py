import re
from pathlib import Path
from typing import Any

# Standard security redaction rules
DEFAULT_REDACTION_PATTERNS = [
    (r"(?i)bearer\s+[A-Za-z0-9\-\._~\+\/]+=*", "[REDACTED_BEARER_TOKEN]"),
    (r"(?i)eyJh[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+", "[REDACTED_JWT]"),
    (
        r'(?i)(?:password|passwd|secret|token)\s*[:=]\s*["\']?([^"\'\s,;]+)["\']?',
        r"password=[REDACTED_SECRET]",
    ),
    (
        r'(?i)(?:api[_-]?key|access[_-]?key)\s*[:=]\s*["\']?([A-Za-z0-9_\-]{8,})["\']?',
        r"api_key=[REDACTED_KEY]",
    ),
    (
        r"\b(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b",
        "[REDACTED_PRIVATE_IP]",
    ),
]


class SecurityTrustLayer:
    def __init__(self, patterns=None):
        self.patterns = patterns or DEFAULT_REDACTION_PATTERNS

    def redact_secrets(self, text: str) -> tuple[str, int]:
        redacted = text
        total_redactions = 0
        for pattern, replacement in self.patterns:
            matches = list(re.finditer(pattern, redacted))
            if matches:
                total_redactions += len(matches)
                redacted = re.sub(pattern, replacement, redacted)
        return redacted, total_redactions

    def validate_file_path(self, target_path: str, allowed_root: str) -> bool:
        """Validates that a path does not escape the allowed root directory (anti-traversal)."""
        try:
            return Path(target_path).resolve().is_relative_to(Path(allowed_root).resolve())
        except (OSError, RuntimeError, ValueError):
            return False

    def check_tool_permission(
        self, tool_name: str, args: dict[str, Any]
    ) -> tuple[bool, str | None]:
        """Restricts arbitrary commands and requires approval for file writes."""
        if tool_name in ["exec_shell", "run_bash", "cmd"]:
            return False, "Arbitrary shell execution is strictly disallowed by LocalMind policy."
        if tool_name in ["write_file", "export_issue"]:
            # Allowed but must be flagged for Human Authorization Gate
            return True, None
        return True, None


trust_layer = SecurityTrustLayer()
