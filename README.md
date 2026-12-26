<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/wizards-ecosystem/wizards-pick/main/docs/assets/pick-logo-dark.png">
    <img src="https://raw.githubusercontent.com/wizards-ecosystem/wizards-pick/main/docs/assets/pick-logo.png" alt="The Wizard's Pick" width="420">
  </picture>
</h1>

Pick is a terminal assistant for one operator on an authorized security test: a local model
proposes the next command, you choose how it runs, and the session exports as a Markdown report.

**Status: feature-complete, maintenance only.** See [scope and maintenance](#scope-and-maintenance).

[![CI](https://github.com/wizards-ecosystem/wizards-pick/actions/workflows/ci.yml/badge.svg)](https://github.com/wizards-ecosystem/wizards-pick/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-285e63)](https://github.com/wizards-ecosystem/wizards-pick/blob/main/pyproject.toml)
[![License](https://img.shields.io/badge/license-MIT-272522)](https://github.com/wizards-ecosystem/wizards-pick/blob/main/LICENSE)

> [!WARNING]
> Pick proposes and can execute shell commands. Use it only on systems you own or have
> explicit written permission to test. You are responsible for the authorized targets,
> techniques, testing window, credentials, data handling, and operating environment.

## What The Wizard's Pick does

Pick keeps assessment context, model conversation, command results, findings, and reports in a
local SQLite-backed workflow. It uses an OpenAI-compatible model endpoint, configured by default
for a project-local Ollama server at `127.0.0.1:11435`.

```mermaid
flowchart LR
    U[Operator] --> P[Pick terminal]
    P -->|127.0.0.1:11435| O[Project-local Ollama]
    O --> M[DeepHat-V1-7B]
    P --> C[Shell command]
    C --> D[(SQLite session)]
    D --> R[Markdown report]
```

The model can return structured command proposals and findings. Pick records commands executed
through the application and exports all recorded command and audit entries for a session, with
bounded output excerpts.

## Execution model

| Mode | Behavior |
|---|---|
| `manual` | Default. The model proposes commands; the operator runs them elsewhere and can paste the output back. |
| `assisted` | Pick asks once before executing a proposal. |
| `automated` | Pick executes parsed model proposals without confirmation, including proposals influenced by captured target output. |

A proposal is the JSON block Pick asks the model for. When a reply contains no JSON block, the first
shell or untagged code fence counts as the proposal in `manual` and `assisted` mode, where you see
the command before it runs. `automated` mode accepts only a proposal in a fence tagged `json`, or
commands in a fence tagged `bash`, `sh`, `shell` or `zsh`, because models quote target output in
plain text and other fences and that text must not run unseen. A reply that is cut short, malformed
or interrupted never produces a proposal.

`/exec` always executes the supplied command, independent of the current mode. Commands go to the
host shell as written, with no standard input, so a command that prompts fails instead of waiting.
The default wall-clock timeout is 300 seconds, and combined captured output is limited to
1,000,000 bytes. On POSIX systems Pick terminates the command's process group when either bound is
reached or when you press Ctrl-C, and records what was captured. Pick cannot stop a process that
runs as another user, such as a scan started with `sudo`, or one that starts its own session. When
it detects one, the recorded output says the command may still be running; stop it yourself.

Control and invisible characters in model replies, command output and reports are shown as escapes
such as `\x1b`, so target output cannot rewrite the terminal or disguise a proposed command.

## Requirements

- Python 3.11 or newer
- An OpenAI-compatible model server that streams `/v1/chat/completions`

The bundled model setup also needs Linux or WSL2 on x86-64, `curl`, `tar`, `sha256sum` and about
20 GB of free storage. The client may work on other platforms with your own server; CI covers Linux.

## Install

```bash
python3 -m venv ~/.venvs/pick
~/.venvs/pick/bin/python -m pip install wizards-pick
~/.venvs/pick/bin/wizards-pick --help
```

Debian and Ubuntu ship `venv` separately as `python3-venv`. `pipx install wizards-pick` and
`uv tool install wizards-pick` also work.

## Connect a model

To use an Ollama server and model you already have:

```bash
export WIZARDS_PICK_OLLAMA_HOST=127.0.0.1:11434
export WIZARDS_PICK_MODEL=<model name>
export WIZARDS_PICK_CONTEXT_TOKENS=<context window the server really uses>
```

To build the default DeepHat-V1-7B model in an isolated project-local Ollama instead, use a source
checkout:

```bash
git clone https://github.com/wizards-ecosystem/wizards-pick.git
cd wizards-pick
scripts/ollama-local.sh install
scripts/ollama-local.sh serve
```

Then, in a second terminal in the same directory:

```bash
scripts/ollama-local.sh build
```

`build` downloads DeepHat-V1-7B Q8_0 from a pinned Hugging Face revision, verifies its SHA-256
digest, and creates the `deephat` Ollama model in `.wizards-pick/`. To use another GGUF, set both
`DEEPHAT_GGUF_URL` and `DEEPHAT_GGUF_SHA256`.

The application code is MIT-licensed. The default model repository identifies the model license as
Apache-2.0. Review the model card and license before redistribution:
[mradermacher/DeepHat-V1-7B-GGUF](https://huggingface.co/mradermacher/DeepHat-V1-7B-GGUF).

## Run

```bash
wizards-pick                 # offer the latest session, or create one
wizards-pick --new           # create a session
wizards-pick --session ID    # resume a session listed by /sessions
```

The first session wizard records targets and context, focus areas, exclusions, testing window,
authorization reference, intensity, emergency contact, and notes. This information guides the
model. Pick does not enforce it against generated commands.

| Command | Behavior |
|---|---|
| `/context`, `/scope` | Show the session context |
| `/sessions` | List saved sessions |
| `/plan [phase\|all]` | Show an offline assessment plan |
| `/tools` | Check common assessment tools on `PATH` |
| `/mode manual\|assisted\|automated` | Change execution mode |
| `/timeout [seconds]` | Show or set the positive command timeout for this run |
| `/exec <command>` | Execute a shell command and record the result |
| `/paste` | Paste external output, ending with a line containing only `EOF` |
| `/findings` | List recorded findings |
| `/report [path]` | Export a Markdown report, replacing an existing file at that path |
| `/help`, `/exit` | Show help or quit |

Ctrl-C stops the running command or model reply and returns to the prompt. At the prompt, Ctrl-C or
Ctrl-D quits.

If the model server fails, your message stays in the session. Everything except model replies keeps
working, including `/exec`, `/plan` and `/report`; start the server and send another message to
continue.

| Exit status | Meaning |
|---|---|
| `0` | The session ended normally |
| `1` | A setting is invalid, session data is unusable, or input ended during setup |
| `2` | Invalid arguments or an unknown session ID |
| `130` | Interrupted with Ctrl-C during setup |

## Data and network behavior

By default, CLI state is written to `.wizards-pick/` under the directory where Pick starts. Set
`WIZARDS_PICK_DATA_DIR` to choose another location. The setup script keeps its Ollama runtime,
model, cache, home, and logs in the repository's `.wizards-pick/` directory.

State directories are created with owner-only permissions on POSIX systems. SQLite files and
reports are written with mode `0600`. Reports and command history are unredacted and may contain
sensitive assessment data.

Inference uses loopback by default. The setup commands download Ollama and the model, and executed
assessment commands can use the network. `WIZARDS_PICK_URL` can point the client at another
OpenAI-compatible endpoint, but Pick does not add authentication headers. A remote endpoint
receives session context and conversation content.

Settings are read from the environment at startup:

| Variable | Default |
|---|---|
| `WIZARDS_PICK_DATA_DIR` | `<current directory>/.wizards-pick` |
| `WIZARDS_PICK_MODEL` | `deephat` |
| `WIZARDS_PICK_OLLAMA_HOST` | `127.0.0.1:11435` |
| `WIZARDS_PICK_URL` | `http://127.0.0.1:11435/v1/chat/completions` |
| `WIZARDS_PICK_CONTEXT_TOKENS` | `32768` |
| `WIZARDS_PICK_RESPONSE_TOKENS` | `2048` |

## Uninstall

```bash
python -m pip uninstall wizards-pick
```

Uninstalling leaves session data in place. Each directory where you ran Pick can hold a
`.wizards-pick/` folder with the only copy of its sessions and reports; export what you need before
deleting it. In a source checkout, the same folder also holds the Ollama runtime and model.

## Scope and maintenance

Pick keeps an engagement record beside a local model without Docker, an account or an API key, and
it leaves execution to you unless you change the mode. Deliberate exclusions:

- No scope enforcement, command denylist, sandbox, approval service or output redaction. Supply
  those through the account, container, virtual machine, network and engagement process.
- No autonomous agent loop, bundled scanners or exploits, target discovery, or credential handling.
- No model hosting beyond the optional setup script, no cloud provider integration, no
  authentication headers.
- No merging of findings across sessions, multi-operator use, web interface or plugins.

Findings and summaries come from the model. Validate them before you deliver a report.

Other tools fit better when you need something else. [PentestGPT](https://github.com/GreyDGL/PentestGPT)
offers an interactive guide and an autonomous agent, [PentAGI](https://github.com/vxcontrol/pentagi)
runs autonomous agents in Docker, [`llm`](https://github.com/simonw/llm) is a general model client
that logs to SQLite, and [The Wizard's Familiar](https://github.com/wizards-ecosystem/wizards-familiar)
is a local coding agent that edits files and saves no conversations.

Pick changes only for security fixes, data loss, failures of behavior documented here, supported
Python or Rich versions that break it, and pinned downloads that stop working. Feature requests are
out of scope.

### What has been verified

Checked on 2026-12-26 with Python 3.12 under WSL2 on a desktop CPU, using a scripted local
endpoint in place of a model:

- a clean wheel install, a full session with an approved command, a finding, a report and a resume;
- invalid arguments, settings, URLs, report paths and databases;
- an unreachable server, HTTP errors, dropped and truncated replies, and recovery afterwards;
- interrupting commands and replies, timeouts, and detached child processes.

Startup took about 0.1 seconds and exporting 500 commands with 51 KB of output each about
0.1 seconds. Model speed dominates everything else. These checks say nothing about the quality of
DeepHat's or any other model's proposals. Context budgeting assumes four characters per token, so
dense output can exceed the window; lower `WIZARDS_PICK_CONTEXT_TOKENS` if the server reports that.

## Development

See the [contribution guide](https://github.com/wizards-ecosystem/wizards-pick/blob/main/CONTRIBUTING.md),
[security policy](https://github.com/wizards-ecosystem/wizards-pick/security/policy) and
[storage and output decisions](https://github.com/wizards-ecosystem/wizards-pick/blob/main/docs/decisions/2026-10-07-maintenance.md).

<div align="center">
<sub>Maintained by <a href="https://isaaclimb.com">Isaac Limb</a>. Read the <a href="https://isaaclimb.com/projects/penetration-llm.html">project writeup</a>.</sub>
</div>
