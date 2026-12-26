from __future__ import annotations

import argparse
import io
import re
import sqlite3
import sys
from pathlib import Path

from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Confirm, Prompt

from . import __version__
from .executor import CommandExecutor, CommandStartError
from .llm import (
    REPORTER_PROMPT,
    LLMClient,
    LLMError,
    build_messages,
    extract_command_proposal,
    extract_findings,
)
from .methodology import format_methodology, tool_inventory
from .models import CommandProposal, ExecutionMode, RiskLevel, Scope, Session
from .paths import DATA_DIR, REPORTS_DIR
from .render import (
    console,
    display_proposal,
    literal,
    literal_panel,
    print_findings,
    print_sessions,
    print_status,
    print_tools,
    read_multiline,
    stream_chunk,
)
from .report import export_markdown
from .storage import Storage
from .text import excerpt

HISTORY_FETCH_LIMIT = 200
MODEL_OUTPUT_CONTEXT_CHARS = 32_000

HELP_TEXT = """Available commands:

`/help` - show this help
`/context` or `/scope` - show session context
`/sessions` - list saved sessions
`/plan [phase|all]` - show an offline assessment plan for the current scope
`/tools` - check common local pentest tool availability
`/mode manual|assisted|automated` - change execution mode
`/timeout [seconds]` - show or update local command timeout
`/paste` - paste command output until a line containing only EOF
`/exec <command>` - run a local command and store the output
`/report [path]` - export a Markdown report
`/findings` - list recorded findings
`/exit` - quit
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="wizards-pick",
        description="The Wizard's Pick: a terminal assistant for authorized security testing.",
        epilog=(
            "Sessions are stored in .wizards-pick under the current directory unless "
            "WIZARDS_PICK_DATA_DIR is set. Type /help inside a session for its commands."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--session", metavar="ID", help="resume a specific session")
    choice.add_argument("--new", action="store_true", help="create a new session")
    args = parser.parse_args(argv)

    if isinstance(sys.stdin, io.TextIOWrapper):
        sys.stdin.reconfigure(errors="replace")
    try:
        storage = Storage()
        session = select_session(storage, args.session, args.new)
        if session is None:
            print(f"No session found with id {args.session!r}", file=sys.stderr)
            return 2
        chat_loop(storage, session)
    except KeyboardInterrupt:
        console.print()
        return 130
    except EOFError:
        print("\nInput ended before a session was ready.", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as exc:
        print(f"Pick cannot continue: {exc} (session data: {DATA_DIR})", file=sys.stderr)
        return 1
    return 0


def select_session(storage: Storage, session_id: str | None, new: bool) -> Session | None:
    if session_id is not None:
        return storage.get_session(session_id)
    latest = None if new else storage.latest_session()
    if latest is not None and Confirm.ask(
        literal(f"Resume latest session '{latest.name}'?"), default=True
    ):
        return latest
    return create_session_wizard(storage)


def create_session_wizard(storage: Storage) -> Session:
    console.print(Panel.fit("The Wizard's Pick security session", border_style="#75c8ba"))
    name = Prompt.ask("Session name", default="Pentest session")
    mode = _prompt_mode(default=ExecutionMode.MANUAL)

    target_type = Prompt.ask("Target type", default="web app")
    targets = _split_csv(Prompt.ask("Targets/context", default=""))
    categories = _split_csv(Prompt.ask("Focus areas", default="recon,scanning,exploitation"))
    intensity = Prompt.ask("Intensity", default="standard")
    excluded_targets = _split_csv(Prompt.ask("Excluded targets (optional)", default=""))
    testing_window = Prompt.ask("Testing window (optional)", default="")
    authorization_label = Prompt.ask(
        "Authorization label/reference", default="provided during wizard"
    )
    emergency_contact = Prompt.ask("Emergency contact (optional)", default="")
    notes = Prompt.ask("Notes", default="")

    scope = Scope(
        target_type=target_type,
        authorized_targets=targets,
        allowed_categories=categories,
        intensity=intensity,
        excluded_targets=excluded_targets,
        testing_window=testing_window,
        authorization_label=authorization_label,
        emergency_contact=emergency_contact,
        notes=notes,
    )
    session = storage.create_session(name=name, mode=mode, scope=scope)
    storage.add_event(session.id, "session_created", {"mode": mode.value})
    console.print("[green]Session created.[/green]")
    console.print(literal_panel(scope.summary(), title="Context", border_style="green"))
    return session


def chat_loop(storage: Storage, session: Session) -> None:
    executor = CommandExecutor()
    client = LLMClient()

    console.print(
        literal_panel(
            f"{session.name}\nMode: {session.mode.value}", border_style="green", expand=False
        )
    )
    console.print(Markdown("Type `/help` for commands."))

    while True:
        try:
            text = Prompt.ask("[bold #75c8ba]you[/bold #75c8ba]").strip()
        except (KeyboardInterrupt, EOFError):
            console.print()
            return
        if not text:
            continue
        try:
            if text.startswith("/"):
                if handle_command(text, storage, session, executor, client):
                    return
            else:
                send_to_model(text, storage, session, executor, client)
        except KeyboardInterrupt:
            console.print("\n[yellow]Interrupted.[/yellow]")
        except EOFError:
            console.print()
            return


def send_to_model(
    text: str,
    storage: Storage,
    session: Session,
    executor: CommandExecutor,
    client: LLMClient,
) -> None:
    storage.add_message(session.id, "user", text)
    response = ask_model(storage, session, client)
    if response:
        process_model_response(storage, session, executor, response)


def handle_command(
    text: str,
    storage: Storage,
    session: Session,
    executor: CommandExecutor,
    client: LLMClient,
) -> bool:
    command, _, arg = text.partition(" ")
    command = command.lower()

    if command in {"/exit", "/quit"}:
        return True
    if command == "/help":
        console.print(Markdown(HELP_TEXT))
        return False
    if command in {"/context", "/scope"}:
        console.print(literal_panel(session.scope.summary(), title="Context", border_style="green"))
        return False
    if command == "/sessions":
        print_sessions(storage.list_sessions())
        return False
    if command == "/plan":
        console.print(Markdown(format_methodology(session.scope, arg.strip() or None)))
        return False
    if command == "/tools":
        print_tools(tool_inventory())
        return False
    if command == "/timeout":
        _handle_timeout(arg, storage, session, executor)
        return False
    if command == "/mode":
        _handle_mode(arg, storage, session)
        return False
    if command == "/paste":
        pasted = read_multiline("Paste command output. End with a line containing only EOF.")
        if not pasted.strip():
            console.print("[yellow]Nothing pasted.[/yellow]")
            return False
        prompt = (
            "Interpret this command output, update assessment state, and propose a useful next step.\n\n"
            "```text\n"
            f"{pasted}\n"
            "```"
        )
        send_to_model(prompt, storage, session, executor, client)
        return False
    if command == "/exec":
        if not arg.strip():
            console.print("[red]Usage: /exec <command>[/red]")
            return False
        proposal = CommandProposal(
            phase="Execution",
            technique="User command",
            commands=[arg.strip()],
            risk_level=RiskLevel.MEDIUM,
            expected_outcome="Capture command output.",
            next_steps="Review output and continue.",
            category="user_command",
        )
        run_proposal(storage, session, executor, proposal, confirm=False)
        return False
    if command == "/report":
        default_path = REPORTS_DIR / f"{_report_slug(session.name)}-{session.id[:8]}.md"
        destination = Path(arg.strip()) if arg.strip() else default_path
        summary = generate_executive_summary(storage, session, client)
        try:
            report_path = export_markdown(storage, session, destination, executive_summary=summary)
        except (OSError, RuntimeError) as exc:
            print_status("[red]Report not written:[/red]", str(exc))
            return False
        print_status("[green]Report exported to[/green]", str(report_path))
        return False
    if command == "/findings":
        print_findings(storage.list_findings(session.id))
        return False

    console.print("[red]Unknown command. Type /help.[/red]")
    return False


def _handle_timeout(
    arg: str, storage: Storage, session: Session, executor: CommandExecutor
) -> None:
    if not arg.strip():
        console.print(f"Current command timeout: [#75c8ba]{executor.timeout} seconds[/#75c8ba]")
        return
    try:
        timeout = int(arg.strip())
    except ValueError:
        console.print("[red]Timeout must be an integer number of seconds.[/red]")
        return
    if timeout < 1:
        console.print("[red]Timeout must be at least 1 second.[/red]")
        return
    executor.timeout = timeout
    storage.add_event(session.id, "timeout_changed", {"timeout": timeout})
    console.print(f"[green]Command timeout set to {timeout} seconds.[/green]")


def _handle_mode(arg: str, storage: Storage, session: Session) -> None:
    if not arg:
        session.mode = _prompt_mode(default=session.mode)
    else:
        try:
            session.mode = ExecutionMode(arg.strip().lower())
        except ValueError:
            console.print("[red]Mode must be manual, assisted, or automated.[/red]")
            return
    storage.update_session(session)
    storage.add_event(session.id, "mode_changed", {"mode": session.mode.value})
    console.print(f"[green]Mode set to {session.mode.value}.[/green]")


def ask_model(storage: Storage, session: Session, client: LLMClient) -> str:
    history = storage.list_messages(session.id, limit=HISTORY_FETCH_LIMIT)
    messages = build_messages(session.scope, history)
    console.print("[bold magenta]assistant[/bold magenta]")
    chunks: list[str] = []
    try:
        for chunk in client.chat(messages):
            chunks.append(chunk)
            stream_chunk(chunk)
        console.print()
    except LLMError as exc:
        print_status("\n[red]Model error:[/red]", str(exc))
        console.print(
            "Your message is saved. Check that the model server is running and exposes "
            "/chat/completions, then send another message."
        )
        return ""

    response = "".join(chunks).strip()
    if response:
        storage.add_message(session.id, "assistant", response)
    else:
        console.print("[yellow]The model returned an empty reply.[/yellow]")
    return response


def generate_executive_summary(storage: Storage, session: Session, client: LLMClient) -> str | None:
    findings = storage.list_findings(session.id)
    if not findings:
        return None

    digest_lines = ["Findings:"]
    for finding in findings:
        digest_lines.append(
            f"- [{finding.severity.value}] {finding.title}: {finding.evidence or 'no evidence'} "
            f"| impact: {finding.business_impact or 'n/a'}"
        )

    messages = build_messages(
        session.scope, [], user_text="\n".join(digest_lines), system_prompt=REPORTER_PROMPT
    )
    chunks: list[str] = []
    try:
        for chunk in client.chat(messages):
            chunks.append(chunk)
    except LLMError as exc:
        print_status("[yellow]Executive summary skipped:[/yellow]", str(exc))
        return None
    return "".join(chunks).strip() or None


def process_model_response(
    storage: Storage,
    session: Session,
    executor: CommandExecutor,
    response: str,
) -> None:
    for finding in extract_findings(response):
        storage.add_finding(session.id, finding)
        storage.add_event(
            session.id,
            "finding_recorded",
            {"title": finding.title, "severity": finding.severity.value},
        )
        print_status("[green]Finding recorded:[/green]", finding.title)

    proposal = extract_command_proposal(
        response, unattended=session.mode == ExecutionMode.AUTOMATED
    )
    if not proposal:
        return

    display_proposal(proposal)
    if session.mode == ExecutionMode.MANUAL:
        console.print(
            "[#75c8ba]Manual mode:[/#75c8ba] run externally, then use `/paste` for output."
        )
        return
    if session.mode == ExecutionMode.ASSISTED:
        run_proposal(storage, session, executor, proposal, confirm=True)
        return
    run_proposal(storage, session, executor, proposal, confirm=False)


def run_proposal(
    storage: Storage,
    session: Session,
    executor: CommandExecutor,
    proposal: CommandProposal,
    confirm: bool,
) -> None:
    if confirm and not Confirm.ask("Execute command(s)?", default=False):
        console.print("[yellow]Execution cancelled.[/yellow]")
        return

    for command in proposal.commands:
        console.print(literal_panel(command, title="Executing", border_style="yellow"))
        try:
            result = executor.run(command)
        except CommandStartError as exc:
            print_status("[red]Command could not start:[/red]", str(exc))
            return
        status = result.status
        storage.add_command_run(session.id, proposal.to_dict(), result.to_dict(), status)
        storage.add_event(session.id, "command_executed", {"command": command, "status": status})
        output = result.combined_output()
        if output:
            console.print(literal_panel(excerpt(output, 6000), title=status, border_style="blue"))
        else:
            console.print(f"[blue]{status}: no output[/blue]")

        model_output = excerpt(output, MODEL_OUTPUT_CONTEXT_CHARS)
        prompt = (
            "Command output for assessment context.\n\n"
            f"Command: `{command}`\n"
            f"Status: `{status}`\n\n"
            "```text\n"
            f"{model_output}\n"
            "```"
        )
        storage.add_message(session.id, "user", prompt)
        if result.interrupted:
            return


def _prompt_mode(default: ExecutionMode) -> ExecutionMode:
    mode = Prompt.ask(
        "Execution mode",
        choices=[item.value for item in ExecutionMode],
        default=default.value,
    )
    return ExecutionMode(mode)


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _report_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", value.lower()).strip(".-_")
    return slug or "session"
