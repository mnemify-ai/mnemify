#!/usr/bin/env python3
"""Export Claude Code project memories and cleaned session transcripts to Markdown.

Produces a folder tree ready for Mnemify's existing ``localfiles`` connector::

    <out>/
      <project>/
        memory/
          <memory-note>.md
        sessions/
          2026-12-06_<slug>_<shortid>.md

Why deterministic filtering first:
A raw Claude Code ``.jsonl`` session is ~95-99% harness telemetry, full system
prompts, tool schemas, tool results, and thinking blocks. This script keeps only
substantive human prompts, assistant text responses, and ``memory/*.md`` files
(skipping the ``MEMORY.md`` index) at zero LLM token cost, and sets each output
file's mtime to the real session timestamp so Mnemify's Timeline scrubber works.

Examples:
    # Dry-run scan across ~/.claude/projects (writes nothing)
    python scripts/export_claude_memory.py --stats-only

    # Export specific projects into a staging folder for Mnemify's localfiles source
    python scripts/export_claude_memory.py --out ./claude-export --projects mnemify

    # Convert a single .jsonl file to stdout or a folder
    python scripts/export_claude_memory.py --file path/to/session.jsonl --out ./one-session
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

# ── Filtering & formatting constants ─────────────────────────────────

# Tag blocks injected by Claude Code harness that aren't user prose.
_STRIP_XML_TAGS = re.compile(
    r"<(?P<tag>system-reminder|command-message|command-name|command-args|"
    r"local-command-stdout|local-command-caveat|task-notification|"
    r"antml_thinking|thinking)\b[^>]*>.*?</(?P=tag)>",
    re.DOTALL | re.IGNORECASE,
)

# High-confidence secret patterns redacted before writing markdown.
_SECRET_PATTERNS = [
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{24,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{16,}\b"),
    re.compile(r"\bATATT3x[A-Za-z0-9_\-=]{20,}\b"),
    re.compile(r"\bntn_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsecret_[A-Za-z0-9]{20,}\b"),
]

# Temp-dir markers used to skip headless/automated `claude -p` runs (including Mnemify's own).
_TEMP_PATH_MARKERS = (
    "/tmp/",
    "/private/tmp/",
    "/var/folders/",
    "\\appdata\\local\\temp\\",
    "\\temp\\",
    "-appdata-local-temp-",
    "-private-tmp-",
    "-var-folders-",
)

_FENCED_BLOCK = re.compile(r"(```[^\n]*\n)(.*?)(\n```)", re.DOTALL)
_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_YAML_KEY = re.compile(r"^\s*([A-Za-z0-9_\-]+)\s*:\s*(.+?)\s*$", re.MULTILINE)
_NON_SLUG = re.compile(r"[^a-z0-9]+")


# ── Data structures ──────────────────────────────────────────────────


@dataclass
class Turn:
    role: str  # "user" | "assistant"
    text: str
    timestamp: str | None = None


@dataclass
class ParsedSession:
    path: Path
    session_id: str
    cwd: str | None = None
    git_branch: str | None = None
    first_ts: str | None = None
    last_ts: str | None = None
    turns: list[Turn] = field(default_factory=list)
    raw_bytes: int = 0

    @property
    def human_turns(self) -> int:
        return sum(1 for t in self.turns if t.role == "user")

    @property
    def text_chars(self) -> int:
        return sum(len(t.text) for t in self.turns)

    @property
    def title(self) -> str:
        for t in self.turns:
            if t.role == "user" and t.text.strip():
                first_line = next(
                    (ln.strip() for ln in t.text.splitlines() if ln.strip()), ""
                )
                first_line = re.sub(r"^[#>*`\-\s]+", "", first_line).strip()
                if first_line:
                    return (
                        first_line[:77].rstrip() + "..."
                        if len(first_line) > 80
                        else first_line
                    )
        return f"Claude session {self.session_id[:8]}"


# ── Helpers ──────────────────────────────────────────────────────────


def _is_temp_path(value: str | None) -> bool:
    if not value:
        return False
    low = value.lower()
    return any(marker in low for marker in _TEMP_PATH_MARKERS)


def _redact_secrets(text: str) -> str:
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text


def _trim_code_blocks(text: str, max_lines: int) -> str:
    if max_lines <= 0:
        return text

    def _repl(match: re.Match[str]) -> str:
        fence_open, body, fence_close = match.group(1), match.group(2), match.group(3)
        lines = body.splitlines()
        if len(lines) <= max_lines:
            return match.group(0)
        head = max(4, max_lines // 2)
        omitted = len(lines) - head
        kept = "\n".join(lines[:head])
        return f"{fence_open}{kept}\n... [{omitted} lines omitted]{fence_close}"

    return _FENCED_BLOCK.sub(_repl, text)


def _clean_text(text: str, *, max_code_lines: int) -> str:
    text = _STRIP_XML_TAGS.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _trim_code_blocks(text, max_code_lines)
    text = _redact_secrets(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                t = block.get("text")
                if isinstance(t, str) and t.strip():
                    parts.append(t)
        return "\n\n".join(parts)
    return ""


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _slugify(text: str, max_len: int = 48) -> str:
    slug = _NON_SLUG.sub("-", text.lower()).strip("-")
    if not slug:
        return "session"
    return slug[:max_len].rstrip("-") or "session"


def _yaml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


_GENERIC_DIR_NAMES = {"backend", "frontend", "web", "app", "api", "src", "server", "client"}


def _project_label(project_dir_name: str, sample_cwd: str | None) -> str:
    """Human-readable folder name for Mnemify's container clustering."""
    if sample_cwd:
        # Handle both Windows and POSIX paths cleanly on any OS.
        parts = [p for p in re.split(r"[\\/]+", sample_cwd.strip()) if p]
        if parts:
            name = parts[-1]
            if name.lower() in _GENERIC_DIR_NAMES and len(parts) >= 2:
                name = f"{parts[-2]}-{name}"
            safe = re.sub(r'[<>:"/\\|?*]+', "_", name).strip(". ")
            if safe:
                return safe
    # Fallback for memory-only projects (no .jsonl with cwd): trim common path prefixes.
    trimmed = re.sub(
        r"^(?:[A-Za-z]--)?(?:Users|home)-[^-]+-(?:Documents-|Desktop-|Downloads-|Projects-|Code-|dev-|repos-|custom-)+",
        "",
        project_dir_name,
        flags=re.IGNORECASE,
    )
    safe = re.sub(r'[<>:"/\\|?*]+', "_", trimmed or project_dir_name).strip(". -")
    return safe or "claude-project"


