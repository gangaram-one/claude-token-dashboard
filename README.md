# Claude Token Dashboard

A local dashboard that reads your Claude Code session files (`~/.claude/projects/`) and shows token usage and cost — per project, per session, and per prompt.

**No API key needed. No internet. Pure local.**

![Python 3.6+](https://img.shields.io/badge/python-3.6%2B-blue) ![No dependencies](https://img.shields.io/badge/dependencies-none-green) ![stdlib only](https://img.shields.io/badge/stdlib-only-lightgrey)

---

## Features

- **Cost tracking** — per prompt, session, and project using published Anthropic pricing
- **Token breakdown** — input, output, cache write, cache read
- **Last 5 prompts** per session with individual token counts and cost
- **Archive / Restore** — hide projects from totals without deleting data
- **Delta badges** — shows `+N tokens` and `+$X` since your last refresh
- **Manual refresh** — you control when data updates
- **Auto-discovers** new projects and sessions on every refresh

---

## Requirements

- Python 3.6+ (pre-installed on macOS and most Linux)
- Claude Code CLI (so `~/.claude/projects/` exists with session data)

---

## Option 1 — Run directly (personal use)

```bash
git clone https://github.com/gangaram-one/code-examples.git
cd code-examples/claude-token-dashboard
python3 server.py
```

Opens `http://localhost:8765` automatically.

To make it a global command, add an alias to your shell profile (`~/.zshrc` or `~/.bashrc`):

```bash
echo "alias claude-dash='python3 $(pwd)/server.py'" >> ~/.zshrc
source ~/.zshrc
```

Then run from anywhere:

```bash
claude-dash
```

---

## Option 2 — One-line install (share with your team)

This downloads `server.py` to `~/.local/bin/` and makes it executable:

```bash
mkdir -p ~/.local/bin && \
curl -sSL https://raw.githubusercontent.com/gangaram-one/code-examples/main/claude-token-dashboard/server.py \
  -o ~/.local/bin/claude-dash && \
chmod +x ~/.local/bin/claude-dash
```

Make sure `~/.local/bin` is on your PATH (it usually is on modern macOS/Linux). If not, add it:

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc && source ~/.zshrc
```

Then run from anywhere:

```bash
claude-dash
```

To update to the latest version, just re-run the `curl` command above.

---

## Usage

| Action | How |
|---|---|
| Refresh data | Click the green **↻ Refresh** button |
| See sessions | Click any project row |
| See last 5 prompts | Click any session card |
| Archive a project | Click **📦 Archive** — removes it from totals |
| Restore a project | Expand the **Archived Projects** drawer → click **↩ Restore** |
| Stop the server | `Ctrl+C` in the terminal |

Archive state and the delta snapshot are stored in your browser's `localStorage` and persist across restarts.

---

## Pricing used

| Model | Input | Output | Cache Write | Cache Read |
|---|---|---|---|---|
| Claude Opus 4 | $15.00 | $75.00 | $18.75 | $1.50 |
| Claude Sonnet 4 | $3.00 | $15.00 | $3.75 | $0.30 |
| Claude Haiku 4 | $0.80 | $4.00 | $1.00 | $0.08 |
| Claude 3.5 Sonnet | $3.00 | $15.00 | $3.75 | $0.30 |
| Claude 3.5 Haiku | $0.80 | $4.00 | $1.00 | $0.08 |
| Claude 3 Opus | $15.00 | $75.00 | $18.75 | $1.50 |
| Claude 3 Haiku | $0.25 | $1.25 | $0.30 | $0.03 |

Per 1M tokens (USD). Unrecognised models fall back to Sonnet rates and are marked with `~`.

---

## How it works

Claude Code writes a `.jsonl` file for every session under `~/.claude/projects/<project>/`.
Each assistant message contains a `usage` block with token counts and the model name.
This server reads all those files on every refresh, pairs user prompts to assistant responses via UUID, and aggregates everything in the browser — nothing leaves your machine.
