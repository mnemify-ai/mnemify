"""Unit tests for the MCP server's pure parts and the agent registration.

The harvest → compile path is the ordinary server API and is covered by its
own tests; here: the inbox contract (what `add_documents` writes and how a
search result finds its way back to the original page), source detection, and
the config files `mnemify connect-agent` edits.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src import agent_setup, mcp_server, paths


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "mhome"))
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("APPDATA", raising=False)
    (tmp_path / "user").mkdir()
    return tmp_path


def test_inbox_document_roundtrip(home):
    doc = {
        "title": 'Q3 "Launch" Plan',
        "content": "# Plan\n\nShip on the 14th.",
        "source": "Notion",
        "url": "https://www.notion.so/q3-abc",
    }
    path = mcp_server.write_inbox_document(doc)

    assert path.parent == paths.inbox_dir() / "notion"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    assert "Ship on the 14th." in text
    # The harvester's title peek reads this line.
    assert 'title: "Q3 \\"Launch\\" Plan"' in text

    assert mcp_server.inbox_origin(path.as_uri()) == {
        "source": "notion",
        "source_url": "https://www.notion.so/q3-abc",
    }


def test_inbox_origin_handles_percent_encoded_and_platform_file_uris(tmp_path, monkeypatch):
    # Spaces in the home path produce percent-encoded file:/// URIs (and
    # drive-letter URIs like file:///C:/... on Windows).
    spaced_home = tmp_path / "my mnemify home"
    monkeypatch.setenv(paths.HOME_ENV, str(spaced_home))
    path = mcp_server.write_inbox_document({
        "title": "Design Spec",
        "content": "Details.",
        "source": "confluence",
        "url": "https://team.atlassian.net/wiki/spaces/ENG/pages/42",
    })
    uri = path.as_uri()
    assert "%20" in uri
    assert mcp_server.inbox_origin(uri) == {
        "source": "confluence",
        "source_url": "https://team.atlassian.net/wiki/spaces/ENG/pages/42",
    }


def test_inbox_same_url_overwrites_instead_of_duplicating(home):
    base = {"title": "Runbook", "source": "confluence", "url": "https://x.atlassian.net/wiki/1"}
    first = mcp_server.write_inbox_document({**base, "content": "v1"})
    second = mcp_server.write_inbox_document({**base, "title": "New runbook", "content": "v2"})
    assert 'title: "New runbook"' in second.read_text(encoding="utf-8")
    assert first == second
    assert "v2" in second.read_text(encoding="utf-8")
    assert len(list((paths.inbox_dir() / "confluence").iterdir())) == 1


def test_inbox_rename_preserves_legacy_document_id(home):
    from src.utils.hashing import short_hash

    url = "https://example.com/notes/12"
    doc = {"title": "Original", "url": url, "content": "old"}
    path = mcp_server.write_inbox_document(doc)
    legacy = path.rename(path.with_name(f"original-{short_hash(url, 8)}.md"))
    assert mcp_server.write_inbox_document({**doc, "title": "Renamed"}) == legacy
    assert list(legacy.parent.glob("*.md")) == [legacy]


def test_inbox_rejects_empty_and_untitled(home):
    with pytest.raises(mcp_server.ToolFailure):
        mcp_server.write_inbox_document({"title": "", "content": "x"})
    with pytest.raises(mcp_server.ToolFailure):
        mcp_server.write_inbox_document({"title": "t", "content": "   "})


def test_inbox_origin_ignores_files_outside_the_inbox(home):
    outside = home / "elsewhere.md"
    outside.write_text('---\nsource_url: "https://evil.example"\n---\nbody', encoding="utf-8")
    assert mcp_server.inbox_origin(outside.as_uri()) == {}
    assert mcp_server.inbox_origin("https://example.com/page") == {}
    assert mcp_server.inbox_origin(None) == {}


def test_source_slug_cannot_escape_the_inbox(home):
    path = mcp_server.write_inbox_document(
        {"title": "../../etc/passwd", "content": "x", "source": "../../outside"}
    )
    path.resolve().relative_to(paths.inbox_dir().resolve())


def test_find_obsidian_vaults_reads_the_app_registry(home):
    vault = home / "vault"
    (vault / "sub").mkdir(parents=True)
    (vault / "a.md").write_text("a")
    (vault / "sub" / "b.md").write_text("b")
    (vault / ".obsidian").mkdir()
    (vault / ".obsidian" / "hidden.md").write_text("not a note")
    reg = Path.home() / ".config" / "obsidian"
    reg.mkdir(parents=True)
    (reg / "obsidian.json").write_text(json.dumps({
        "vaults": {
            "1": {"path": str(vault), "ts": 5},
            "2": {"path": str(home / "gone"), "ts": 9},
        }
    }))
    assert mcp_server.find_obsidian_vaults() == [{"path": str(vault), "notes": 2}]


def test_claude_memory_scope_lists_only_memory_folders(home):
    projects = Path.home() / ".claude" / "projects"
    (projects / "-proj-a" / "memory").mkdir(parents=True)
    (projects / "-proj-a" / "memory" / "MEMORY.md").write_text("x")
    (projects / "-proj-a" / "session.jsonl").write_text("{}")
    (projects / "-proj-b" / "memory").mkdir(parents=True)  # empty: left out
    root, scope, total = mcp_server.claude_memory_scope()
    assert root == projects
    assert scope == ["-proj-a/memory"]
    assert total == 1


def test_overview_without_a_map_says_what_to_do(home):
    with pytest.raises(mcp_server.ToolFailure, match="build_map"):
        mcp_server.overview()


# ─── connect-agent ──────────────────────────────────────────────────


@pytest.fixture()
def fake_cmd(monkeypatch):
    monkeypatch.setattr(agent_setup, "server_command", lambda: ["/opt/m/bin/mnemify", "mcp"])
    monkeypatch.setattr(agent_setup.shutil, "which", lambda _name: None)


def test_cursor_entry_is_merged_and_backed_up(home, fake_cmd, monkeypatch):
    monkeypatch.delenv(paths.HOME_ENV)
    cfg = Path.home() / ".cursor" / "mcp.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))

    assert agent_setup.connect_cursor(dry_run=False) is True
    data = json.loads(cfg.read_text())
    assert data["mcpServers"]["other"] == {"command": "x"}
    assert data["mcpServers"]["mnemify"] == {"command": "/opt/m/bin/mnemify", "args": ["mcp"]}
    assert cfg.with_name("mcp.json.mnemify-bak").is_file()


def test_cursor_invalid_json_is_left_alone(home, fake_cmd):
    cfg = Path.home() / ".cursor" / "mcp.json"
    cfg.parent.mkdir()
    cfg.write_text("{not json")
    assert agent_setup.connect_cursor(dry_run=False) is False
    assert cfg.read_text() == "{not json"


def test_antigravity_entry_is_created_and_merged(home, fake_cmd, monkeypatch):
    monkeypatch.delenv(paths.HOME_ENV)
    (Path.home() / ".gemini" / "antigravity").mkdir(parents=True)
    cfg = Path.home() / ".gemini" / "config" / "mcp_config.json"

    assert agent_setup.connect_antigravity(dry_run=False) is True
    data = json.loads(cfg.read_text())
    assert data["mcpServers"]["mnemify"] == {"command": "/opt/m/bin/mnemify", "args": ["mcp"]}

    # Preserves other servers and writes a backup on update
    cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "y"}}}))
    assert agent_setup.connect_antigravity(dry_run=False) is True
    data = json.loads(cfg.read_text())
    assert data["mcpServers"]["other"] == {"command": "y"}
    assert data["mcpServers"]["mnemify"] == {"command": "/opt/m/bin/mnemify", "args": ["mcp"]}
    assert cfg.with_name("mcp_config.json.mnemify-bak").is_file()


def test_codex_block_is_appended_once_and_parses(home, fake_cmd):
    import tomllib

    cfg = Path.home() / ".codex" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text('model = "x"\n')

    assert agent_setup.connect_codex(dry_run=False) is True
    assert agent_setup.connect_codex(dry_run=False) is True  # idempotent
    parsed = tomllib.loads(cfg.read_text())
    assert parsed["model"] == "x"
    assert parsed["mcp_servers"]["mnemify"]["command"] == "/opt/m/bin/mnemify"
    assert parsed["mcp_servers"]["mnemify"]["args"] == ["mcp"]
    # MNEMIFY_HOME is set by the fixture, so it must reach the agent's server.
    assert parsed["mcp_servers"]["mnemify"]["env"] == {paths.HOME_ENV: str(home / "mhome")}
    assert cfg.read_text().count("[mcp_servers.mnemify]") == 1


def test_dry_run_changes_nothing(home, fake_cmd):
    (Path.home() / ".cursor").mkdir()
    (Path.home() / ".codex").mkdir()
    assert agent_setup.connect("all", dry_run=True) == 0
    assert not (Path.home() / ".cursor" / "mcp.json").exists()
    assert not (Path.home() / ".codex" / "config.toml").exists()


def test_no_agent_found_is_an_error_with_the_manual_command(home, fake_cmd, capsys):
    assert agent_setup.connect("all") == 1
    assert "/opt/m/bin/mnemify mcp" in capsys.readouterr().out


# ─── search_memory: the chat's retrieval ────────────────────────────


def _search_fixture(home, monkeypatch, vector=(1.0, 0.0)):
    """A two-chunk note under a tag under a region, the note's text arriving
    through the inbox (so its citation must point at the original page)."""
    from types import SimpleNamespace

    from src.api import ask_chunks, routes_ask
    from src.api.ask_chunks import ChunkHit
    from src.terrain.utils.models import GraphEdge, GraphNode, GraphView, TerrainChunk
    from src.terrain.utils.store import TerrainStore
    from src.utils.hashing import short_hash

    inbox_file = mcp_server.write_inbox_document({
        "title": "ADR-024", "content": "We moved ACH processing off Sidekiq.",
        "source": "notion", "url": "https://www.notion.so/adr-024",
    })
    note_id = f"n-{short_hash('doc-a', 8)}"
    graph = GraphView(
        nodes=[
            GraphNode(id="r1", type="region", label="Payments", layer=3,
                      summary="Payment infrastructure.", embedding=[1.0, 0.0]),
            GraphNode(id="tag.a", type="tag", label="Queue migration", layer=2,
                      summary="Moving jobs between queues.", embedding=[1.0, 0.0],
                      centrality=2.0, homeRegionId="r1"),
            GraphNode(id=note_id, type="note", label="ADR-024", layer=0,
                      summary="excerpt…", sourceChunkIds=["ch-2", "ch-1"],
                      homeRegionId="r1"),
        ],
        edges=[
            GraphEdge(**{"from": "r1", "to": "tag.a", "type": "contains", "weight": 1.0,
                         "provenance": "extracted", "confidence": 1.0}),
            GraphEdge(**{"from": note_id, "to": "tag.a", "type": "belongs-to", "weight": 1.0,
                         "provenance": "extracted", "confidence": 1.0}),
        ],
    )
    data = paths.data_dir()
    data.mkdir(parents=True, exist_ok=True)
    (data / "terrain.json").write_text("{}")
    store = TerrainStore(data / "terrain.db")
    store.upsert_chunks([
        TerrainChunk(id="ch-1", doc_id="doc-a", source_type="localfiles", source_id="s",
                     doc_title="ADR-024", heading_path=["Decision"],
                     source_url=inbox_file.as_uri(),
                     content="We moved ACH processing off Sidekiq.", content_hash="h1"),
        TerrainChunk(id="ch-2", doc_id="doc-a", source_type="localfiles", source_id="s",
                     doc_title="ADR-024", heading_path=["Context"],
                     source_url=inbox_file.as_uri(),
                     content="Batches ran through the shared queue.", content_hash="h2"),
    ])
    store.close()

    monkeypatch.setattr(routes_ask, "_load_knowledge_map_cached",
                        lambda: SimpleNamespace(workspace="w", graph=graph))
    monkeypatch.setattr(routes_ask, "_embedder_for_query",
                        lambda: SimpleNamespace(embed=lambda _q: list(vector)))
    monkeypatch.setattr(ask_chunks, "search",
                        lambda emb, **_kw: [ChunkHit("ch-1", "doc-a", note_id, 0.92)] if emb else [])
    return note_id


def test_search_memory_returns_the_graph_bundle_with_sources(home, monkeypatch):
    note_id = _search_fixture(home, monkeypatch)
    out = mcp_server.search("why did ACH move off Sidekiq?")

    by_name = {r["name"]: r for r in out["results"]}
    # Not just the matched passage: the walk brings in its topic and region.
    assert {"ADR-024", "Queue migration", "Payments"} <= set(by_name)
    note = by_name["ADR-024"]
    assert note["kind"] == "note" and note["region"] == "Payments"
    # The matched chunk leads the note's expansion, with its own text.
    first = note["sources"][0]
    assert first["heading"] == "Decision"
    assert first["text"] == "We moved ACH processing off Sidekiq."
    # Inbox copy → cites the original page.
    assert first["url"] == "https://www.notion.so/adr-024"
    assert first["source"] == "notion"
    assert all(r["id"].startswith("c") for r in out["results"])
    assert note_id  # fixture contract


def test_search_memory_limit_caps_the_bundle(home, monkeypatch):
    _search_fixture(home, monkeypatch)
    assert len(mcp_server.search("ACH", limit=1)["results"]) == 1


def test_search_memory_in_a_foreign_embedding_space_explains(home, monkeypatch):
    # Compiled at dim 2, query embeds at dim 3 → no semantic signal, and the
    # question names nothing in the graph.
    _search_fixture(home, monkeypatch, vector=(1.0, 0.0, 0.0))
    out = mcp_server.search("what happened lately")
    assert out["results"] == []
    assert "embedding model" in out["note"]


def test_search_memory_without_a_map_says_what_to_do(home):
    with pytest.raises(mcp_server.ToolFailure, match="build_map"):
        mcp_server.search("anything")