# ── Session parser ───────────────────────────────────────────────────


def parse_session(jsonl_path: Path, *, max_code_lines: int = 25) -> ParsedSession:
    session = ParsedSession(
        path=jsonl_path,
        session_id=jsonl_path.stem,
        raw_bytes=jsonl_path.stat().st_size,
    )

    with jsonl_path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                rec = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue

            rec_type = rec.get("type")
            if rec_type not in ("user", "assistant"):
                continue
            if rec.get("isSidechain") is True or rec.get("isMeta") is True:
                continue

            if not session.cwd and isinstance(rec.get("cwd"), str):
                session.cwd = rec["cwd"]
            if not session.git_branch and isinstance(rec.get("gitBranch"), str):
                branch = rec["gitBranch"].strip()
                if branch and branch != "HEAD":
                    session.git_branch = branch
            if isinstance(rec.get("sessionId"), str) and rec["sessionId"]:
                session.session_id = rec["sessionId"]

            ts = rec.get("timestamp") if isinstance(rec.get("timestamp"), str) else None
            if ts:
                if session.first_ts is None:
                    session.first_ts = ts
                session.last_ts = ts

            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue

            if rec_type == "user":
                origin = rec.get("origin")
                if isinstance(origin, dict):
                    kind = origin.get("kind")
                    if kind is not None and kind != "human":
                        continue
                raw_text = _extract_content_text(msg.get("content"))
            else:
                raw_text = _extract_content_text(msg.get("content"))

            cleaned = _clean_text(raw_text, max_code_lines=max_code_lines)
            if not cleaned:
                continue

            # Merge consecutive turns from the same role (common when Claude emits
            # text before a tool call and more text after the tool call).
            if session.turns and session.turns[-1].role == rec_type:
                if cleaned != session.turns[-1].text:
                    session.turns[-1].text += "\n\n" + cleaned
                    if ts:
                        session.turns[-1].timestamp = ts
            else:
                session.turns.append(Turn(role=rec_type, text=cleaned, timestamp=ts))

    return session


