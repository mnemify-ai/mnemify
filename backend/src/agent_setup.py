"""`mnemify connect-agent` — register the MCP server with the agents on this machine.

One command so the user never edits an agent config by hand:

* **Claude Code** — ``claude mcp add --scope user`` (its own CLI owns the file).
* **Codex** — ``codex mcp add`` when the CLI is on PATH; otherwise a
  ``[mcp_servers.mnemify]`` table appended to ``~/.codex/config.toml``.
* **Cursor** — an ``mcpServers.mnemify`` entry in ``~/.cursor/mcp.json``.
* **Antigravity** — an ``mcpServers.mnemify`` entry in ``~/.gemini/config/mcp_config.json``.

Files edited directly are backed up first (``<name>.mnemify-bak``) and left
alone when the entry is already there and identical. The registered command is
this install's own ``mnemify`` executable by absolute path: agents started from
a dock or launcher inherit a minimal PATH, so a bare ``mnemify`` or ``uv`` may
not resolve there.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from src import paths

SERVER_NAME = "mnemify"


def server_command() -> list[str]:
    """Absolute command line that starts the MCP server from this install."""
    bin_dir = Path(sys.executable).parent
    for name in ("mnemify", "mnemify.exe"):
        exe = bin_dir / name
        if exe.is_file():
            return [str(exe), "mcp"]
    raise RuntimeError(
        f"no `mnemify` executable next to {sys.executable} — run setup again (sh setup.sh)"
    )


def server_env() -> dict[str, str]:
    """A custom data home has to reach the agent-launched server too."""
    home = os.environ.get(paths.HOME_ENV)
    return {paths.HOME_ENV: home} if home else {}


def _say(msg: str) -> None:
    print(msg, flush=True)


def _backup(path: Path) -> None:
    if path.is_file():
        shutil.copy2(path, path.with_name(path.name + ".mnemify-bak"))


def _run(cmd: list[str], dry_run: bool) -> bool:
    if dry_run:
        _say("  would run: " + " ".join(cmd))
        return True
    r = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if r.returncode != 0:
        _say(f"  failed: {(r.stderr or r.stdout).strip()[:300]}")
        return False
    return True


def connect_claude(dry_run: bool) -> bool | None:
    exe = shutil.which("claude")
    if not exe:
        return None
    cmd, env = server_command(), server_env()
    if not dry_run:
        # Re-running must repoint a registration left by an older install.
        subprocess.run(
            [exe, "mcp", "remove", "--scope", "user", SERVER_NAME],
            capture_output=True, text=True, check=False,
        )
    add = [exe, "mcp", "add", "--scope", "user", SERVER_NAME]
    for k, v in env.items():
        add += ["-e", f"{k}={v}"]
    return _run([*add, "--", *cmd], dry_run)


def _toml_string(s: str) -> str:
    return json.dumps(s)  # a JSON string is a valid TOML basic string


def codex_block() -> str:
    cmd, env = server_command(), server_env()
    lines = [
        f"[mcp_servers.{SERVER_NAME}]",
        f"command = {_toml_string(cmd[0])}",
        "args = [" + ", ".join(_toml_string(a) for a in cmd[1:]) + "]",
    ]
    if env:
        lines.append(
            "env = { " + ", ".join(f"{_toml_string(k)} = {_toml_string(v)}" for k, v in env.items()) + " }"
        )
    return "\n".join(lines) + "\n"


def connect_codex(dry_run: bool) -> bool | None:
    exe = shutil.which("codex")
    cfg = Path.home() / ".codex" / "config.toml"
    if exe:
        cmd, env = server_command(), server_env()
        if not dry_run:
            subprocess.run([exe, "mcp", "remove", SERVER_NAME], capture_output=True, text=True, check=False)
        add = [exe, "mcp", "add", SERVER_NAME]
        for k, v in env.items():
            add += ["--env", f"{k}={v}"]
        return _run([*add, "--", *cmd], dry_run)
    if not cfg.parent.is_dir():
        return None
    existing = cfg.read_text(encoding="utf-8") if cfg.is_file() else ""
    if f"[mcp_servers.{SERVER_NAME}]" in existing:
        # No TOML writer in the standard library, and rewriting someone's
        # config by regex is how files get eaten: leave an existing table be.
        _say(f"  {cfg} already has [mcp_servers.{SERVER_NAME}] — left as is")
        return True
    if dry_run:
        _say(f"  would append to {cfg}:\n" + "".join(f"    {ln}\n" for ln in codex_block().splitlines()))
        return True
    _backup(cfg)
    sep = "" if not existing or existing.endswith("\n\n") else ("\n" if existing.endswith("\n") else "\n\n")
    cfg.write_text(existing + sep + codex_block(), encoding="utf-8")
    return True


def _connect_json_mcp(cfg: Path, dry_run: bool) -> bool:
    """Merge ``mcpServers.mnemify`` into a JSON MCP config file, backing up first."""
    cmd, env = server_command(), server_env()
    entry: dict = {"command": cmd[0], "args": cmd[1:]}
    if env:
        entry["env"] = env
    data: dict = {}
    if cfg.is_file():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8") or "{}")
        except ValueError:
            _say(f"  {cfg} is not valid JSON — not touching it")
            return False
    servers = data.setdefault("mcpServers", {})
    if servers.get(SERVER_NAME) == entry:
        return True
    if dry_run:
        _say(f"  would set mcpServers.{SERVER_NAME} in {cfg}")
        return True
    cfg.parent.mkdir(parents=True, exist_ok=True)
    _backup(cfg)
    servers[SERVER_NAME] = entry
    cfg.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return True


def connect_cursor(dry_run: bool) -> bool | None:
    root = Path.home() / ".cursor"
    if not root.is_dir():
        return None
    return _connect_json_mcp(root / "mcp.json", dry_run)


def connect_antigravity(dry_run: bool) -> bool | None:
    gemini = Path.home() / ".gemini"
    cfg = gemini / "config" / "mcp_config.json"
    if not (gemini / "antigravity").is_dir() and not cfg.is_file():
        return None
    return _connect_json_mcp(cfg, dry_run)


AGENTS = {
    "claude": ("Claude Code", connect_claude),
    "codex": ("Codex", connect_codex),
    "cursor": ("Cursor", connect_cursor),
    "antigravity": ("Antigravity", connect_antigravity),
}


def connect(which: str = "all", *, dry_run: bool = False) -> int:
    """Register with one agent or every agent found. Returns a process exit
    code: 0 when at least one registration succeeded and none failed."""
    names = list(AGENTS) if which == "all" else [which]
    ok = failed = 0
    for name in names:
        label, fn = AGENTS[name]
        _say(f"{label}:")
        result = fn(dry_run)
        if result is None:
            _say("  not found on this computer — skipped")
        elif result:
            _say("  would be registered" if dry_run else "  registered")
            ok += 1
        else:
            failed += 1
    if not ok and not failed:
        _say("\nNo supported agent found. Any MCP client can run this command over stdio:")
        _say("  " + " ".join(server_command()))
        return 1
    if ok and not dry_run:
        _say("\nRestart the agent, then ask it: \"map my notes with Mnemify\".")
    return 1 if failed else 0
