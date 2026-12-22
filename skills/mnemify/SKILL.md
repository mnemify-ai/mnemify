---
name: mnemify
description: Turn the user's notes into one local memory — a 3D knowledge terrain they can fly through, and a map you can search and answer from. Brings together an Obsidian vault, folders of Markdown/text/PDF, Claude Code's memory files, and pages you read through other connectors (Notion, Confluence, Drive). Use when the user asks to map, visualize or explore their notes, vault, second brain or knowledge base, says "mnemify", wants to see what you remember about them, or asks what their notes say about something once a map exists.
---

# Mnemify: everything you've written → one memory

Mnemify is a local app with an MCP server. It clusters notes by meaning into
regions and topics, shows them as a 3D hex terrain in the browser, and lets
you search the result. Everything stays on the user's computer, and nothing is
ever written back to their sources.

You work through the `mnemify` MCP tools: `find_sources`, `add_source`,
`add_documents`, `build_map`, `status`, `open_map`, `search_memory`,
`map_overview`.

## If the `mnemify` tools are not available

Install and register it (macOS / Linux; `$SKILL` is this skill's directory):

```sh
sh "$SKILL/scripts/mnemify.sh" install
```

This downloads the latest release, installs it, and registers the MCP server
with Claude Code, Codex, Cursor and Antigravity where they exist. It takes a
minute or two; run it in the background and say so. Then tell the user to
**restart the agent** — the tools appear after a restart — and to ask again.
Do not try to drive the app another way in the meantime.

On Windows, tell the user to run the PowerShell one-liner and restart the agent:

```powershell
irm https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.ps1 | iex
```

## Build the map

The user is waiting to see something move. One question at most, then go.

1. `find_sources` — Obsidian vaults with note counts, Claude Code memory
   files, what is already linked.

2. **Decide what goes in.** If the user named it, use that. Otherwise ask
   once, offering what was found plus the connectors *you* have:
   - each Obsidian vault → `add_source(kind="obsidian", path=…)`
   - any other folder of `.md` / `.txt` / `.pdf` → `add_source(kind="folder", …)`
   - "what Claude remembers about me" → `add_source(kind="claude_memory")`.
     Usually a few dozen short files; offer it alongside a vault, not instead
     of one, unless it is all there is or all they want.
   - pages from Notion, Confluence, Drive or anything else you can read → see
     the next section.

3. **Say how long it will take before you start.** Roughly 3 minutes per 50
   notes on the Claude engine; much faster with an OpenAI key saved in
   Mnemify. For more than ~300 notes on the Claude engine, offer to start with
   one folder so they see a map soon — the rest can be added later, and
   unchanged notes are never recompiled.

4. `build_map`, then `status(wait_seconds=45)` in a loop until
   `build.state` is `complete`. Pass on the stage as it changes. The browser
   opens by itself when the map is ready.

   - `needs_consent`: with no OpenAI key, grouping notes needs a small
     embedding model on the computer (one-time ~67 MB download, local,
     English-only). Say that in one sentence and call
     `build_map(allow_local_embeddings=true)` only after a yes.
   - Never pass `engine="local"` on your own initiative when another engine
     is available: it is instant but names regions with a keyword heuristic.
   - With the Claude engine, note text goes to Anthropic through the user's
     own `claude` login to name and summarize regions. Mention it if they ask
     about privacy.

5. **Hand over.** Give the real numbers from `status` (notes, regions,
   elapsed time) and the URL, then two or three things to try, using region
   names from `map_overview`: fly to the biggest region, open a note from its
   panel, ask the chat dock a question, switch on the **Burning** overlay to
   see open todos and risks.

## Pages from Notion, Confluence and other connectors

You are the bridge: Mnemify cannot see your other connectors, and they cannot
see it. Read the pages with their tools, then pass them to `add_documents`
with the **full text as Markdown** (never a summary), the `source`
(`"notion"`, `"confluence"` …) and the page `url` so answers can cite the
original.

Every page passes through your context twice, so keep it honest:

- **Up to a few dozen pages** — a project's docs, a team space's key pages,
  the user's recent pages: do it. Fetch in batches, call `add_documents` per
  batch, then `build_map` once at the end.
- **A whole workspace or hundreds of pages** — do not start. Tell the user
  Mnemify has its own Notion and Confluence connectors that harvest in bulk:
  `open_map`, then **Build → Sources** in the app, where a wizard takes the
  token. Never ask for a token in the conversation or write one to a file.

Ask which pages matter rather than guessing; "the last 30 pages I edited" or
"everything under the Platform space's Architecture page" are good scopes.
Sending a page again later with the same `url` replaces the old copy, so
re-syncing is just repeating the call.

## Answer from the map

When a map exists and the user asks what their notes say about a topic, a
project, a person — or about themselves:

- `search_memory(query)` runs the same retrieval as Mnemify's own chat: the
  passages that match, plus what the knowledge graph links to them — people,
  topics, open todos / risks / decisions, regions — ranked, each with its
  source text, title, link and date. Answer from those and cite title and
  link. Items with `linked_via` were reached through a link, not a direct
  match; use them to connect things, not as the main evidence. Sources are
  excerpts; say so when the answer needs the whole document. For a
  multi-part question, search once per part.
- `map_overview()` lists every region with a summary — the answer to "what
  have I been working on". `map_overview(region="…")` gives one region's full
  brief and its open todos, risks and decisions.

If `search_memory` returns nothing with a note about the embedding model,
relay it: the map was compiled with a model that is not available now.

## If something fails

Tool errors are written to be relayed — pass them on in plain words.

- **Mnemify did not start** — the error names a log file; read its tail.
- **Build failed or was refused** — `status` carries the reason. A missing
  `claude` CLI falls back to the offline engine and says so; tell the user
  the regions will be coarser and why.
- **A source added nothing** — the folder has no `.md` / `.txt` / `.pdf`, or
  a scanned PDF has no text layer.
- **Tools vanished after an update** — `sh "$SKILL/scripts/mnemify.sh" connect`
  registers them again.