def render_session_markdown(session: ParsedSession, project_name: str) -> str:
    title = session.title
    fm_lines = [
        "---",
        f"title: {_yaml_quote(title)}",
        "source: claude-code",
        f"project: {_yaml_quote(project_name)}",
        f"session_id: {_yaml_quote(session.session_id)}",
    ]
    if session.cwd:
        fm_lines.append(f"cwd: {_yaml_quote(session.cwd)}")
    if session.git_branch:
        fm_lines.append(f"git_branch: {_yaml_quote(session.git_branch)}")
    if session.first_ts:
        fm_lines.append(f"created_at: {_yaml_quote(session.first_ts)}")
    if session.last_ts:
        fm_lines.append(f"updated_at: {_yaml_quote(session.last_ts)}")
    fm_lines.append(f"turns: {session.human_turns}")
    fm_lines.append("---")

    body_lines = [f"# {title}", ""]
    for turn in session.turns:
        heading = "## User" if turn.role == "user" else "## Claude"
        body_lines.append(heading)
        body_lines.append("")
        body_lines.append(turn.text)
        body_lines.append("")

    return "\n".join(fm_lines) + "\n\n" + "\n".join(body_lines).rstrip() + "\n"


def prepare_memory_markdown(path: Path) -> str:
    """Read a Claude memory .md file and ensure a frontmatter ``title:`` exists."""
    text = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    text = _redact_secrets(text)
    fm = _FRONTMATTER.match(text)
    if fm:
        keys = {m.group(1).lower(): m.group(2).strip().strip("\"'") for m in _YAML_KEY.finditer(fm.group(1))}
        if "title" not in keys:
            title = keys.get("name") or path.stem.replace("-", " ").replace("_", " ").strip()
            new_fm = fm.group(1).rstrip() + f"\ntitle: {_yaml_quote(title)}"
            return f"---\n{new_fm}\n---\n{text[fm.end():]}"
    return text


def _apply_mtime(path: Path, ts_iso: str | None, fallback_path: Path | None = None) -> None:
    dt = _parse_iso(ts_iso)
    if dt is not None:
        epoch = dt.timestamp()
        os.utime(path, (epoch, epoch))
    elif fallback_path is not None:
        st = fallback_path.stat()
        os.utime(path, (st.st_atime, st.st_mtime))


# ── Discovery & export ───────────────────────────────────────────────


def _iter_project_dirs(claude_projects_dir: Path) -> Iterable[Path]:
    if not claude_projects_dir.is_dir():
        return
    for entry in sorted(claude_projects_dir.iterdir()):
        if entry.is_dir():
            yield entry


def _unique_folder_name(base: str, used: set[str], fallback_suffix: str) -> str:
    candidate = base
    if candidate.lower() not in used:
        used.add(candidate.lower())
        return candidate
    suffix = _slugify(fallback_suffix, max_len=16)
    candidate = f"{base}_{suffix}"
    n = 2
    while candidate.lower() in used:
        candidate = f"{base}_{suffix}_{n}"
        n += 1
    used.add(candidate.lower())
    return candidate


