from __future__ import annotations

from collections.abc import Sequence

from .paths import CONTEXT_WINDOW_TOKENS, RESPONSE_RESERVE_TOKENS
from .text import excerpt

Message = dict[str, str]

CHARS_PER_TOKEN = 4
_PER_MESSAGE_OVERHEAD_TOKENS = 4
_MIN_MESSAGE_CAP_TOKENS = 512


def _message_tokens(message: Message) -> int:
    return len(message["content"]) // CHARS_PER_TOKEN + _PER_MESSAGE_OVERHEAD_TOKENS


def budget_messages(
    leading: Sequence[Message],
    history: Sequence[Message],
    trailing: Sequence[Message] = (),
    *,
    context_window_tokens: int = CONTEXT_WINDOW_TOKENS,
    response_reserve_tokens: int = RESPONSE_RESERVE_TOKENS,
) -> list[Message]:
    budget = max(0, context_window_tokens - response_reserve_tokens)
    message_cap_chars = max(budget // 4, _MIN_MESSAGE_CAP_TOKENS) * CHARS_PER_TOKEN

    def clamp(message: Message) -> Message:
        return {**message, "content": excerpt(message["content"], message_cap_chars)}

    kept_leading = [clamp(message) for message in leading]
    kept_trailing = [clamp(message) for message in trailing]
    used = sum(_message_tokens(message) for message in (*kept_leading, *kept_trailing))

    selected: list[Message] = []
    for message in reversed(history):
        candidate = clamp(message)
        cost = _message_tokens(candidate)
        if used + cost > budget:
            break
        selected.append(candidate)
        used += cost
    selected.reverse()

    return [*kept_leading, *selected, *kept_trailing]
