# Private Pi session sync

`psync resume` searches synced Pi sessions by name and last sent message. Pi resumes in the recorded workspace; use matching project paths on both devices or fork into the new workspace. Git for your source code stays separate.

## Set up each machine

1. Install Pi and sign in separately on each machine. Install `gh`, authenticate with `gh auth login`, and run `gh auth setup-git` for GitHub HTTPS Git credentials. Use Git and Python 3 on Linux/macOS.
2. Create or choose a **separate private GitHub repository**, initially empty (no README). Do not reuse `codex-sessions`. Example after reviewing the privacy implications: `gh repo create OWNER/pi-sessions --private`.
3. From this checkout, link the commands and configure the existing repo. `init` verifies visibility and does not upload.

   ```sh
   mkdir -p ~/.local/bin
   ln -s ~/.agent-context/tools/psync ~/.local/bin/psync
   ln -s ~/.agent-context/tools/codex-to-pi ~/.local/bin/codex-to-pi
   psync init OWNER/pi-sessions
   psync pull
   ```

4. Review your local transcripts before opting into upload with `psync push` or starting the auto-sync workflow. Full transcripts include any sensitive data seen during the session. Keep the repo private, scope who can read it, and do not sync auth, quota caches, settings, or trust files. Make sure you want existing sessions uploaded as well as new ones.

## Day to day

- `psync codex` pulls when possible, opens Pi with ChatGPT Codex models scoped, and pushes after the last wrapped terminal exits. `psync resume` uses the same sync workflow; `psync pi` uses Pi's normal model defaults. None launches the old Codex CLI. Until you link a private remote, Pi saves sessions locally and nothing is pushed.
- With `fzf` installed, `psync resume` lists all projects in fixed-width columns: session name (or the workspace basename), last user message, and time sent. It sorts by name, newest first within the same name. Search by name or message preview, press Enter to open, or Esc to leave without launching Pi or pushing. Use `--cwd-only` for this workspace or `--native` for Pi's built-in picker (Tab for all projects, including rename/delete controls). Without `fzf`, Pi's picker remains the fallback.
- `psync status` reports local Git state. `psync pull` fetches and fast-forwards only; `psync pull --stash` first saves tracked and untracked transcript changes to Git's local stash (inspect it with `git stash list` inside the sessions repo). `psync push` saves new/updated native transcripts locally before fetching and pushing. Remote privacy is verified before network Git operations. No force-push.
- Use the default workspace-grouped storage under `~/.pi/agent/sessions` (or the same layout below `PI_CODING_AGENT_DIR`). Changes in custom `sessionDir` locations or plain Pi writers are not coordinated. Close unwrapped Pi sessions before syncing; don't edit the same session on two machines at once.
- If your terminal sends a hangup, `psync` waits for Pi to exit and attempts to push; see the session repo's `.git/psync-terminal-close.log`. After a machine shutdown, network failure, or push race, run `psync push` when online and Pi is closed. Concurrent changes to the same session stop sync instead of auto-merging transcript lines. Both commits remain accessible in Git. A local picker deletion isn't staged by `psync`; restore the file (`git restore -- <path>` inside the sessions repo) if its absence blocks a pull/rebase. For intentional history deletion, a normal Git deletion does not remove old copies from history.
- Files over 95 MiB are not pushed. Keep large sessions local or archive them **outside** the sync directory. Never truncate a live transcript to make it fit.

## Take an old Codex thread with you

```sh
s=$(codex-to-pi ~/.codex/sessions/path/to/rollout-….jsonl.zst --cwd "$PWD")
pi --session "$s"
```

Pass an actual rollout path; `zstd` is needed only for `.zst` files. Omit `--cwd` to use the original project's path. `--name` sets a picker label. Import is explicit and local, and never edits Codex files. It keeps a bounded recent excerpt of visible chat, not reasoning, tool replay, attachments, branches, or an exact copy of Codex's state. Review before prompting or syncing. Use `cresume` to see the original when the excerpt is insufficient.
