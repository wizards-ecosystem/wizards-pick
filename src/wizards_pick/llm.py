from __future__ import annotations

import http.client
import ipaddress
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable

from .context import budget_messages
from .models import CommandProposal, Finding, Scope
from .paths import MODEL, MODEL_URL, RESPONSE_RESERVE_TOKENS

SYSTEM_PROMPT = """Local terminal pentest copilot for authorized assessments. Be direct and \
technical. Give ONE strong next command using real, standard Kali tools; never invent tools and \
never pipe a remote script into a shell. Prefer fingerprint -> enumerate -> verify. Stay within the \
recorded targets, exclusions and testing window. Keep prose to one or two lines.

Always return the command inside ONE fenced ```json block (nothing else inside the fence), e.g.:
```json
{"type":"command_proposal","phase":"Recon","technique":"service scan","category":"recon","commands":["nmap -sV -p- 10.0.0.5"],"risk_level":"low","expected_outcome":"open ports and versions","next_steps":"enumerate the interesting services"}
```
phase: Recon|Scanning|Exploitation|Post-Exploitation. category: recon|scanning|exploitation|post_exploitation|credential_testing|lateral_movement. risk_level: low|medium|high|critical.

For a validated vulnerability add one ```json block:
{"type":"finding","title":"...","severity":"low|medium|high|critical","evidence":"...","business_impact":"...","reproduction_steps":"...","remediation":"...","verification":"..."}"""


REPORTER_PROMPT = """Reporting role. Write 2-4 plain sentences on the overall risk posture based \
ONLY on the findings listed below, using their titles, severities, and stated impact. Do not \
invent vulnerabilities, CVEs, attack paths, commands, costs, or percentages. No lists, no \
headings, no code blocks."""


def scope_context(scope: Scope) -> str:
    return (
        "Assessment context:\n"
        f"- Target type: {scope.target_type}\n"
        f"- Targets/context: {', '.join(scope.authorized_targets) or 'not specified'}\n"
        f"- Excluded targets: {', '.join(scope.excluded_targets) or 'not specified'}\n"
        f"- Testing window: {scope.testing_window or 'not specified'}\n"
        f"- Intensity: {scope.intensity}\n"
        f"- Focus areas: {', '.join(scope.allowed_categories) or 'not specified'}\n"
        f"- Authorization: {scope.authorization_label or 'operator managed'}\n"
        f"- Notes: {scope.notes or 'none'}"
    )


class LLMError(RuntimeError):
    pass


