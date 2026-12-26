from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .methodology import ToolStatus
from .models import CommandProposal, Finding, Session
from .text import visible

console = Console()


def literal(value: str) -> Text:
    return Text(visible(value))


def literal_panel(
    content: str,
    *,
    title: str | None = None,
    border_style: str = "#75c8ba",
    expand: bool = True,
) -> Panel:
    return Panel(literal(content), title=title, border_style=border_style, expand=expand)


def stream_chunk(chunk: str) -> None:
    console.print(literal(chunk), end="", soft_wrap=True)


def print_status(prefix_markup: str, value: str) -> None:
    console.print(prefix_markup, literal(value))


def display_proposal(proposal: CommandProposal) -> None:
    table = Table(title="Command proposal")
    table.add_column("Field", style="#75c8ba")
    table.add_column("Value")
    table.add_row("Phase", literal(proposal.phase))
    table.add_row("Technique", literal(proposal.technique))
    table.add_row("Category", literal(proposal.category))
    table.add_row("Risk", literal(proposal.risk_level.value))
    table.add_row("Estimated time", literal(proposal.estimated_time))
    table.add_row("Impact", literal(proposal.impact))
    table.add_row("Expected", literal(proposal.expected_outcome))
    table.add_row("Next", literal(proposal.next_steps))
    console.print(table)
    for index, command in enumerate(proposal.commands, start=1):
        console.print(literal_panel(command, title=f"Command {index}"))


def print_findings(findings: list[Finding]) -> None:
    if not findings:
        console.print("No findings recorded yet.")
        return
    table = Table(title="Findings")
    table.add_column("Title")
    table.add_column("Severity")
    table.add_column("Classification")
    for finding in findings:
        table.add_row(
            literal(finding.title),
            literal(finding.severity.value),
            literal(finding.classification or "n/a"),
        )
    console.print(table)


def print_sessions(sessions: list[Session]) -> None:
    if not sessions:
        console.print("No sessions saved yet.")
        return
    table = Table(title="Sessions")
    table.add_column("ID")
    table.add_column("Name")
    table.add_column("Mode")
    table.add_column("Updated")
    table.add_column("Targets")
    for item in sessions:
        table.add_row(
            literal(item.id),
            literal(item.name),
            literal(item.mode.value),
            literal(item.updated_at),
            literal(", ".join(item.scope.authorized_targets) or "none"),
        )
    console.print(table)


def print_tools(statuses: list[ToolStatus]) -> None:
    table = Table(title="Local tool inventory")
    table.add_column("Category", style="#75c8ba")
    table.add_column("Tool")
    table.add_column("Status")
    table.add_column("Path")
    for item in statuses:
        status = "[green]installed[/green]" if item.installed else "[yellow]missing[/yellow]"
        table.add_row(
            literal(item.category), literal(item.name), status, literal(item.path or "n/a")
        )
    console.print(table)


def read_multiline(prompt: str) -> str:
    console.print(prompt)
    lines: list[str] = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if line == "EOF":
            break
        lines.append(line)
    return "\n".join(lines)