def export_single_file(args: argparse.Namespace) -> int:
    src = Path(args.file).expanduser().resolve()
    if not src.is_file():
        print(f"Error: file not found: {src}", file=sys.stderr)
        return 1

    session = parse_session(src, max_code_lines=args.max_code_block_lines)
    project_name = _project_label(src.parent.name, session.cwd)
    kept = (
        session.human_turns >= args.min_human_turns
        and session.text_chars >= args.min_chars
    )

    print(
        f"File: {src.name} | raw={session.raw_bytes:,} B -> clean={session.text_chars:,} chars "
        f"| human_turns={session.human_turns} | kept={kept}"
    )
    if not kept and not args.force:
        print(
            "Skipped (below threshold — pass --force or lower --min-chars / --min-human-turns to export anyway)."
        )
        return 0

    md = render_session_markdown(session, project_name)
    if args.stats_only:
        return 0

    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    dt = _parse_iso(session.first_ts) or datetime.fromtimestamp(
        src.stat().st_mtime, tz=timezone.utc
    )
    out_name = f"{dt.strftime('%Y-%m-%d')}_{_slugify(session.title)}_{session.session_id[:8]}.md"
    out_path = out_dir / out_name
    out_path.write_text(md, encoding="utf-8")
    _apply_mtime(out_path, session.last_ts, fallback_path=src)
    print(f"Wrote: {out_path}")
    return 0


