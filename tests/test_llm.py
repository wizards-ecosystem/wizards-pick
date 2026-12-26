from __future__ import annotations

import http.client
import io
import json
import urllib.error
from email.message import Message

import pytest

from wizards_pick import llm
from wizards_pick.llm import (
    SYSTEM_PROMPT,
    LLMClient,
    build_messages,
    extract_command_proposal,
    extract_findings,
    extract_json_payloads,
    scope_context,
)
from wizards_pick.models import Scope
from wizards_pick.paths import RESPONSE_RESERVE_TOKENS


class _FakeResponse:
    def __init__(self, lines: list[bytes]):
        self._lines = lines

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def __iter__(self):
        return iter(self._lines)


class _FakeOpener:
    def __init__(self, response=None, error: Exception | None = None):
        self.response = response
        self.error = error
        self.request = None
        self.timeout = None

    def open(self, request, timeout=None):
        self.request = request
        self.timeout = timeout
        if self.error:
            raise self.error
        return self.response


class _CutBody(io.BytesIO):
    def read(self, *args: object) -> bytes:
        raise http.client.IncompleteRead(b"")


def test_extract_json_payloads_from_fence_and_bare_and_dedup():
    text = (
        'prose\n```json\n{"type":"command_proposal","commands":["id"]}\n```\n'
        'and inline {"type":"finding","title":"X"} plus dup '
        '{"type":"command_proposal","commands":["id"]}'
    )
    payloads = extract_json_payloads(text)
    types = sorted(p.get("type") for p in payloads)
    assert types == ["command_proposal", "finding"]  # duplicate collapsed


def test_extract_json_payloads_ignores_non_objects():
    assert extract_json_payloads("no json here, just [1,2,3] and 42") == []


def test_extract_command_proposal_prefers_json_block():
    text = (
        '```json\n{"type":"command_proposal","phase":"Scanning",'
        '"commands":["nmap -sV 10.0.0.5"],"risk_level":"low"}\n```'
    )
    proposal = extract_command_proposal(text)
    assert proposal is not None
    assert proposal.phase == "Scanning"
    assert proposal.commands == ["nmap -sV 10.0.0.5"]


def test_extract_command_proposal_accepts_string_command_field():
    proposal = extract_command_proposal('{"type":"command_proposal","command":"whoami"}')
    assert proposal is not None
    assert proposal.commands == ["whoami"]


def test_extract_command_proposal_falls_back_to_shell_fence():
    text = "Let's map the host.\n```bash\n# enumerate\nnmap -sV \\\n  -p- 10.0.0.5\n```\n"
    proposal = extract_command_proposal(text)
    assert proposal is not None
    assert proposal.commands == ["nmap -sV -p- 10.0.0.5"]


def test_fenced_fallback_skips_prose_lines():
    text = (
        "```sh\n"
        "This is a full sentence describing the plan in detail.\n"
        "gobuster dir -u http://10.0.0.5 -w list.txt\n"
        "```"
    )
    proposal = extract_command_proposal(text)
    assert proposal is not None
    assert proposal.commands == ["gobuster dir -u http://10.0.0.5 -w list.txt"]


def test_fenced_fallback_reads_markdown_headings_for_metadata():
    text = "# Phase: Recon\n```bash\nwhoami\n```"
    proposal = extract_command_proposal(text)
    assert proposal is not None
    assert proposal.phase == "Recon"


@pytest.mark.parametrize(
    "block",
    [
        '{"type":"command_proposal","commands":[{"run":"nmap x"}]}',
        '{"type":"command_proposal","commands":["id"',
    ],
)
def test_rejected_json_proposal_does_not_fall_back_to_quoted_output(block):
    text = f"```json\n{block}\n```\nSeen earlier:\n```\n22/tcp open ssh\n```"
    assert extract_command_proposal(text) is None


def test_unattended_proposals_ignore_quoted_output():
    quoted = "```\n22/tcp open ssh\n```"
    assert extract_command_proposal(quoted) is not None
    for text in (
        quoted,
        "```console\n$ id\nuid=0(root)\n```",
        '```text title=body\n{"type":"command_proposal","commands":["id"]}\n```',
    ):
        assert extract_command_proposal(text, unattended=True) is None
    shell = extract_command_proposal("```bash title=next\nid\n```", unattended=True)
    assert shell is not None and shell.commands == ["id"]


def test_fence_with_info_string_does_not_expose_following_prose():
    text = "```text title=scan\n22/tcp open\n```\nrun this next\n```text\nx\n```"
    assert extract_command_proposal(text) is None


def test_extract_command_proposal_returns_none_without_commands():
    assert extract_command_proposal("Just some analysis, no commands or fences.") is None


