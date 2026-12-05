"""Read-only local Pi session picker used by `psync resume`."""

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unicodedata

MAX_LINE = 1024 * 1024
CANCELLED = 1
UNAVAILABLE = 2


@dataclass(frozen=True)
class Session:
    path: Path
    cwd: str
    title: str
    activity: float


def plain(text):
    # Do not let saved prompt text, names or paths inject terminal escapes,
    # control the bidi display, or add another fzf row/field.
    return "".join(" " if ch.isspace() else ch for ch in text
                   if ch.isspace() or unicodedata.category(ch) not in {"Cc", "Cf", "Cs"}).strip()


def short_title(text):
    title = plain(text[:512]) if isinstance(text, str) else ""
    return title[:159].rstrip() + "…" if len(title) > 160 else title


def prompt_title(content):
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    if not isinstance(content, list):
        return ""
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            for line in block["text"][:4096].splitlines():
                if title := short_title(line):
                    return title
    return ""


def timestamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            seconds = value / 1000
            return seconds if math.isfinite(seconds) and seconds > 0 else 0
        except OverflowError:
            return 0
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return 0


def records(stream):
    while raw := stream.readline(MAX_LINE + 1):
        if len(raw) <= MAX_LINE:
            yield raw
        else:
            while raw and not raw.endswith(b"\n"):
                raw = stream.readline(MAX_LINE + 1)
            yield b""  # An oversized first line is not a valid header.


def read_object(raw):
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (ValueError, RecursionError):
        return {}


def session_info(path):
    try:
        with path.open("rb") as stream:
            lines = records(stream)
            header = read_object(next(lines, b""))
            cwd = header.get("cwd")
            if header.get("type") != "session" or not isinstance(cwd, str) or not cwd.startswith("/") or "\0" in cwd:
                return None
            name = prompt = ""
            activity = timestamp(header.get("timestamp"))
            for raw in lines:
                # Most lines are tool output or model metadata, which needn't be parsed.
                if b'"session_info"' not in raw and not (b'"message"' in raw and (b'"user"' in raw or b'"assistant"' in raw)):
                    continue
                entry = read_object(raw)
                kind = entry.get("type")
                if kind == "session_info":
                    name = short_title(entry.get("name"))
                    activity = max(activity, timestamp(entry.get("timestamp")))
                elif kind == "message" and isinstance(message := entry.get("message"), dict):
                    if message.get("role") == "user" and not prompt:
                        prompt = prompt_title(message.get("content"))
                    if message.get("role") in ("user", "assistant"):
                        activity = max(activity, timestamp(message.get("timestamp")) or timestamp(entry.get("timestamp")))
            return Session(path, cwd, name or prompt or "Untitled session", activity or os.fstat(stream.fileno()).st_mtime)
    except OSError:
        return None


def list_sessions(root, current=None):
    sessions = []
    for path in root.glob("--*--/*.jsonl"):
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            continue
        if (session := session_info(path)) and (current is None or os.path.realpath(session.cwd) == current):
            sessions.append(session)
    return sorted(sessions, key=lambda session: (-session.activity, str(session.path)))


def relative_age(activity, now):
    minutes = int(max(0, now - activity) // 60)
    if not minutes:
        return "just now"
    if minutes < 60:
        return f"{minutes}m ago"
    if minutes < 24 * 60:
        return f"{minutes // 60}h ago"
    if minutes < 30 * 24 * 60:
        return f"{minutes // (24 * 60)}d ago"
    return datetime.fromtimestamp(activity).strftime("%Y-%m-%d")


def picker_rows(sessions, now, *, multiline):
    home = str(Path.home())
    layout = "\n" if multiline else "    "
    for index, session in enumerate(sessions):
        cwd = "~" + session.cwd[len(home):] if session.cwd == home or session.cwd.startswith(home + "/") else session.cwd
        meta = f"{plain(cwd)}  ·  {relative_age(session.activity, now)}"
        yield f"{index}\t{session.title}{layout}\x1b[2m{meta}\x1b[0m\0".encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--cwd-only", action="store_true")
    args = parser.parse_args()
    current = os.path.realpath(os.getcwd()) if args.cwd_only else None
    sessions = list_sessions(args.root, current)
    if not sessions:
        print("psync: no Pi sessions found" + (" in this workspace." if current else "."), file=sys.stderr)
        return CANCELLED

    # Use a predictable picker: personal fzf options may include custom output or shell bindings.
    env = {k: v for k, v in os.environ.items() if k not in {"FZF_DEFAULT_OPTS", "FZF_DEFAULT_OPTS_FILE"}}
    try:
        version = subprocess.run(["fzf", "--version"], capture_output=True, env=env, check=True).stdout
        match = re.match(rb"(\d+)\.(\d+)", version)
        multiline = bool(match and tuple(map(int, match.groups())) >= (0, 53))
        result = subprocess.run(
            ["fzf", "--read0", "--print0", "--ansi", "--delimiter=\t", "--with-nth=2..", "--no-sort",
             "--layout=reverse", "--no-hscroll", "--margin=0,1", "--info=inline", "--ellipsis=…", "--pointer=▸",
             "--prompt=Find session › ", "--header=Enter open  ·  Esc cancel  ·  Search titles and workspaces"],
            input=b"".join(picker_rows(sessions, time.time(), multiline=multiline)), stdout=subprocess.PIPE, env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return UNAVAILABLE
    if result.returncode in (1, 130, -2):
        return CANCELLED
    if result.returncode != 0:
        return UNAVAILABLE
    match = re.match(rb"(0|[1-9][0-9]{0,9})\t", result.stdout)
    if not match or (index := int(match[1])) >= len(sessions):
        return UNAVAILABLE
    sys.stdout.buffer.write(os.fsencode(sessions[index].path))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(CANCELLED)
