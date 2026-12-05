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
COLUMN_GAP = "  "
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")


@dataclass(frozen=True)
class Session:
    path: Path
    cwd: str
    name: str
    last_message: str
    sent_at: float


def plain(text):
    # Do not let saved prompt text, names or paths inject terminal escapes,
    # control the bidi display, or add another fzf row/field.
    return "".join(" " if ch.isspace() else ch for ch in text
                   if ch.isspace() or unicodedata.category(ch) not in {"Cc", "Cf", "Cs"}).strip()


def display_width(ch):
    if unicodedata.category(ch) in {"Mn", "Me"}:
        return 0
    return 2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1


def fit_cell(text, width):
    size = sum(map(display_width, text))
    if size <= width:
        return text + " " * (width - size)
    end, size = 0, 0
    for ch in text:
        step = display_width(ch)
        if size + step > width - 1:
            break
        size += step
        end += 1
    return text[:end] + "…" + " " * (width - size - 1)


def table_widths(columns):
    # Reserve the two margins, selection gutter, and scrollbar.
    usable = max(3, columns - 5 - 2 * len(COLUMN_GAP))
    clock = min(10, max(1, usable // 4))
    remaining = usable - clock
    name = min(24, max(min(14, remaining // 2), remaining * 2 // 5))
    return name, remaining - name, clock


def short_title(text):
    title = plain(ANSI.sub("", text[:512])) if isinstance(text, str) else ""
    return title[:159].rstrip() + "…" if len(title) > 160 else title


def message_preview(content):
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    if not isinstance(content, list):
        return ""
    image = False
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "image":
            image = True
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            for line in block["text"][:4096].splitlines():
                if preview := short_title(line):
                    return preview
    return "[Image]" if image else ""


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
            name = last_message = ""
            sent_at = 0
            for raw in lines:
                # Most lines are assistant replies or tool output. Never display either.
                if b'"session_info"' not in raw and not (b'"message"' in raw and b'"user"' in raw):
                    continue
                entry = read_object(raw)
                if entry.get("type") == "session_info":
                    name = short_title(entry.get("name"))
                elif entry.get("type") == "message" and isinstance(message := entry.get("message"), dict):
                    if message.get("role") == "user":
                        last_message = message_preview(message.get("content"))
                        sent_at = timestamp(message.get("timestamp")) or timestamp(entry.get("timestamp"))
            return Session(path, cwd, name or short_title(Path(cwd).name) or "/", last_message, sent_at)
    except OSError:
        return None


def list_sessions(root, current=None):
    sessions = []
    for path in root.glob("--*--/*.jsonl"):
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            continue
        if (session := session_info(path)) and (current is None or os.path.realpath(session.cwd) == current):
            sessions.append(session)
    return sorted(sessions, key=lambda session: (session.name.casefold(), -session.sent_at, str(session.path)))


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


def table_row(values, widths, *, style=False):
    cells = [fit_cell(text, width) for text, width in zip(values, widths)]
    if style:
        cells[0] = f"\x1b[1m{cells[0]}\x1b[0m"
        cells[2] = f"\x1b[2m{cells[2]}\x1b[0m"
    return COLUMN_GAP.join(cells)


def picker_rows(sessions, now, widths):
    for index, session in enumerate(sessions):
        ago = relative_age(session.sent_at, now) if session.sent_at else "—"
        row = table_row((session.name, session.last_message or "—", ago), widths, style=True)
        yield f"{index}\t{row}\0".encode("utf-8")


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

    try:
        columns = os.get_terminal_size(sys.stderr.fileno()).columns or 80
    except OSError:
        columns = 80
    widths = table_widths(columns)
    labels = table_row(("SESSION", "LAST SENT MESSAGE", "TIME"), widths)
    # Use a predictable picker: personal fzf options may include custom output or shell bindings.
    env = {k: v for k, v in os.environ.items() if k not in {"FZF_DEFAULT_OPTS", "FZF_DEFAULT_OPTS_FILE"}}
    try:
        result = subprocess.run(
            ["fzf", "--read0", "--print0", "--ansi", "--delimiter=\t", "--with-nth=2..", "--no-sort",
             "--layout=reverse", "--no-hscroll", "--margin=0,1", "--info=inline", "--ellipsis=…", "--pointer=▸",
             "--prompt=Find session › ", f"--header=Enter open  ·  Esc cancel\n{labels}"],
            input=b"".join(picker_rows(sessions, time.time(), widths)), stdout=subprocess.PIPE, env=env,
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
