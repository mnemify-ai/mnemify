"""`mnemify mcp` — the stdio MCP server an AI agent uses to build and query the map.

The agent (Claude Code, Codex, Cursor …) is the only thing that can reach the
user's *other* connectors — Notion, Confluence, Drive — so the design is:

* files on this computer (an Obsidian vault, any folder, Claude Code's memory)
  are linked directly and read by the ordinary harvester;
* anything the agent read through another connector is handed over with
  ``add_documents``, written as Markdown into ``paths.inbox_dir()``, and that
  folder is itself a linked ``localfiles`` root — so there is one harvest path,
  no second ingestion pipeline, and no tokens for Mnemify to hold;
* ``build_map`` runs harvest → compile on the local Mnemify server (started on
  demand) in a background thread, because a compile outlives any tool-call
  timeout. ``status`` reports progress and can long-poll;
* ``search_memory`` / ``map_overview`` read the compiled map, so the agent can
  answer from it with sources.

Writes go through the server's HTTP API (the same routes the web wizards use);
reads of the compiled artifacts happen in-process. Nothing may be printed to
stdout here — stdout is the MCP transport.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from src import paths

logger = logging.getLogger(__name__)

CLIENT_HEADER = {"X-Mnemify-Client": "mcp"}
DEFAULT_PORT = 8783
SUPPORTED_EXTENSIONS = (".md", ".txt", ".pdf")
#: One add_documents call. The text passes through the agent's context on the
#: way here, so batches are small by nature; this only bounds a runaway call.
MAX_DOCUMENTS_PER_CALL = 50
MAX_DOCUMENT_CHARS = 400_000

LOCAL_EMBEDDINGS_CONSENT = (
    "No OpenAI key is saved in Mnemify, so grouping notes into regions needs a "
    "small embedding model on this computer: a one-time ~67 MB download, runs "
    "locally, English-only, regions group a little more coarsely. Ask the user; "
    "on a yes call build_map again with allow_local_embeddings=true. Otherwise "
    "they can add an OpenAI key in the app (Settings → AI & Models), or you can "
    "pass engine='local' for a keyless first look with heuristic region names."
)


class ToolFailure(RuntimeError):
    """A failure the agent should read and relay (bad path, refused compile …)."""


# ─── sources on this computer ───────────────────────────────────────


def _obsidian_registry_files() -> list[Path]:
    home = Path.home()
    out = [
        home / "Library/Application Support/obsidian/obsidian.json",  # macOS
        Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "obsidian/obsidian.json",
        home / ".var/app/md.obsidian.Obsidian/config/obsidian/obsidian.json",  # Flatpak
        home / "snap/obsidian/current/.config/obsidian/obsidian.json",  # Snap
    ]
    if os.environ.get("APPDATA"):
        out.append(Path(os.environ["APPDATA"]) / "obsidian/obsidian.json")
    return out


def _count_files(root: Path, exts: tuple[str, ...], cap: int = 20000) -> int:
    n = 0
    for _dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d != "node_modules"]
        n += sum(1 for f in filenames if f.lower().endswith(exts) and not f.startswith("."))
        if n >= cap:
            break
    return n


def find_obsidian_vaults() -> list[dict[str, Any]]:
    """Vaults the Obsidian app itself lists in its registry file, most recently
    opened first."""
    seen: dict[str, dict[str, Any]] = {}
    for reg in _obsidian_registry_files():
        try:
            data = json.loads(reg.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for v in (data.get("vaults") or {}).values():
            if not isinstance(v, dict):
                continue
            p = Path(str(v.get("path", ""))).expanduser()
            if p.is_dir() and str(p) not in seen:
                seen[str(p)] = {
                    "path": str(p),
                    "notes": _count_files(p, (".md",)),
                    "last_opened_ms": v.get("ts") or 0,
                }
    vaults = sorted(seen.values(), key=lambda v: -v["last_opened_ms"])
    return [{"path": v["path"], "notes": v["notes"]} for v in vaults]


def claude_memory_scope() -> tuple[Path, list[str], int]:
    """``(root, scope, file_count)`` for Claude Code's per-project memory,
    ``~/.claude/projects/<project>/memory/``. The session transcripts beside
    it are ``.jsonl`` — never in scope, and not a format the harvester reads."""
    root = Path.home() / ".claude" / "projects"
    scope: list[str] = []
    total = 0
    if root.is_dir():
        for proj in sorted(root.iterdir()):
            mem = proj / "memory"
            if mem.is_dir():
                n = _count_files(mem, SUPPORTED_EXTENSIONS)
                if n:
                    scope.append(f"{proj.name}/memory")
                    total += n
    return root, scope, total


# ─── inbox: documents the agent hands over ──────────────────────────


_SLUG_STRIP = re.compile(r"[^a-z0-9]+")


def _slug(text: str, fallback: str = "untitled", max_len: int = 60) -> str:
    s = _SLUG_STRIP.sub("-", (text or "").lower()).strip("-")[:max_len].strip("-")
    return s or fallback


def _yaml_scalar(value: str) -> str:
    """A one-line, always-quoted YAML string."""
    return json.dumps(" ".join(str(value).split()), ensure_ascii=False)


def write_inbox_document(doc: dict[str, Any]) -> Path:
    """Write one handed-over document as Markdown under ``paths.inbox_dir()``.

    The file name is derived from the origin (``url`` when given, else the
    title), so sending the same page again overwrites it instead of piling up
    a duplicate — re-syncing is just calling ``add_documents`` again.
    """
    from src.utils.hashing import short_hash

    title = str(doc.get("title") or "").strip()
    content = str(doc.get("content") or "")
    if not title:
        raise ToolFailure("every document needs a title")
    if not content.strip():
        raise ToolFailure(f"document {title!r} has no content")
    if len(content) > MAX_DOCUMENT_CHARS:
        raise ToolFailure(
            f"document {title!r} is {len(content)} characters; the limit is {MAX_DOCUMENT_CHARS}"
        )
    source = _slug(str(doc.get("source") or "agent"), fallback="agent", max_len=30)
    url = str(doc.get("url") or "").strip()
    identity = url or title
    folder = paths.inbox_dir() / source
    folder.mkdir(parents=True, exist_ok=True)
    if url:
        # Keep legacy paths (and hence localfiles document IDs) on re-import.
        path = folder / f"page-{short_hash(url, 32)}.md"
        if not path.exists():
            for old in folder.glob(f"*-{short_hash(url, 8)}.md"):
                if inbox_origin(old.resolve().as_uri()).get("source_url") == url:
                    path = old
                    break
    else:
        path = folder / f"{_slug(title)}-{short_hash(identity, 8)}.md"

    lines = ["---", f"title: {_yaml_scalar(title)}", f"source: {_yaml_scalar(source)}"]
    if url:
        lines.append(f"source_url: {_yaml_scalar(url)}")
    lines += ["---", ""]
    if url:
        # Kept in the body too: the body is what gets chunked and cited, so the
        # link back to the original page survives into every excerpt's document.
        lines += [f"Source: {url}", ""]
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text("\n".join(lines) + content.strip() + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


_FRONTMATTER_LINE = re.compile(r'^(source|source_url):\s*(".*")\s*$')


def inbox_origin(file_url: str | None) -> dict[str, str]:
    """``{"source", "source_url"}`` for a document that came in through
    ``add_documents``, read back from its frontmatter; ``{}`` for anything
    else. Lets search results cite the original page, not the inbox copy."""
    if not file_url or not file_url.startswith("file:"):
        return {}
    from urllib.parse import urlparse

    try:
        parsed = urlparse(file_url)
        raw_path = (
            f"//{parsed.netloc}{parsed.path}"
            if parsed.netloc and parsed.netloc.lower() != "localhost"
            else parsed.path
        )
        path = Path(urllib.request.url2pathname(raw_path)).resolve()
        path.relative_to(paths.inbox_dir().resolve())
        head = path.read_text(encoding="utf-8")[:2000].splitlines()
    except (OSError, ValueError):
        return {}
    out: dict[str, str] = {}
    if head and head[0] == "---":
        for line in head[1:]:
            if line == "---":
                break
            m = _FRONTMATTER_LINE.match(line)
            if m:
                try:
                    out[m.group(1)] = json.loads(m.group(2))
                except ValueError:
                    pass
    return out


# ─── the local Mnemify server ───────────────────────────────────────


class Api:
    def __init__(self, port: int):
        self.base = f"http://127.0.0.1:{port}"

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 60) -> Any:
        data = None if body is None else json.dumps(body).encode()
        headers = dict(CLIENT_HEADER)
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            self.base + "/api" + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:400]
            raise ToolFailure(f"Mnemify {method} {path} -> HTTP {e.code}: {detail}") from e
        except OSError as e:
            raise ToolFailure(f"could not reach Mnemify at {self.base}: {e}") from e
        return json.loads(raw) if raw else None

    def get(self, path: str) -> Any:
        return self.call("GET", path)

    def post(self, path: str, body: dict | None = None) -> Any:
        return self.call("POST", path, body if body is not None else {})

    def alive(self) -> bool:
        try:
            with urllib.request.urlopen(self.base + "/api/health", timeout=2) as r:
                return bool(json.loads(r.read()).get("ok"))
        except (OSError, ValueError):
            return False


def running_api() -> Api | None:
    try:
        port = int(paths.server_port_file().read_text().strip())
    except (OSError, ValueError):
        return None
    api = Api(port)
    return api if api.alive() else None


def ensure_server() -> Api:
    """The running server, started (detached, no browser) when there is none.
    It outlives this process on purpose: the user keeps exploring the map after
    the agent session ends, and the app stops itself when idle."""
    api = running_api()
    if api:
        return api
    logs = paths.logs_dir()
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / "mcp-server.log"
    kwargs: dict[str, Any] = {}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED | NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    with open(log_path, "ab") as log:
        subprocess.Popen(
            [sys.executable, "-m", "src.cli", "up", "--no-browser", "--port", str(DEFAULT_PORT)],
            cwd=str(paths.backend_dir()),
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            **kwargs,
        )
    deadline = time.time() + 90
    while time.time() < deadline:
        time.sleep(0.5)
        api = running_api()  # the server may have fallen forward to a free port
        if api:
            return api
    raise ToolFailure(f"Mnemify did not start within 90s — see {log_path}")


def _connected_sources(api: Api) -> list[dict[str, Any]]:
    """Connected sources, from the same listing the Sources page shows."""
    out = []
    for row in api.get("/connections") or []:
        if row.get("status") != "connected":
            continue
        entry: dict[str, Any] = {"source": row.get("source"), "documents": row.get("doc_count")}
        if row.get("roots"):
            entry["folders"] = [r.get("path") if isinstance(r, dict) else r for r in row["roots"]]
        out.append(entry)
    return out


def link_inbox(api: Api) -> None:
    inbox = paths.inbox_dir()
    inbox.mkdir(parents=True, exist_ok=True)
    api.post("/connections/localfiles/save", {"root_path": str(inbox), "scope": []})


# ─── build job (harvest → compile, in the background) ───────────────


@dataclass
class BuildJob:
    state: str = "idle"  # idle | harvesting | compiling | complete | failed | needs_consent
    detail: str = ""
    engine: str | None = None
    started_at: float | None = None
    finished_at: float | None = None
    harvest: dict[str, Any] | None = None
    error: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    done: threading.Event = field(default_factory=threading.Event, repr=False)

    def snapshot(self) -> dict[str, Any]:
        out: dict[str, Any] = {"state": self.state}
        if self.detail:
            out["detail"] = self.detail
        if self.engine:
            out["engine"] = self.engine
        if self.started_at:
            end = self.finished_at or time.time()
            out["elapsed_seconds"] = int(end - self.started_at)
        if self.harvest is not None:
            out["harvest"] = self.harvest
        if self.error:
            out["error"] = self.error
        return out


job = BuildJob()


def pick_engine(api: Api, requested: str) -> str:
    """``auto``: OpenAI when a key is saved, else the user's Claude
    subscription through the `claude` CLI, else the offline engine."""
    if requested != "auto":
        return requested
    secrets = {row.get("name"): row for row in api.get("/secrets") or []}
    if (secrets.get("OPENAI_API_KEY") or {}).get("set"):
        return "openai"
    if (api.get("/health") or {}).get("claude_cli"):
        return "claude"
    return "local"


def needs_local_embeddings_consent(api: Api, engine: str) -> bool:
    if engine not in ("claude", "anthropic"):
        return False
    secrets = {row.get("name"): row for row in api.get("/secrets") or []}
    if (secrets.get("OPENAI_API_KEY") or {}).get("set"):
        return False
    return not (api.get("/embeddings/local") or {}).get("downloaded")


def _prepare_local_embeddings(api: Api, engine: str) -> None:
    job.detail = "downloading the on-device embedding model (one time, ~67 MB)"
    body: dict[str, Any] = {"set_default": True}
    if engine in ("claude", "anthropic"):
        body["ai_mode"] = engine
    st = api.post("/embeddings/local/prepare", body)
    deadline = time.time() + 600
    while st.get("status") == "downloading" and time.time() < deadline:
        time.sleep(1.5)
        st = api.get("/embeddings/local")
    if not st.get("downloaded"):
        raise ToolFailure(f"embedding model download failed: {st.get('error') or st.get('status')}")


def _run_harvest(api: Api) -> dict[str, Any]:
    r = api.post("/harvest", {})
    if not r.get("ok", True):
        raise ToolFailure(f"harvest refused: {r.get('reason')}")
    while True:
        time.sleep(1.0)
        cur = api.get("/harvest/current")
        if cur["status"] != "running":
            break
        done = sum(
            int((s or {}).get("harvested", 0) or 0) for s in (cur.get("sources") or {}).values()
        )
        job.detail = f"harvested {done} documents"
    if cur["status"] not in ("complete", "idle"):
        raise ToolFailure(f"harvest ended with status {cur['status']}")
    return cur.get("summary") or {}


def _start_compile(api: Api, engine: str, allow_local_embeddings: bool) -> str:
    """Start a compile, resolving the server's typed refusals. Returns the
    engine actually used."""
    for _ in range(3):
        r = api.post("/terrain/build", {"ai_mode": engine})
        if r.get("ok"):
            return r.get("ai_mode") or engine
        reason = r.get("reason") or ""
        code = r.get("code")
        if "already running" in reason:
            return engine  # e.g. the user's compile-after-harvest setting
        if code in ("openai_key_missing", "local_model_missing") and r.get("local_embeddings_eligible"):
            engine = r.get("suggested_ai_mode") or engine
            if not allow_local_embeddings:
                raise _ConsentNeeded(engine)
            _prepare_local_embeddings(api, engine)
            continue
        if code == "claude_cli_missing":
            job.detail = "the `claude` CLI is not on the server's PATH — using the offline engine"
            engine = "local"
            continue
        raise ToolFailure(f"compile refused: {reason}")
    raise ToolFailure("compile could not be started")


class _ConsentNeeded(Exception):
    def __init__(self, engine: str):
        self.engine = engine


def _wait_compile(api: Api) -> None:
    while True:
        time.sleep(1.5)
        cur = api.get("/terrain/current")
        if cur.get("stage"):
            job.detail = f"stage: {cur['stage']}"
        if cur["status"] == "running":
            continue
        if cur["status"] != "complete":
            raise ToolFailure(f"compile {cur['status']}: {cur.get('error')}")
        return


def _build_worker(api: Api, engine: str, allow_local_embeddings: bool, open_browser: bool) -> None:
    try:
        job.state, job.detail = "harvesting", "reading sources"
        job.harvest = _run_harvest(api)
        job.state, job.detail = "compiling", "starting"
        job.engine = _start_compile(api, engine, allow_local_embeddings)
        _wait_compile(api)
        job.state, job.detail = "complete", ""
        if open_browser:
            webbrowser.open(api.base)
    except _ConsentNeeded as c:
        job.state, job.engine, job.detail = "needs_consent", c.engine, LOCAL_EMBEDDINGS_CONSENT
    except Exception as e:
        logger.exception("mcp: build failed")
        job.state, job.error, job.detail = "failed", str(e), ""
    finally:
        job.finished_at = time.time()
        job.done.set()


def map_stats(api: Api) -> dict[str, Any] | None:
    stats = (api.get("/terrain") or {}).get("stats") or {}
    if not stats.get("notes"):
        return None
    return {k: stats.get(k) for k in ("notes", "regions", "tagsTotal", "sources")}


def status_payload(api: Api | None) -> dict[str, Any]:
    if api is None:
        return {"running": False, "build": job.snapshot(), "home": str(paths.home())}
    return {
        "running": True,
        "url": api.base,
        "build": job.snapshot(),
        "map": map_stats(api),
        "sources": _connected_sources(api),
        "home": str(paths.home()),
    }


# ─── reading the compiled map ───────────────────────────────────────


def _walk(nodes: list[dict]):
    for n in nodes:
        yield n
        yield from _walk(n.get("children") or [])


def _load_json(name: str) -> dict[str, Any]:
    p = paths.data_dir() / name
    if not p.is_file():
        raise ToolFailure("there is no compiled map yet — call build_map first")
    return json.loads(p.read_text(encoding="utf-8"))


def overview(region: str | None = None, limit: int = 15) -> dict[str, Any]:
    terrain = _load_json("terrain.json")
    tree = terrain.get("tree") or []
    if not tree:
        raise ToolFailure("there is no compiled map yet — call build_map first")
    stats = terrain.get("stats") or {}

    def brief(node: dict, full: bool) -> dict[str, Any]:
        tags = [t.get("name") for n in _walk([node]) for t in (n.get("tags") or []) if t.get("name")]
        out: dict[str, Any] = {
            "id": node.get("id"),
            "name": node.get("name"),
            "notes": (node.get("aggregateCounts") or {}).get("notes", len(node.get("chunk_ids") or [])),
            "summary": node.get("summary"),
            "topics": list(dict.fromkeys(tags)),
            "attention": node.get("attentionLevel"),
        }
        if full:
            out["brief"] = node.get("compiled_note")
            out["signals"] = [
                {"kind": s.get("kind") or s.get("type"), "text": s.get("text") or s.get("title")}
                for s in (node.get("signals") or []) if isinstance(s, dict)
            ][:25]
            out["sub_regions"] = [c.get("name") for c in (node.get("children") or [])]
        return out

    if region:
        needle = region.strip().lower()
        nodes = list(_walk(tree))
        match = (
            next((n for n in nodes if n.get("id") == region), None)
            or next((n for n in nodes if (n.get("name") or "").lower() == needle), None)
            or next((n for n in nodes if needle in (n.get("name") or "").lower()), None)
        )
        if not match:
            raise ToolFailure(
                f"no region matches {region!r}. Regions: "
                + ", ".join(str(n.get("name")) for n in tree)
            )
        return {"region": brief(match, full=True)}

    regions = sorted(tree, key=lambda r: -len(r.get("chunk_ids") or []))
    return {
        "compiled_at": terrain.get("generatedAt"),
        "notes": stats.get("notes"),
        "topics": stats.get("tagsTotal"),
        "regions": [brief(r, full=False) for r in regions[:limit]],
        "more_regions": max(0, len(regions) - limit),
    }


#: The chat's bundle is at most 15 items (ask_retrieval.TOP_K_RERANKED).
SEARCH_MAX_ITEMS = 15


def _split_excerpt(excerpt: str) -> str:
    """Drop the ``[title > heading]`` line ask_expansion puts on each excerpt;
    the structured source next to it already carries both."""
    if excerpt.startswith("[") and "]\n" in excerpt:
        return excerpt.split("]\n", 1)[1].strip()
    return excerpt.strip()


def search(query: str, limit: int = SEARCH_MAX_ITEMS) -> dict[str, Any]:
    """The in-app chat's retrieval, minus its LLM: chunk search, then a graph
    walk out from the people / topics / regions the query touches, a
    four-signal rerank, and expansion of the winners into their source text
    (``ask_agent.retrieve_bundle``). The agent calling this tool is the loop.
    """
    from src.api import ask_agent
    from src.api.routes_ask import _embedder_for_query, _load_knowledge_map_cached

    query = (query or "").strip()
    if not query:
        raise ToolFailure("query is empty")
    data_dir = paths.data_dir()
    db_path = data_dir / "terrain.db"
    if not (data_dir / "terrain.json").is_file() or not db_path.is_file():
        raise ToolFailure("there is no compiled map yet — call build_map first")
    try:
        from src.config import load_config

        load_config()  # picks up keys saved to <home>/.env
    except Exception:
        logger.debug("mcp: could not load .env", exc_info=True)

    knowledge_map = _load_knowledge_map_cached()
    graph = knowledge_map.graph
    if graph is None or not graph.nodes:
        raise ToolFailure(
            "this map was compiled without its knowledge graph — call build_map to rebuild it"
        )

    try:
        embedding = _embedder_for_query().embed(query)
    except Exception:
        logger.exception("mcp: query embedding failed")
        embedding = []
    graph_dim = ask_agent._graph_dim(knowledge_map)
    if embedding and graph_dim and len(embedding) != graph_dim:
        # The map was compiled in another embedding space (key removed, or the
        # offline engine). Names in the query can still seed the graph walk.
        embedding = []

    retrieval, _expansion = ask_agent.retrieve_bundle(query, embedding, graph, db_path=db_path)
    limit = max(1, min(int(limit), SEARCH_MAX_ITEMS))
    items = retrieval.items[:limit]
    if not items or (not embedding and not retrieval.seed_node_ids):
        return {
            "results": [],
            "note": (
                "Nothing in the map matched. Either nothing is about this, or the map was "
                "compiled with an embedding model that is not available now (key removed, "
                "or the offline engine) — then only names that appear in the notes match. "
                "map_overview still works."
            ),
        }

    labels = {n.id: n.label for n in graph.nodes}
    results = []
    for it in items:
        sources = []
        for ref, excerpt in zip(it.source_refs, it.raw_excerpts):
            origin = inbox_origin(ref.source_url)
            sources.append({
                "title": ref.doc_title,
                "heading": ref.heading,
                "source": origin.get("source"),
                "url": origin.get("source_url") or ref.source_url,
                "updated_at": ref.updated_at,
                "text": _split_excerpt(excerpt),
            })
        result: dict[str, Any] = {
            "id": it.citation_id,
            "kind": it.node_type,  # note / entity / tag (a topic) / signal / region
            "name": it.label,
            "score": it.score,
            "region": labels.get(it.home_region_id) if it.home_region_id else None,
            "summary": it.summary or None,
        }
        if it.edge_provenance:
            # Reached by walking the graph from a seed, not matched directly.
            result["linked_via"] = it.edge_provenance
        if sources:
            result["sources"] = sources
        results.append(result)
    return {"results": results}


# ─── MCP surface ────────────────────────────────────────────────────


INSTRUCTIONS = """\
Mnemify turns the user's notes into one local memory: a 3D terrain they explore \
in the browser, and a searchable map you can answer from.

