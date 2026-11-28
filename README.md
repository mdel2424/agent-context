# Agent Workflow Guide (`~/.agent-context`)

One-page guide for working across **Ubuntu desktop**, **laptop**, and **Android** with **Codex** (primary) and **Antigravity (`agy`)** (secondary).

## The Mental Model

| What | Where it lives | How it syncs |
| :--- | :--- | :--- |
| **Project code** | Normal Git repos (`~/dev/...`) | Normal `git pull` / `git push` |
| **Codex threads** | `~/.codex/sessions` (`<your-user>/codex-sessions`) | `csync` (HTTPS Git, replaces Syncthing) |
| **Private handoff notes & shared tools** | `~/.agent-context` (`mdel2424/agent-context`) | `handoff` skill (HTTPS Git, keeps public repos clean) |
| **Android chat + approvals** | T3 Code daemon on desktop (& laptop) | T3 Connect + Android app (**Supervised** mode) |

---

## Everyday Workflows

### 1. Codex in Terminal (Synced Desktop ↔ Laptop)
Run these from **any** project folder:

```bash
csync resume          # Pick a thread via cresume and push on exit
csync codex           # Start fresh Codex and push on exit
```

You can work on different threads in multiple `csync` terminals. The first launch tries to pull and falls back to local sessions if it cannot. Further launches use the local copy. Pushes run after the last wrapped session exits, so they cannot snapshot a half-written line from another wrapped session. Manual pulls and pushes require all wrapped sessions to be closed. The locks only coordinate `csync` processes on one machine. Close standalone Codex sessions that write to the same folder before syncing.

Use `/exit` in Codex and wait for the push to finish before closing the terminal or opening that thread on the other machine. After closing a terminal abruptly, run `csync push` from the same machine when its wrapped sessions have exited.

Manual commands if you need them:
```bash
csync status          # Check ahead/behind & uncommitted rollouts
csync pull            # Pull latest rollouts (--ff-only)
csync pull --stash    # Stash local rollout changes, then pull latest rollouts
csync push            # Commit & push rollouts (95 MiB guard + safe rebase)
```

Use `csync pull --stash && csync resume` to set aside old laptop rollouts before resuming. The stash includes tracked and untracked rollout changes and stays on that machine. List saved stashes with `git -C "${CODEX_HOME:-$HOME/.codex}/sessions" stash list`. The command stops if local commits are missing from the remote.

> **Remember:** `csync` only syncs Codex transcripts—still run `git push` / `git pull` for your actual code!

### 2. Private Handoffs (Codex ↔ `agy`, or Clean Checkpoints)
Use this whenever switching between **Codex** and **Antigravity**, or handing off across machines without touching public repos:

- **Before switching:** Tell Codex or `agy`: **`save handoff`**
  - Updates `~/.agent-context/repos/<repo>/<branch>.md` (<=150 lines, zero secrets) and pushes to `mdel2424/agent-context`.
- **On the other machine / agent:** `git pull` your code, then tell Codex or `agy`: **`resume handoff`**
  - Pulls the handoff note and cross-checks it against actual files and `git log` on disk.

### 3. Android Remote Control & Approvals (T3 Code)
- Open the **T3 Code** Android app and pick your **desktop** environment (always on, `Linger=yes`) or **laptop** (when awake).
- Keep permission mode on **Supervised** (T3 defaults to *Full access*) so commands/edits wait for your approval.
- Useful host commands:
  ```bash
  t3 status              # Check T3 Connect & background service
  t3 service restart     # Restart background service
  t3 update              # Update T3 CLI + service
  t3 service protect     # (Optional) Protect T3 server from OOM during heavy builds
  ```

### 4. Offline / Flaky / Offline Networks
- Keep working locally on your laptop (`codex`, `cresume`, local IDE, local Git commits).
- When back online:
  1. `git push` your code branch
  2. `csync push` your Codex rollouts
  3. `git -C ~/.agent-context push` (only if you saved a handoff while offline)
- If Cloudflare WARP hangs on restricted or flaky Wi-Fi, toggle WARP off (switch from auto-connect to manual).

---

## Guardrails & Troubleshooting

- **Divergent threads:** `csync push` checks both histories for divergent changes to the same thread UUID, including different generations or compressed filenames. It stops before rebasing if it finds a conflict and leaves both histories available. Keep one active writer per thread across computers.
- **Rollout files only:** `csync push` stages `.jsonl` and `.jsonl.zst` rollouts and skips Syncthing conflict copies. It stops if other files are already staged. Install `zstd` and update `cresume` on each machine to see compressed sessions in the picker.
- **Large rollout (>95 MiB):** `csync push` stops before committing so GitHub's 100 MB limit doesn't poison Git history. Compress or archive that rollout first.
- **No secrets in handoffs:** Never put `.env` values, API keys, or tokens into `~/.agent-context`.
- **Don't sync `agy` or T3 SQLite DBs:** Local Antigravity and T3 databases stay machine-local; use `handoff` (or `agy --remote-agent` for cloud-hosted `agy` threads) instead.

To run the integration tests with disposable Git repositories and fake agent commands, run `python3 -m unittest discover -s tests -v` from `~/.agent-context`. Ensure `cresume` is on `PATH` or set `CRESUME_UNDER_TEST` to the path of the picker you are testing.

---

## New Linux Machine Setup

```bash
# 1. Authenticate GitHub CLI over HTTPS
gh auth login

# 2. Clone private context repo (includes csync + handoff skill)
git clone https://github.com/mdel2424/agent-context.git ~/.agent-context

# 3. Clone Codex sessions (back up existing folder first if present)
[ -d ~/.codex/sessions ] && mv ~/.codex/sessions ~/.codex/sessions.bak
git clone https://github.com/<your-user>/codex-sessions.git ~/.codex/sessions
[ -d ~/.codex/sessions.bak ] && rsync -a --update --exclude='.stfolder' --exclude='*.sync-conflict-*' \
  ~/.codex/sessions.bak/ ~/.codex/sessions/

# 4. Label machine & link csync + shared handoff skill
mkdir -p ~/.config/agent-sync ~/.local/bin ~/.agents/skills ~/.codex/skills
echo "laptop" > ~/.config/agent-sync/machine-name   # or "desktop"
ln -sfnT ~/.agent-context/tools/csync ~/.local/bin/csync
ln -sfnT ~/.agent-context/skills/handoff ~/.agents/skills/handoff
ln -sfnT ~/.agent-context/skills/handoff ~/.codex/skills/handoff

# 5. Optional: T3 Code remote access
t3 up --connect
```
