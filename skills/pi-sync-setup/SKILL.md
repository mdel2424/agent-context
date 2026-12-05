---
name: pi-sync-setup
description: Set up or troubleshoot private Git-backed Pi session sync with psync, or move one recent Codex conversation to Pi with codex-to-pi.
---

Use `tools/psync` and `tools/codex-to-pi` in this repo. See [the Pi sessions guide](../../docs/pi-sessions.md) for setup and recovery.

- Session JSONL contains prompts, file contents, and tool output. Get explicit confirmation of the **separate private** GitHub repo and before creating it or uploading any sessions for the first time. Do not reuse the Codex sessions repo, upload to a public repo, sync the agent directory, or copy auth, config, or trust files.
- Install the two tools on `PATH`. Run `psync init OWNER/pi-sessions`, then `psync pull` before the first push. This links in place without deleting files. Review candidate transcripts before the first push.
- Use `psync codex` (Pi on the ChatGPT Codex provider), `psync resume` (search session names and last sent messages with `fzf`), or `psync pi` (Pi's configured defaults). `psync resume --cwd-only` limits the search; `--native` uses Pi's built-in picker (Tab for all projects). Close any unwrapped Pi writers before syncing; each session should be open on only one computer at a time. A failed background sync or terminal close can be recovered with `psync push` after the session stops.
- `codex-to-pi /path/to/rollout-….jsonl[.zst]` makes a bounded local excerpt; it does not modify the original. Pick the workspace with `--cwd` if the path has moved. Inspect it before continuing or sharing. Do not bulk-import or publish old sessions by default.
