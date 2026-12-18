"""Default reply token ceilings for /api/jarvis/chat when the caller sets none."""

import pytest

from backend.jarvis import reply_budget
from backend.jarvis.reply_budget import default_reply_tokens


@pytest.mark.parametrize(("category", "prompt", "flags", "expected"), [
    ("general", "What is a kernel?", {}, 1024),
    ("coding", "Fix this function", {}, 2048),
    ("quick", "hi", {}, 512),
    ("quick", "x" * 800, {}, 1024),
    ("general", "Give me an overview", {"repo_overview": True}, 1024),
    ("coding", "Explain this screenshot", {"image_explanation": True}, 768),
])
def test_default_reply_tokens(category, prompt, flags, expected):
    assert default_reply_tokens(category, prompt, **flags) == expected


@pytest.mark.parametrize(("category", "prompt", "flags", "old"), [
    ("general", "", {}, 512),
    ("coding", "", {}, 1024),
    ("quick", "", {}, 256),
    ("quick", "x" * 800, {}, 512),
    ("general", "", {"repo_overview": True}, 512),
    ("general", "", {"image_explanation": True}, 384),
])
def test_every_default_is_larger_than_before(category, prompt, flags, old):
    assert default_reply_tokens(category, prompt, **flags) >= 2 * old


def test_image_explanation_wins_over_other_kinds():
    assert default_reply_tokens("quick", "hi", image_explanation=True, repo_overview=True) == 768


def test_defaults_stay_inside_the_reply_ceiling():
    budgets = [
        reply_budget.IMAGE_EXPLANATION_TOKENS, reply_budget.QUICK_TOKENS,
        reply_budget.QUICK_LONG_PROMPT_TOKENS, reply_budget.REPO_OVERVIEW_TOKENS,
        reply_budget.GENERAL_TOKENS, reply_budget.CODING_TOKENS,
    ]
    assert all(64 <= budget <= reply_budget.MAX_REPLY_TOKENS for budget in budgets)
