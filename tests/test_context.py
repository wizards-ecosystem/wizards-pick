from __future__ import annotations

from wizards_pick.context import budget_messages


def _msgs(prefix, n, size=100):
    return [{"role": "user", "content": f"{prefix}{i}-" + "x" * size} for i in range(n)]


def test_budget_always_keeps_leading_and_trailing():
    leading = [{"role": "system", "content": "system"}]
    trailing = [{"role": "user", "content": "current turn"}]
    out = budget_messages(
        leading,
        _msgs("h", 100),
        trailing,
        context_window_tokens=200,
        response_reserve_tokens=20,
    )
    assert out[0] == {"role": "system", "content": "system"}
    assert out[-1] == {"role": "user", "content": "current turn"}
    assert len(out) < 102


def test_budget_keeps_the_most_recent_history():
    leading = [{"role": "system", "content": "s"}]
    history = _msgs("h", 40, size=40)
    out = budget_messages(
        leading,
        history,
        context_window_tokens=300,
        response_reserve_tokens=20,
    )
    kept = [m for m in out if m["content"].startswith("h")]
    assert kept[-1] == history[-1]
    assert kept == history[len(history) - len(kept) :]


def test_budget_truncates_a_single_oversized_message():
    leading = [{"role": "system", "content": "s"}]
    huge = [{"role": "user", "content": "Z" * 100_000}]
    out = budget_messages(
        leading,
        huge,
        context_window_tokens=2000,
        response_reserve_tokens=100,
    )
    assert len(out) == 2
    assert len(out[1]["content"]) < 100_000
    assert "omitted" in out[1]["content"]


def test_budget_does_not_mutate_inputs():
    history = [{"role": "user", "content": "Q" * 50_000}]
    original = history[0]["content"]
    budget_messages([], history, context_window_tokens=500, response_reserve_tokens=50)
    assert history[0]["content"] == original
