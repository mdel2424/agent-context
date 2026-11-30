---
name: codex-sync-setup
description: Set up or verify cross-device Codex session syncing on Linux/macOS using csync, a user-owned private Git repository for ~/.codex/sessions, and optional cresume thread picker integration. Use when setting up Codex sync on a new machine, troubleshooting csync, or migrating existing local Codex sessions into a private sync repo.
---

# Cross-Device Codex Sync Setup (`csync`)

Set up Git-backed, cross-device syncing for Codex CLI transcripts (`~/.codex/sessions`) using `tools/csync` from this repository and a **private** Git repository owned by the user.

## Core Rules

1. **Always keep the sessions repo private.** Codex session transcripts (`rollout-*.jsonl` / `rollout-*.jsonl.zst`) contain full coding prompts, file snippets, and tool outputs. Never point `~/.codex/sessions` at a public repository.
2. **Never nest a clone inside `~/.codex/sessions/`.** The `.git` directory must live directly at `~/.codex/sessions/.git` (not `~/.codex/sessions/codex-sessions/.git`).
3. **Never overwrite newer local sessions.** If `~/.codex/sessions` already exists and is not yet a Git checkout of the sessions repo, move it aside to `~/.codex/sessions.bak` first, clone cleanly, and merge existing rollouts back with `rsync -a --update`.
4. **Never commit secrets or non-rollout files.** `csync` only stages `rollout-*.jsonl` and `rollout-*.jsonl.zst` files (excluding `*.sync-conflict-*`) and refuses files over 95 MiB.
5. **Confirm before destructive actions or remote repo creation.** Ask the user for their GitHub username / private sessions repo URL and machine label (e.g., `desktop`, `laptop`) if not already known.

## Prerequisites Check

Verify required tools before changing anything:

```bash
git --version
gh auth status          # Needed for HTTPS Git credentials / creating the private repo
command -v flock        # Used by csync for concurrent-session locking (util-linux on Linux)
command -v zstd || true # Optional, recommended for compressed rollout archives
command -v cresume || true # Optional interactive picker for `csync resume`
```

Check current local state:

```bash
ls -la "${CODEX_HOME:-$HOME/.codex}/sessions" 2>/dev/null || true
git -C "${CODEX_HOME:-$HOME/.codex}/sessions" remote -v 2>/dev/null || true
cat "$HOME/.config/agent-sync/machine-name" 2>/dev/null || true
command -v csync || true
```

## Workflow 1: First Machine (Bootstrap a New Private Sessions Repo)

Use when the user does not have a private `codex-sessions` repository yet:

1. **Create a private GitHub repository** (confirm repo name with user, e.g., `<USER>/codex-sessions`):
   ```bash
   gh repo create codex-sessions --private --description "Private Codex CLI session transcripts"
   ```
2. **Initialize `${CODEX_HOME:-$HOME/.codex}/sessions` directly as a Git repo on `main`:**
   ```bash
   SESSIONS_DIR="${CODEX_HOME:-$HOME/.codex}/sessions"
   mkdir -p "$SESSIONS_DIR"
   git -C "$SESSIONS_DIR" init -b main
   git -C "$SESSIONS_DIR" remote add origin "https://github.com/<USER>/codex-sessions.git"
   ```
3. **Install `csync` and label this machine** (see Workflow 3 below).
4. **Perform the initial push** (make sure no Codex session is actively writing rollouts first):
   ```bash
   csync push "initial sessions from $(cat "$HOME/.config/agent-sync/machine-name")"
   ```

## Workflow 2: Additional Machine (Clone Existing Private Sessions Repo)

Use when `<USER>/codex-sessions` already exists on GitHub:

1. **Ensure no running Codex process is writing to `sessions/`.**
2. **Back up any existing non-git sessions directory and clone directly to `sessions/`:**
   ```bash
   SESSIONS_DIR="${CODEX_HOME:-$HOME/.codex}/sessions"
   if [[ -d "$SESSIONS_DIR" && ! -d "$SESSIONS_DIR/.git" ]]; then
     mv "$SESSIONS_DIR" "${SESSIONS_DIR}.bak"
   fi
   if [[ ! -d "$SESSIONS_DIR/.git" ]]; then
     git clone "https://github.com/<USER>/codex-sessions.git" "$SESSIONS_DIR"
   fi
   ```
3. **Merge any local-only rollouts from the backup without clobbering newer files:**
   ```bash
   if [[ -d "${SESSIONS_DIR}.bak" ]]; then
     rsync -a --update --exclude='.stfolder' --exclude='*.sync-conflict-*' \
       "${SESSIONS_DIR}.bak/" "$SESSIONS_DIR/"
   fi
   ```
4. **Install `csync` and label this machine** (see Workflow 3 below).
5. **Verify and push any merged local rollouts:**
   ```bash
   csync status
   csync push   # Only if csync status shows untracked/modified rollouts
   ```
   Once verified, remind the user they can remove `${SESSIONS_DIR}.bak` when comfortable.

## Workflow 3: Install `csync`, Skill Symlinks, and Machine Label

Assuming this repository is cloned at `~/.agent-context` (adjust path if cloned elsewhere):

```bash
REPO_DIR="${AGENT_CONTEXT_DIR:-$HOME/.agent-context}"
mkdir -p "$HOME/.local/bin" "$HOME/.config/agent-sync" "$HOME/.agents/skills" "$HOME/.codex/skills"

# Install csync on PATH
ln -sfn "$REPO_DIR/tools/csync" "$HOME/.local/bin/csync"

# Link this skill for Codex and compatible agents
ln -sfn "$REPO_DIR/skills/codex-sync-setup" "$HOME/.agents/skills/codex-sync-setup"
ln -sfn "$REPO_DIR/skills/codex-sync-setup" "$HOME/.codex/skills/codex-sync-setup"

# Label this machine (e.g. desktop or laptop)
echo "<machine-name>" > "$HOME/.config/agent-sync/machine-name"
```

Verify `~/.local/bin` is on `PATH`; if not, add `export PATH="$HOME/.local/bin:$PATH"` to the user's shell profile.

### Optional: Install `cresume` for `csync resume`

If the user wants interactive session picking via `csync resume` (requires `fzf` and `python3`):
- Install [`cresume`](https://github.com/mdel2424/cresume) so `cresume` is on `PATH`.
- Check `cresume --help`.

## Workflow 4: Verification & Troubleshooting

Run these checks after setup:

```bash
csync --help
csync status
git -C "${CODEX_HOME:-$HOME/.codex}/sessions" rev-parse --abbrev-ref HEAD   # must be main
```

Optionally run the disposable integration test suite (does not touch real sessions):

```bash
python3 -m unittest discover -s "$HOME/.agent-context/tests" -v
```

### Common Issues

- **`csync: local session changes are pending`** — Run `csync pull --stash` to stash uncommitted local rollout changes safely before fast-forwarding, or `csync push` to commit and upload them first.
- **`csync: thread <uuid> changed differently on both machines`** — The same thread was edited on two devices without syncing in between. Both versions are preserved in Git; inspect `git -C ~/.codex/sessions status` and `git log --all --oneline -n 10` before resolving.
- **`csync: refusing to commit staged file over 95 MiB`** — GitHub rejects files over 100 MB. Compress the large `.jsonl` rollout with `zstd` or archive it outside `~/.codex/sessions` before running `csync push`.
- **`csync: a session is running`** — Close all `csync`-wrapped Codex terminals; automatic push runs when the last wrapped session exits.
