# Cross-Device Agent Session Sync

For Pi, use [`psync` and `codex-to-pi`](docs/pi-sessions.md). Pi has its own private session repository. `psync resume` uses a compact `fzf` picker when available and falls back to Pi's native picker. The Codex workflow below is still supported for archived and legacy sessions.

## Cross-Device Codex Sync (`csync`)

A lightweight, Git-backed wrapper (`tools/csync`) and agent setup skill (`skills/codex-sync-setup`) for syncing [Codex CLI](https://github.com/openai/codex) session transcripts (`~/.codex/sessions`) across machines using your own **private** Git repository.

## How It Works

| What | Where it lives | How it syncs |
| :--- | :--- | :--- |
| **Project code** | Normal Git repositories | Standard `git pull` / `git push` |
| **Codex sessions** | `~/.codex/sessions` (your **private** Git repo) | `csync` over HTTPS/SSH Git |
| **Sync tool & setup skill** | `~/.agent-context` (this public repo) | `git pull` |

> **Important:** This repository contains tooling, tests, and setup skills, not transcripts. Keep your actual `~/.codex/sessions` repository **private** — session rollouts contain your prompts, code snippets, and command outputs.

---

## Everyday Usage

Run these from **any** project directory:

```bash
csync codex           # Pull latest sessions when possible, run codex, push on exit
csync resume          # Pull latest sessions when possible, pick a thread via cresume, push on exit
```

Manual sync commands:

```bash
csync status          # Check ahead/behind & uncommitted rollouts
csync pull            # Fast-forward from origin/main
csync pull --stash    # Stash local rollout changes, then fast-forward from origin/main
csync push [message]  # Commit rollouts, safely rebase if needed, and push
```

### Multi-Terminal & Offline Behavior

- **Multiple terminals:** The first `csync` launch pulls (or falls back to local sessions if offline). Additional concurrent `csync` terminals reuse the local copy, and the auto-push waits until the last wrapped session exits so in-progress writes are never snapshotted mid-line.
- **Closing the terminal:** `csync` starts a helper outside the terminal on systems with `setsid`. It can push after the last wrapped session ends, even if the terminal takes down the wrapper. Check `${CODEX_HOME:-$HOME/.codex}/sessions/.git/csync-terminal-close.log` for the result. If the machine shuts down before the push or the network is unavailable, run `csync push` when back online.
- **Offline work:** Keep using Codex locally; when back online, close running sessions and run `csync push`.
- **Stash recovery:** `csync pull --stash` saves tracked and untracked rollout changes in Git's stash before pulling. Inspect stashes with `git -C "${CODEX_HOME:-$HOME/.codex}/sessions" stash list`.

---

## Guardrails

- **Rollout files only:** `csync push` stages only `rollout-*.jsonl` and `rollout-*.jsonl.zst` files (skipping `*.sync-conflict-*`) and refuses to commit if unrelated files are staged.
- **95 MiB file guard:** Stops before committing any rollout over 95 MiB so GitHub's 100 MB limit cannot poison repository history. Compress large rollouts with `zstd` (install `zstd` on each machine to browse compressed sessions with [`cresume`](https://github.com/mdel2424/cresume)).
- **Divergence protection:** Before rebasing, `csync push` checks whether the same thread UUID changed differently on both machines (including generation suffixes and `.zst` variants) and stops instead of silently overwriting either copy.
- **Code stays separate:** `csync` only syncs Codex transcripts — continue pushing/pulling your actual project repos with Git.

---

## Quick Setup (New Linux / macOS Machine)

You can either point an agent at [`skills/codex-sync-setup/SKILL.md`](skills/codex-sync-setup/SKILL.md) and ask it to set up Codex sync, or run the steps manually:

```bash
# 1. Authenticate GitHub CLI (or configure SSH keys)
gh auth login

# 2. Clone this repo for csync + setup skill
git clone https://github.com/mdel2424/agent-context.git ~/.agent-context

# 3. Create (first machine) or clone (additional machines) your PRIVATE sessions repo
#    Back up any existing non-git ~/.codex/sessions folder first:
[ -d ~/.codex/sessions ] && [ ! -d ~/.codex/sessions/.git ] && mv ~/.codex/sessions ~/.codex/sessions.bak
git clone https://github.com/<your-user>/codex-sessions.git ~/.codex/sessions
[ -d ~/.codex/sessions.bak ] && rsync -a --update --exclude='.stfolder' --exclude='*.sync-conflict-*' \
  ~/.codex/sessions.bak/ ~/.codex/sessions/

# 4. Install csync, link the setup skill, and label this machine
mkdir -p ~/.config/agent-sync ~/.local/bin ~/.agents/skills ~/.codex/skills
echo "laptop" > ~/.config/agent-sync/machine-name   # or "desktop"
ln -sfn ~/.agent-context/tools/csync ~/.local/bin/csync
ln -sfn ~/.agent-context/skills/codex-sync-setup ~/.agents/skills/codex-sync-setup
ln -sfn ~/.agent-context/skills/codex-sync-setup ~/.codex/skills/codex-sync-setup

# 5. Verify
csync status
```

Optional: install [`cresume`](https://github.com/mdel2424/cresume) (and `fzf` + `zstd`) to enable interactive thread picking with `csync resume`.

---

## Tests

Run the integration test suite against disposable temporary repositories and fake CLIs:

```bash
python3 -m unittest discover -s tests -v
```

`test_resume_*` expects [`cresume`](https://github.com/mdel2424/cresume) on `PATH` (or `CRESUME_UNDER_TEST=/path/to/cresume`).