def export_projects(args: argparse.Namespace) -> int:
    claude_dir = Path(args.claude_dir).expanduser().resolve()
    if not claude_dir.is_dir():
        print(f"Error: Claude projects directory not found: {claude_dir}", file=sys.stderr)
        return 1

    project_filters = [p.lower() for p in (args.projects or [])]
    out_root = None if args.stats_only else Path(args.out).expanduser().resolve()
    used_names: set[str] = set()

    total_projects = 0
    total_memories = 0
    total_sessions_seen = 0
    total_sessions_kept = 0
    total_raw_bytes = 0
    total_clean_chars = 0
    discovered_labels: list[str] = []

    print(f"Scanning: {claude_dir}\n")

    for proj_dir in _iter_project_dirs(claude_dir):
        if _is_temp_path(proj_dir.name):
            continue

        # Top-level .jsonl files only (skips subagents/ and tool-results/).
        jsonl_files = sorted(
            (p for p in proj_dir.iterdir() if p.is_file() and p.suffix == ".jsonl"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        mem_dir = proj_dir / "memory"
        mem_files = (
            sorted(
                p
                for p in mem_dir.glob("*.md")
                if p.is_file() and p.name.lower() != "memory.md"
            )
            if mem_dir.is_dir()
            else []
        )

        if not jsonl_files and not mem_files:
            continue

        parsed_sessions: list[ParsedSession] = []
        sample_cwd: str | None = None
        proj_raw_bytes = 0
        for jf in jsonl_files:
            s = parse_session(jf, max_code_lines=args.max_code_block_lines)
            proj_raw_bytes += s.raw_bytes
            if sample_cwd is None and s.cwd:
                sample_cwd = s.cwd
            if _is_temp_path(s.cwd):
                continue
            if s.human_turns >= args.min_human_turns and s.text_chars >= args.min_chars:
                parsed_sessions.append(s)

        if _is_temp_path(sample_cwd):
            continue

        base_label = _project_label(proj_dir.name, sample_cwd)
        discovered_labels.append(f"{base_label} ({proj_dir.name})")

        if project_filters and not any(
            flt in base_label.lower() or flt in proj_dir.name.lower()
            for flt in project_filters
        ):
            continue

        if args.max_sessions_per_project > 0:
            kept_sessions = parsed_sessions[: args.max_sessions_per_project]
        else:
            kept_sessions = parsed_sessions

        if not kept_sessions and not mem_files and not args.stats_only:
            continue

        folder_name = _unique_folder_name(base_label, used_names, proj_dir.name)
        proj_clean_chars = sum(s.text_chars for s in kept_sessions)

        total_projects += 1
        total_memories += len(mem_files)
        total_sessions_seen += len(jsonl_files)
        total_sessions_kept += len(kept_sessions)
        total_raw_bytes += proj_raw_bytes
        total_clean_chars += proj_clean_chars

        print(
            f"- {folder_name:<30} memories={len(mem_files):<3} "
            f"sessions={len(kept_sessions)}/{len(jsonl_files):<4} "
            f"raw={proj_raw_bytes / 1024 / 1024:6.2f} MB -> clean={proj_clean_chars / 1024:6.1f} KB "
            f"[{proj_dir.name}]"
        )

        if out_root is None:
            continue

        proj_out = out_root / folder_name
        if mem_files:
            mem_out = proj_out / "memory"
            mem_out.mkdir(parents=True, exist_ok=True)
            for mf in mem_files:
                dest = mem_out / mf.name
                dest.write_text(prepare_memory_markdown(mf), encoding="utf-8")
                _apply_mtime(dest, None, fallback_path=mf)

        if kept_sessions:
            sess_out = proj_out / "sessions"
            sess_out.mkdir(parents=True, exist_ok=True)
            for s in kept_sessions:
                dt = _parse_iso(s.first_ts) or datetime.fromtimestamp(
                    s.path.stat().st_mtime, tz=timezone.utc
                )
                fname = f"{dt.strftime('%Y-%m-%d')}_{_slugify(s.title)}_{s.session_id[:8]}.md"
                dest = sess_out / fname
                dest.write_text(render_session_markdown(s, folder_name), encoding="utf-8")
                _apply_mtime(dest, s.last_ts, fallback_path=s.path)

    if total_projects == 0 and discovered_labels:
        print("No projects matched your filter. Available projects found:")
        for lbl in discovered_labels:
            print(f"  - {lbl}")

    print(
        f"\nSummary: {total_projects} projects | {total_memories} memory notes | "
        f"{total_sessions_kept}/{total_sessions_seen} sessions kept | "
        f"raw={total_raw_bytes / 1024 / 1024:.2f} MB -> clean={total_clean_chars / 1024:.1f} KB"
    )
    if out_root is not None:
        print(f"Exported to: {out_root}")
        print("Next: connect that folder via Mnemify's Local Files source, then Harvest -> Compile.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Export Claude Code memories and cleaned session transcripts to Markdown for Mnemify."
    )
    p.add_argument(
        "--claude-dir",
        default=str(Path.home() / ".claude" / "projects"),
        help="Path to Claude Code projects directory (default: ~/.claude/projects).",
    )
    p.add_argument(
        "--file",
        help="Convert a single .jsonl session file instead of scanning --claude-dir.",
    )
    p.add_argument(
        "--out",
        default="./claude-export",
        help="Output folder for generated Markdown files (default: ./claude-export).",
    )
    p.add_argument(
        "--projects",
        nargs="+",
        help="Only include projects whose name matches one of these substrings (case-insensitive).",
    )
    p.add_argument(
        "--max-sessions-per-project",
        type=int,
        default=30,
        help="Keep at most N newest substantive sessions per project (0 = unlimited, default: 30).",
    )
    p.add_argument(
        "--min-human-turns",
        type=int,
        default=1,
        help="Minimum human turns required to keep a session (default: 1).",
    )
    p.add_argument(
        "--min-chars",
        type=int,
        default=400,
        help="Minimum cleaned conversation characters required to keep a session (default: 400).",
    )
    p.add_argument(
        "--max-code-block-lines",
        type=int,
        default=25,
        help="Trim fenced code blocks longer than N lines (0 = keep full, default: 25).",
    )
    p.add_argument(
        "--stats-only",
        action="store_true",
        help="Dry run: print per-project stats without writing any files.",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="With --file, export even if below --min-chars / --min-human-turns.",
    )
    return p


def main() -> int:
    args = build_parser().parse_args()
    if args.file:
        return export_single_file(args)
    return export_projects(args)


if __name__ == "__main__":
    raise SystemExit(main())