class LLMClient:
    def __init__(
        self,
        timeout: int = 120,
        max_tokens: int = RESPONSE_RESERVE_TOKENS,
        url: str = MODEL_URL,
        model: str = MODEL,
        opener: urllib.request.OpenerDirector | None = None,
    ):
        self._finish_reason: str | None = None
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.url = url
        self.model = model
        self._opener = opener or (
            _local_opener() if _is_loopback_url(url) else urllib.request.build_opener()
        )

    def chat(self, messages: list[dict[str, str]]) -> Iterable[str]:
        combined = ""
        current = messages
        for attempt in range(3):
            self._finish_reason = None
            for chunk in self._chat_once(current):
                combined += chunk
                yield chunk
            if self._finish_reason not in {"length", "max_tokens"}:
                if attempt > 0 and _ends_with_broken_json(combined):
                    raise LLMError(
                        "Model returned incomplete structured output; no proposal accepted"
                    )
                return
            current = budget_messages(
                messages[:2],
                messages[2:],
                [
                    {"role": "assistant", "content": combined},
                    {
                        "role": "user",
                        "content": "Continue exactly where you stopped. Output only the continuation, without repetition.",
                    },
                ],
            )
        raise LLMError("Model reply still truncated after three requests; no proposal accepted")

    def _chat_once(self, messages: list[dict[str, str]]) -> Iterable[str]:
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "stream": True,
        }
        try:
            request = urllib.request.Request(
                self.url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self._opener.open(request, timeout=self.timeout) as response:
                yield from self._stream_response(response)
        except urllib.error.HTTPError as exc:
            raise LLMError(f"Model server returned HTTP {exc.code}: {_error_body(exc)}") from exc
        except urllib.error.URLError as exc:
            raise LLMError(f"Could not reach model server {self.url}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise LLMError(f"Model server timed out after {self.timeout} seconds") from exc
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise LLMError(f"Model request to {self.url} failed: {exc}") from exc

    def _stream_response(self, response) -> Iterable[str]:
        for raw_line in response:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            line = line[5:].strip()
            if line == "[DONE]":
                return
            try:
                data = json.loads(line)
                if data.get("error"):
                    raise LLMError(f"Model server reported an error: {data['error']}")
                choice = (data.get("choices") or [{}])[0]
                content = (choice.get("delta") or {}).get("content")
                self._finish_reason = choice.get("finish_reason") or self._finish_reason
            except (AttributeError, LookupError, TypeError, ValueError, RecursionError) as exc:
                raise LLMError("Model server sent a malformed stream event") from exc
            if content:
                yield str(content).encode("utf-8", errors="replace").decode("utf-8")
        if not self._finish_reason:
            raise LLMError("Model reply ended before it was complete; no proposal accepted")


def _error_body(error: urllib.error.HTTPError) -> str:
    try:
        return error.read(4000).decode("utf-8", errors="replace")
    except (OSError, http.client.HTTPException):
        return "the error body could not be read"


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _local_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectRedirects())


def _is_loopback_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.hostname.lower() == "localhost":
            return True
        return ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        return False


def build_messages(
    scope: Scope,
    history: list[dict[str, str]],
    user_text: str | None = None,
    system_prompt: str = SYSTEM_PROMPT,
) -> list[dict[str, str]]:
    leading = [
        {"role": "system", "content": system_prompt},
        {"role": "system", "content": scope_context(scope)},
    ]
    recent = [
        {"role": item["role"], "content": item["content"]}
        for item in history
        if item["role"] in {"user", "assistant", "system"}
    ]
    trailing = [{"role": "user", "content": user_text}] if user_text else []
    return budget_messages(leading, recent, trailing)


def extract_json_payloads(text: str) -> list[dict]:
    payloads: list[dict] = []
    seen: set[str] = set()
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            candidate, _ = decoder.raw_decode(text, match.start())
        except (ValueError, RecursionError):
            continue
        if candidate.get("type") not in ("command_proposal", "finding"):
            continue
        key = json.dumps(candidate, sort_keys=True)
        if key not in seen:
            seen.add(key)
            payloads.append(candidate)
    return payloads


# Small models often drop the requested JSON and put the command in a shell fence.
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$")
_CODE_FENCE_RE = re.compile(
    r"^[ \t]*(?P<ticks>`{3,})(?P<info>[^`\n]*)\n(?P<body>.*?)"
    r"(?:^[ \t]*(?P<close>(?P=ticks)`*)[ \t\r]*$|\Z)",
    re.DOTALL | re.MULTILINE,
)
_SHELL_LANGS = {"bash", "sh", "shell", "zsh"}
_REVIEWED_LANGS = {*_SHELL_LANGS, "", "console", "cmd", "powershell"}
_MD_FIELD_MAP = {
    "phase": "phase",
    "technique": "technique",
    "category": "category",
    "risk level": "risk_level",
    "risk": "risk_level",
    "expected outcome": "expected_outcome",
    "estimated time": "estimated_time",
    "impact": "impact",
    "next steps": "next_steps",
}


def _fence_language(fence: re.Match[str]) -> str:
    return (fence["info"].split() or [""])[0].lower()


def _ends_with_broken_json(text: str) -> bool:
    fences = [item for item in _CODE_FENCE_RE.finditer(text) if _fence_language(item) == "json"]
    if not fences:
        return False
    try:
        json.loads(fences[-1]["body"])
    except (ValueError, RecursionError):
        return True
    return not fences[-1]["close"]


def _looks_like_prose(line: str) -> bool:
    words = line.split()
    return len(words) >= 6 and line[:1].isupper() and line.rstrip().endswith((".", ":", "?"))


def _first_command_fence(text: str, languages: set[str]) -> list[str]:
    for fence in _CODE_FENCE_RE.finditer(text):
        if not fence["close"] or _fence_language(fence) not in languages:
            continue
        commands: list[str] = []
        pending = ""
        for line in fence["body"].splitlines():
            stripped = line.rstrip()
            content = stripped.strip()
            if not content or content.startswith("#") or _looks_like_prose(content):
                continue
            if stripped.endswith("\\"):
                pending += stripped[:-1].strip() + " "
                continue
            commands.append((pending + content).strip())
            pending = ""
        if pending.strip():
            commands.append(pending.strip())
        if commands:
            return commands
    return []


def _parse_fenced_proposal(text: str, languages: set[str]) -> dict | None:
    commands = _first_command_fence(text, languages)
    if not commands:
        return None
    payload: dict = {"type": "command_proposal", "commands": commands}
    lines = text.splitlines()
    for index, raw in enumerate(lines):
        match = _MD_HEADING_RE.match(raw)
        if not match:
            continue
        name, _, inline = match.group(1).partition(":")
        name = name.strip().lower()
        if name not in _MD_FIELD_MAP:
            continue
        value = inline.strip()
        if not value:
            buffer: list[str] = []
            for follow in lines[index + 1 :]:
                stripped = follow.strip()
                if stripped.startswith("#") or stripped.startswith("```"):
                    break
                if stripped:
                    buffer.append(stripped)
            value = " ".join(buffer)
        payload.setdefault(_MD_FIELD_MAP[name], value)
    return payload


def extract_command_proposal(text: str, *, unattended: bool = False) -> CommandProposal | None:
    json_blocks = [
        fence["body"] for fence in _CODE_FENCE_RE.finditer(text) if _fence_language(fence) == "json"
    ]
    for payload in extract_json_payloads("\n".join(json_blocks) if unattended else text):
        if payload["type"] == "command_proposal":
            proposal = CommandProposal.from_payload(payload)
            if proposal.commands:
                return proposal
    if json_blocks or '"command_proposal"' in text:
        return None
    fenced_payload = _parse_fenced_proposal(text, _SHELL_LANGS if unattended else _REVIEWED_LANGS)
    return CommandProposal.from_payload(fenced_payload) if fenced_payload else None


def extract_findings(text: str) -> list[Finding]:
    findings: list[Finding] = []
    for payload in extract_json_payloads(text):
        if payload.get("type") == "finding":
            findings.append(Finding.from_payload(payload))
    return findings
