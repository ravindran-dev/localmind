"""Retrieve relevant older conversation evidence without a model call."""

from __future__ import annotations

import re
from contextlib import closing

from backend.database import get_db_connection
from backend.security.trust import trust_layer

RECENT_MESSAGES = 12
_WINDOW_STEP = 6


def recent_window(total: int) -> int:
    """How many saved messages to send, moving the start only every few turns.

    Ollama reuses its cache up to the first changed token. Dropping the oldest
    message on every turn would make it read the whole conversation again.
    """
    if total <= RECENT_MESSAGES:
        return total
    return RECENT_MESSAGES + (total - RECENT_MESSAGES) % _WINDOW_STEP


_IGNORED = frozenset(
    "about after again also and another any are around before both can continue could did does doing "
    "earlier explain find for from get give got had has have help here how into just like more only "
    "our out please project reminder remember said say should show some than that the their them "
    "then there these they thing think this those too use very want was went were what when where "
    "which who why will with would you your".split()
)
_WORD = re.compile(r"[\w]+(?:[./-][\w]+)*", re.UNICODE)


def _lookup_terms(word: str) -> set[str]:
    parts = word.split("/")
    if parts[0] == "app" and len(parts) == 4:
        return {word, parts[1]}
    return {word, parts[-1]}


def _keywords(text: str) -> set[str]:
    return {term for word in _WORD.findall(text.casefold()) for term in _lookup_terms(word)
            if len(term) >= 3 and term not in _IGNORED}


def _excerpt(text: str, terms: set[str], limit: int) -> str:
    first = next((token.start() for token in _WORD.finditer(text)
                  if terms & _lookup_terms(token[0].casefold())), 0)
    start = max(0, first - limit // 4)
    return ("…" if start else "") + text[start:start + limit] + ("…" if start + limit < len(text) else "")


def recall(session_id: str | None, prompt: str, *, ignore_tail: int = RECENT_MESSAGES) -> str:
    """Return up to two older turns from this session that share specific terms with the prompt."""
    terms = _keywords(prompt[:2000])
    if not session_id or not terms:
        return ""
    with closing(get_db_connection()) as conn:
        rows = conn.execute("""
            SELECT m.id, m.role, substr(m.content, 1, 2800) AS content,
                   substr(i.observations, 1, 1200) AS observations
            FROM jarvis_messages m LEFT JOIN jarvis_image_context i ON i.message_id = m.id
            WHERE m.session_id = ? ORDER BY m.id DESC LIMIT 160 OFFSET ?
        """, (session_id, ignore_tail)).fetchall()
    turns = []
    reply = ""
    for row in rows:
        if row["role"] == "assistant":
            reply = row["content"]
            continue
        user, image = row["content"], row["observations"] or ""
        primary = terms & _keywords(user + " " + image)
        secondary = terms & _keywords(reply)
        exact = {word for word in primary | secondary if any(ch in word for ch in "./-") or any(ch.isdigit() for ch in word)}
        if primary or exact or len(secondary) >= 2:
            score = 3 * len(primary) + len(secondary) + 4 * len(exact)
            turns.append((score, row["id"], user, reply, image))
        reply = ""
    selected = sorted(sorted(turns, reverse=True)[:2], key=lambda turn: turn[1])
    excerpts = []
    for _, _, user, reply, image in selected:
        excerpt = f"Earlier user message: {_excerpt(user, terms, 400)}"
        if image:
            excerpt += f"\nImage observations: {_excerpt(image, terms, 250)}"
        if reply:
            excerpt += f"\nEarlier reply: {_excerpt(reply, terms, 380)}"
        excerpts.append(excerpt)
    return trust_layer.redact_secrets("\n\n".join(excerpts))[0]
