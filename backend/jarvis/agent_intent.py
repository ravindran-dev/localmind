"""Recognize requests the task agent should act on. Kept free of runtime imports."""

import re

_LEAD = r"^\s*(?:(?:hey|ok|bro|jarvis|please|can you|could you|would you|just)[,\s]+)*"
_NOUNS = (r"files?|folders?|director(?:y|ies)|documents?|pdfs?|images?|photos?|pictures?|screenshots?|videos?|"
          r"music|songs?|zips?|archives?|notes?|downloads|desktop|resume")
_ACTIONS = (
    re.compile(_LEAD + r"(?:open|launch|switch to|go to workspace|focus(?: on)?)\s+(?!source\b|question)(?:\S+\s*){1,8}$", re.I),
    re.compile(_LEAD + r"(?:close|move|bring|put)\s+.{0,60}\b(?:window|workspace)\b", re.I),
    re.compile(_LEAD + rf"(?:find|locate|look for|organi[sz]e|sort|tidy(?: up)?|clean up|move|rename|copy|trash|delete)\s+"
                       rf".{{0,80}}(?:\b(?:{_NOUNS})\b|~/|\*\.\w)", re.I),
    re.compile(_LEAD + r"(?:make|create|add)\s+(?:me\s+)?(?:an?\s+|the\s+)?(?:new\s+)?(?:text\s+)?(?:file|folder|directory|note)\b", re.I),
)
_CODE = re.compile(r"\b(?:repo(?:sitory)?|codebase|function|class|bug|algorithm|script|lines? of code)\b|```", re.I)


def wants_agent(prompt: str) -> bool:
    text = prompt.strip()
    # "How do I move a file?" is a question; the lead-in words never match it.
    return len(text) <= 400 and not _CODE.search(text) and any(pattern.search(text) for pattern in _ACTIONS)