def test_non_shell_fence_is_not_a_command():
    assert extract_command_proposal("```python\nprint('hi')\n```") is None


def test_extract_findings():
    text = (
        '```json\n{"type":"finding","title":"SQL Injection","severity":"high",'
        '"evidence":"UNION works"}\n```'
    )
    findings = extract_findings(text)
    assert len(findings) == 1
    assert findings[0].title == "SQL Injection"
    assert findings[0].severity.value == "high"


def test_scope_context_lists_scope_fields(scope: Scope):
    context = scope_context(scope)
    assert "10.0.0.5" in context
    assert "SOW-2026-014" in context
    assert "recon" in context


def test_build_messages_structure_and_current_turn(scope: Scope):
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    messages = build_messages(scope, history, user_text="next?")
    assert messages[0]["role"] == "system"
    assert messages[0]["content"] == SYSTEM_PROMPT
    assert messages[1]["content"] == scope_context(scope)
    assert messages[-1] == {"role": "user", "content": "next?"}


def test_build_messages_with_budget_trims_oversized_history(scope: Scope):
    history = [{"role": "user", "content": "x" * 5_000_000}]
    messages = build_messages(scope, history)
    assert len(messages[-1]["content"]) < 5_000_000


def test_build_messages_skips_unknown_roles(scope: Scope):
    history = [{"role": "tool", "content": "ignored"}, {"role": "user", "content": "kept"}]
    messages = build_messages(scope, history)
    contents = [m["content"] for m in messages]
    assert "ignored" not in contents
    assert "kept" in contents


def test_llmclient_default_max_tokens_tracks_reserve():
    assert LLMClient().max_tokens == RESPONSE_RESERVE_TOKENS


def test_llmclient_streams_content_and_sends_configured_max_tokens():
    opener = _FakeOpener(
        response=_FakeResponse(
            [
                b'data: {"choices":[{"delta":{"content":"nmap "}}]}\n',
                b'data: {"choices":[{"delta":{"content":"-sV"}}]}\n',
                b"data: [DONE]\n",
            ]
        )
    )
    client = LLMClient(timeout=7, max_tokens=321, opener=opener)
    out = "".join(client.chat([{"role": "user", "content": "hi"}]))

    assert out == "nmap -sV"
    assert opener.timeout == 7
    body = json.loads(opener.request.data.decode("utf-8"))
    assert body["max_tokens"] == 321
    assert body["stream"] is True
    assert body["messages"] == [{"role": "user", "content": "hi"}]


def test_llmclient_raises_llmerror_on_connection_failure():
    opener = _FakeOpener(error=urllib.error.URLError("connection refused"))
    try:
        list(LLMClient(opener=opener).chat([{"role": "user", "content": "hi"}]))
    except llm.LLMError as exc:
        assert "Could not reach model server" in str(exc)
    else:  # pragma: no cover - the call above must raise
        raise AssertionError("expected LLMError")


@pytest.mark.parametrize(
    "opener",
    [
        _FakeOpener(error=http.client.RemoteDisconnected("closed")),
        _FakeOpener(_FakeResponse([b'data: {"error":{"message":"out of memory"}}\n'])),
        _FakeOpener(_FakeResponse([b"data: [1,2]\n"])),
        _FakeOpener(_FakeResponse([b'data: {"choices":[{"delta":{"content":"cut"}}]}\n'])),
        _FakeOpener(_FakeResponse([b'data: {"choices":[{"del\n', b"data: [DONE]\n"])),
        _FakeOpener(_FakeResponse([b"data: " + b'{"a":' * 200_000 + b"\n"])),
        _FakeOpener(error=urllib.error.HTTPError("http://x", 500, "", Message(), _CutBody())),
    ],
    ids=[
        "disconnected",
        "error event",
        "malformed event",
        "truncated",
        "corrupt event",
        "nested event",
        "unreadable HTTP error",
    ],
)
def test_llmclient_reports_broken_replies(opener):
    with pytest.raises(llm.LLMError):
        list(LLMClient(opener=opener).chat([{"role": "user", "content": "hi"}]))


@pytest.mark.parametrize("url", ["nonsense", "http://[::1"])
def test_llmclient_reports_unusable_url(url):
    with pytest.raises(llm.LLMError):
        list(LLMClient(url=url).chat([]))


def test_loopback_url_detection():
    assert llm._is_loopback_url("http://127.0.0.1:11435/v1/chat/completions")
    assert llm._is_loopback_url("http://[::1]:11435/v1/chat/completions")
    assert llm._is_loopback_url("http://localhost:11435/v1/chat/completions")
    assert not llm._is_loopback_url("https://example.com/v1/chat/completions")
