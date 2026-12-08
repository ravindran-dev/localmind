"""Recognize image requests without loading the image generation runtime."""

import re

_IMAGE_REQUEST = re.compile(
    r"^(?:(?:bro|please|can you|could you|would you)\s+)*"
    r"(?:generate|create|make|draw|render)\s+(?:(?:me|us)\s+)?(?:(?:an?|one|the)\s+)?"
    r"(?:(?:architecture|technical|system|detailed|simple|photorealistic)\s+){0,2}"
    r"(?:image|picture|illustration|infographic|poster|diagram)\b(?!\s*[- ](?:generation|generator|app|script|code|pipeline)\b)",
    re.I,
)


def requested_prompt(text: str) -> str | None:
    text = text.strip()
    if text.casefold().startswith("/draw "):
        return text[6:].strip() or None
    return text if _IMAGE_REQUEST.match(text) else None