To build it: call find_sources, add what the user wants (add_source for an \
Obsidian vault, a folder, or Claude Code's memory; add_documents for pages you \
read through other connectors such as Notion or Confluence), then build_map and \
poll status until it is complete. A build takes minutes — tell the user up front \
(roughly 3 minutes per 50 notes on the Claude engine, faster with an OpenAI key).

To answer from it: search_memory (cite each source's title and url), map_overview \
for what the map contains. Mnemify never writes to the user's sources."""


def build_server():
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    mcp = MCPServer("Mnemify", instructions=INSTRUCTIONS)

    def guarded(fn):
        try:
            return fn()
        except ToolFailure as e:
            raise ToolError(str(e)) from e

    @mcp.tool()
    def find_sources() -> dict:
        """List what on this computer can be mapped: Obsidian vaults (with note
        counts), Claude Code's memory files, and which compile engines are
        available. Call this first, then ask the user what to include."""
        root, scope, total = claude_memory_scope()
        api = running_api()
        return {
            "obsidian_vaults": find_obsidian_vaults(),
            "claude_memory": {"path": str(root), "projects": len(scope), "files": total},
            "claude_cli": shutil.which("claude") is not None,
            "already_connected": _connected_sources(api) if api else [],
        }

    @mcp.tool()
    def add_source(kind: Literal["obsidian", "folder", "claude_memory"], path: str | None = None) -> dict:
        """Link files on this computer to the map. Nothing is copied out of
        place and nothing is ever written back.

        kind="obsidian": `path` is a vault folder.
        kind="folder": `path` is any folder of .md / .txt / .pdf files.
        kind="claude_memory": Claude Code's memory files (~/.claude/projects/*/memory);
        no path. Usually a few dozen short files — best added alongside a vault.

        Call build_map afterwards."""

        def run() -> dict:
            api = ensure_server()
            if kind == "claude_memory":
                root, scope, total = claude_memory_scope()
                if not scope:
                    raise ToolFailure("no Claude Code memory files found under ~/.claude/projects")
                api.post("/connections/localfiles/save", {"root_path": str(root), "scope": scope})
                return {"ok": True, "linked": "claude_memory", "files": total, "projects": len(scope)}
            if not path:
                raise ToolFailure(f"kind={kind!r} needs a path")
            folder = Path(path).expanduser()
            if not folder.is_absolute():
                raise ToolFailure("path must be absolute")
            if kind == "obsidian":
                v = api.post("/connections/obsidian/validate", {"vault_path": str(folder)})
                if v.get("ok"):
                    api.post("/connections/obsidian/save", {"vault_path": str(folder), "scope": []})
                    return {"ok": True, "linked": "obsidian", "path": str(folder), "notes": v.get("file_count", 0)}
                # Not every folder of Markdown is a vault; it still maps.
            v = api.post("/connections/localfiles/validate", {"root_path": str(folder)})
            if not v.get("ok"):
                raise ToolFailure(f"cannot read {folder}: {v.get('reason')}")
            api.post("/connections/localfiles/save", {"root_path": str(folder), "scope": []})
            return {
                "ok": True, "linked": "folder", "path": str(folder),
                "files": v.get("file_count", 0), "by_format": v.get("by_format", {}),
            }

        return guarded(run)

    @mcp.tool()
    def add_documents(documents: list[dict]) -> dict:
        """Hand over documents you read through another connector (Notion,
        Confluence, Google Drive, a web page …) so they become part of the map.

        Each document: {"title": str, "content": str (Markdown, the full text —
        do not summarize), "source": str (e.g. "notion", "confluence"),
        "url": str (link to the original; optional but wanted for citations)}.

        Up to 50 per call; call repeatedly for more. Sending a page again with
        the same url replaces the earlier copy. The text passes through your
        context, so this suits tens of pages, not thousands — for a whole
        workspace, tell the user Mnemify's own Notion / Confluence connectors
        (in the app, Build → Sources) harvest in bulk.

        Call build_map afterwards."""

        def run() -> dict:
            if not documents:
                raise ToolFailure("no documents given")
            if len(documents) > MAX_DOCUMENTS_PER_CALL:
                raise ToolFailure(f"at most {MAX_DOCUMENTS_PER_CALL} documents per call")
            written = [write_inbox_document(d) for d in documents]
            link_inbox(ensure_server())
            by_source: dict[str, int] = {}
            for p in written:
                by_source[p.parent.name] = by_source.get(p.parent.name, 0) + 1
            return {
                "ok": True,
                "added": len(written),
                "by_source": by_source,
                "inbox_total": _count_files(paths.inbox_dir(), (".md",)),
            }

        return guarded(run)

    @mcp.tool()
    def build_map(
        engine: Literal["auto", "claude", "anthropic", "openai", "local"] = "auto",
        allow_local_embeddings: bool = False,
        open_browser: bool = True,
        wait_seconds: int = 30,
    ) -> dict:
        """Harvest every linked source and compile the 3D map. Runs in the
        background and returns after at most `wait_seconds`; keep calling
        `status` until build.state is "complete" (the browser opens on its own).
        Unchanged notes are skipped, so calling it again later is the refresh.

        engine "auto" = OpenAI if a key is saved in Mnemify, else the user's
        Claude subscription via the `claude` CLI, else "local". "local" needs
        nothing and takes seconds but names regions with a keyword heuristic —
        never choose it silently when a better engine is available.

        If the result is state "needs_consent", relay `detail` to the user and
        only pass allow_local_embeddings=true after they agree."""

        def run() -> dict:
            api = ensure_server()
            with job.lock:
                if job.state in ("harvesting", "compiling"):
                    return {"already_running": True, **status_payload(api)}
                if not _connected_sources(api):
                    raise ToolFailure("nothing is linked yet — call add_source or add_documents first")
                chosen = pick_engine(api, engine)
                if not allow_local_embeddings and needs_local_embeddings_consent(api, chosen):
                    job.state, job.engine, job.detail = "needs_consent", chosen, LOCAL_EMBEDDINGS_CONSENT
                    return status_payload(api)
                job.state, job.detail, job.engine = "harvesting", "starting", chosen
                job.started_at, job.finished_at = time.time(), None
                job.harvest, job.error = None, None
                job.done.clear()
                threading.Thread(
                    target=_build_worker,
                    args=(api, chosen, allow_local_embeddings, open_browser),
                    name="mnemify-build", daemon=True,
                ).start()
            job.done.wait(timeout=max(0, min(int(wait_seconds), 50)))
            return status_payload(api)

        return guarded(run)

    @mcp.tool()
    def status(wait_seconds: int = 0) -> dict:
        """Where things stand: whether Mnemify is running and its URL, build
        progress (state, stage, elapsed seconds), the map's size, and the linked
        sources. With wait_seconds (max 50) it returns as soon as a running
        build finishes, or when the time is up — use that to follow a build
        without rapid polling."""

        def run() -> dict:
            if job.state in ("harvesting", "compiling") and wait_seconds > 0:
                job.done.wait(timeout=min(int(wait_seconds), 50))
            return status_payload(running_api())

        return guarded(run)

    @mcp.tool()
    def open_map() -> dict:
        """Open the 3D map in the user's browser (starts Mnemify if needed)."""

        def run() -> dict:
            api = ensure_server()
            webbrowser.open(api.base)
            return {"ok": True, "url": api.base, "map": map_stats(api)}

        return guarded(run)

    @mcp.tool()
    def search_memory(query: str, limit: int = SEARCH_MAX_ITEMS) -> dict:
        """Answer from the user's notes with the same retrieval as Mnemify's
        own chat: passages that match by meaning, plus what the knowledge
        graph links to them — the people, topics (kind "tag"), open todos /
        risks / decisions (kind "signal") and regions involved — ranked, with
        the source text. `linked_via` marks an item reached through a link
        ("extracted" = stated in the notes, "inferred" = from co-occurrence)
        rather than matched directly. Cite each source's title and url.
        Ask a focused question; for a different angle, search again."""
        return guarded(lambda: search(query, limit))

    @mcp.tool()
    def map_overview(region: str | None = None) -> dict:
        """What the map contains. With no argument: every region with its note
        count, one-line summary and topics — a good answer to "what have I been
        working on". With `region` (a name or id): that region's full brief,
        its open todos / risks / decisions, and its sub-regions."""
        return guarded(lambda: overview(region))

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    build_server().run()


if __name__ == "__main__":
    main()
