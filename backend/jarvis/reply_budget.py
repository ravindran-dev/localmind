"""How many tokens a JARVIS reply may use when the caller does not say.

These are ceilings, not targets: the model stops on its own when the answer is
complete, so a higher ceiling only matters for replies that used to be cut off
mid-sentence. Hidden reasoning tokens are budgeted separately by the runtime.
"""

from __future__ import annotations

# Hard ceiling for a single reply. The runtime also caps generation at half of
# the context window, so this stays below the default 8192-token context.
MAX_REPLY_TOKENS = 4096

IMAGE_EXPLANATION_TOKENS = 768
QUICK_TOKENS = 512
QUICK_LONG_PROMPT_TOKENS = 1024
REPO_OVERVIEW_TOKENS = 1024
GENERAL_TOKENS = 1024
CODING_TOKENS = 2048

# Prompts at least this long get the larger quick budget.
QUICK_LONG_PROMPT_CHARS = 800


def default_reply_tokens(
    category: str,
    prompt: str = "",
    *,
    image_explanation: bool = False,
    repo_overview: bool = False,
) -> int:
    """Return the reply token ceiling for a request that set no max_tokens."""
    if image_explanation:
        return IMAGE_EXPLANATION_TOKENS
    if category == "quick":
        return QUICK_TOKENS if len(prompt) < QUICK_LONG_PROMPT_CHARS else QUICK_LONG_PROMPT_TOKENS
    if repo_overview:
        return REPO_OVERVIEW_TOKENS
    if category == "coding":
        return CODING_TOKENS
    return GENERAL_TOKENS
