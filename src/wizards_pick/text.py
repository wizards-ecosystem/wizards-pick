from __future__ import annotations

import re


def excerpt(text: str, budget: int) -> str:
    if len(text) <= budget:
        return text
    if budget < 80:
        raise ValueError("excerpt budget must be at least 80")
    keep = (budget - 80) // 2
    marker = f"\n[output excerpt truncated: {len(text) - keep * 2} characters omitted]\n"
    return text[:keep] + marker + text[-keep:]


# Blank or invisible characters that str.isprintable() accepts.
_HIDDEN_RE = re.compile(
    r"[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0"
    r"\U000e0100-\U000e01ef]"
)


def visible(text: str) -> str:
    return "".join(
        char
        if char in "\n\t" or (char.isprintable() and not _HIDDEN_RE.match(char))
        else char.encode("unicode_escape").decode()
        for char in text
    )
