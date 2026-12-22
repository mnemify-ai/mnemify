<p align="center">
  <img src="assets/logo.png" alt="Mnemify — Your knowledge. A world you can explore." width="100%">
</p>

<p align="center">
  <a href="https://mnemify.ai"><img alt="Website" src="https://img.shields.io/badge/website-mnemify.ai-8b2e4a?style=flat-square"></a>
  <a href="backend/pyproject.toml"><img alt="Version" src="https://img.shields.io/badge/version-v1.4.0-1f6feb?style=flat-square"></a>
  <a href="https://github.com/mnemify-ai/mnemify/releases/latest"><img alt="Download" src="https://img.shields.io/badge/download-latest%20release-2ea043?style=flat-square&logo=github&logoColor=white"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-6a994e?style=flat-square"></a>
  <a href="backend/pyproject.toml"><img alt="Python" src="https://img.shields.io/badge/python-%3E%3D3.11-3776ab?style=flat-square&logo=python&logoColor=white"></a>
  <a href="frontend/web/package.json"><img alt="Node" src="https://img.shields.io/badge/node-%3E%3D18-339933?style=flat-square&logo=node.js&logoColor=white"></a>
  <a href="https://github.com/mnemify-ai/mnemify/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/mnemify-ai/mnemify?style=flat-square&color=e0a03a"></a>
</p>

## See what your AI remembers.

Turn your notes, wikis, and conversations into a 3D knowledge map. Explore it yourself, ask questions with citations, or give your AI agents persistent memory through MCP.

**Open source. Local-first. Yours.**

<p align="center">
  <a href="https://github.com/user-attachments/assets/2bf6614e-cd72-4a0c-9ea2-017d22d91155">
    <img src="assets/demo.gif" alt="Mnemify demo: navigating the 3D knowledge map and chatting over it" width="100%">
  </a>
</p>

<p align="center"><sub>Click the preview to watch the full-resolution demo.</sub></p>

**Try the interactive demo.** After launching Mnemify, choose **Explore a sample map** or open the [sample workspace](http://127.0.0.1:8783/sample) on the default port. Select **Ask the sample map**, pick a recorded question, then use **Follow sources** to step through the answer on the terrain. No account, API key, or personal documents required.

## Quick install

```sh
# macOS / Linux — installs Mnemify (no git or Node needed), connects MCP to Claude Code / Codex / Cursor / Antigravity, and opens the app
curl -fsSL https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.sh | sh
```

```powershell
# Windows (PowerShell)
irm https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.ps1 | iex
```

In Claude Code you can also install the plugin directly (handles setup + MCP): `/plugin install mnemify --marketplace mnemify-ai/mnemify`.

**Let your AI agent build and query the map.** After installing, restart Claude Code, Codex, Cursor, or Antigravity and ask:

```
> map my Obsidian vault, what you remember about me, and the Confluence pages I edited this month
```

The agent links your vault and local folders directly, hands over pages it can read through its own connectors (Notion, Confluence, Drive — no extra tokens), builds the map, and opens it. Afterwards it searches the map and cites your notes. Notion, Confluence, Obsidian, and local folders ship today; Jira, Slack, Gmail, and Google Meet notes are already built and landing next. With no API key it compiles on your Claude subscription.

## Why we built it

Our meeting notes, project decisions, and personal ideas were scattered across apps. We wanted to see how they fit together and give our AI tools the same context.

**We don’t collect your notes, prompts, or API keys.** Mnemify stores your map on your computer and never writes back to your sources. If you connect an AI agent or use a cloud model, that agent or provider can receive the content it needs for the task.

We have been using it ourselves every day for several months, found it genuinely useful, and decided to share it.

## How it works

Mnemify is **AI context infrastructure**: a portable, persistent knowledge graph built from the tools you already work in. It runs in three tiers:

1. **Harvest** — pull your notes and wikis from Notion, Confluence, Obsidian, and local folders into native formats, deduplicated by content hash. Deterministic; no LLM.
2. **Compile** — chunk, tag, semantically cluster, and lay out the harvested content into an emergent terrain: regions and peaks are based on embedding proximity, not a fixed folder taxonomy.
3. **Surface** — a FastAPI server + a React app: a 3D hex map of everything you've worked on, source-grounded attention signals, chat over the compiled terrain graph, and JSON artifacts downstream AI clients can use as compact context.

Everything Mnemify generates lives in one folder on your machine, outside this repo. Nothing is written back to your sources.

## Features

- **Four connectors** — Notion, Confluence, Obsidian, and local folders.
- **Follow the evidence** — watch sources light up as you ask a question, then step through them on the terrain.
- **Timeline** — rewind the map to see when topics appeared and what changed.
- **Region workspaces** — open a region to explore its notes, activity, and saved memory.
- **3D knowledge map** — an emergent hex terrain where regions and peaks come from embedding similarity.
- **Chat over your map** — grounded answers that start from regions, topics, and entities, and cite the exact source passages they used.
- **Attention signals** — **todos**, **risks**, **decisions**, **open questions,** and **owners** pulled from your content, rolled into an urgency score per region and shown in the **Burning** overlay.
- **Action items** — every **open todo** across all sources is clustered into one list, bucketed by deadline against today's date.
- **What changed** — documents harvested or deleted since your last compile, so you always know what the map doesn't know yet.
- **Documents browser** — search and filter everything harvested, open the clean-markdown version, and view attachments in place.
- **Schedules** — **daily updates on your documents**, so your map stays fresh without you remembering to run anything.
- **Bring your own model** — OpenAI, a Claude subscription through the `claude` CLI, or a fully offline local mode; embeddings from OpenAI or an on-device model.
- **Local-first** — all data and keys stay in one folder on your machine; **nothing is ever written back to your sources**.
- **Data retention** — auto-purge of old raw documents and a type-to-confirm full reset, both under **Settings → Data**.
- **Audit log** — a paginated record of every harvest event, so you can see exactly what was fetched and when.
- **Runs itself** — starts from a desktop icon, stops after 30 idle minutes, and updates by re-running setup.

---

## Install

Setup installs **[uv](https://docs.astral.sh/uv/)** for you if it's missing, and uv brings its own Python 3.11+. **Node.js 18+** is only needed if you build the web app yourself (clone or `main.zip`); the release download ships it prebuilt.

| | |
|---|---|
| **One-line install** (recommended) | macOS / Linux: `curl -fsSL https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.sh \| sh`<br>Windows (PowerShell): `irm https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.ps1 \| iex`<br>Installs the prebuilt release into `~/.mnemify/app`, adds `mnemify` to `~/.local/bin`, registers MCP with detected agents, and starts the app. No git or Node.js needed. |
| **Download a release** | Grab `mnemify-vX.Y.Z.zip` from the [latest release](https://github.com/mnemify-ai/mnemify/releases/latest), unzip it somewhere permanent, then `sh setup.sh` in that folder (Windows: double-click `setup.bat`). No Node.js needed. |
| **Clone** | `git clone https://github.com/mnemify-ai/mnemify && cd mnemify && sh setup.sh`<br>Windows: clone it, then double-click `setup.bat`. Needs Node.js 18+. |
| **Download `main.zip`** | [`main.zip`](https://github.com/mnemify-ai/mnemify/archive/refs/heads/main.zip) → unzip → `sh setup.sh` in the unzipped folder (Windows: double-click `setup.bat`). Needs Node.js 18+. |
| **Developers** | Two terminals, hot reload: `cd backend && uv sync && uv run mnemify up --reload --no-browser` and `cd frontend/web && npm install && npm run dev` → <http://localhost:5173>. |

Setup installs the backend, builds the web app (or uses the prebuilt one from a release ZIP), creates a **Mnemify** icon (macOS: `~/Applications`, so Launchpad and Spotlight find it; Linux: your app menu; Windows: Start Menu), asks whether to add one to your Desktop too (macOS and Windows), and opens the app on <http://127.0.0.1:8783>. The first run needs an internet connection to download the Python packages.

On macOS, the first time you open the Mnemify icon, macOS may ask to let Mnemify access the folder you installed it in (Documents, Desktop or Downloads). Click **Allow**: Mnemify runs from that folder. If you clicked Don't Allow, turn it back on under System Settings → Privacy & Security → Files & Folders → Mnemify.

On Windows, double-clicking `setup.bat` is fine. It runs PowerShell with `-ExecutionPolicy Bypass` for that one process only — nothing in your system settings is read or changed.

## Start and stop

Click the **Mnemify** icon, or run `sh mnemify.sh` (Windows: `mnemify.bat`) from the repo folder. If it's already running, it just opens the browser again.

Mnemify stops itself after 30 idle minutes — change that, or quit it now, under **Settings → General**. From a terminal: `cd backend && uv run mnemify stop`.

## Where your data lives

Your harvested documents, the compiled map, your settings and your keys live in one per-user folder **outside this repo**:

| | |
|---|---|
| macOS | `~/Library/Application Support/Mnemify` |
| Windows | `%LOCALAPPDATA%\Mnemify` |
| Linux | `~/.local/share/mnemify` (or `$XDG_DATA_HOME/mnemify`) |

To put it somewhere else, set the `MNEMIFY_HOME` environment variable before launching. It must be set in every shell (or shortcut) that starts Mnemify, so add it to your shell profile:

```sh
# macOS / Linux — e.g. in ~/.zshrc or ~/.bashrc
export MNEMIFY_HOME="$HOME/mnemify-data"
```

```powershell
# Windows (PowerShell) — persists for your user account
[Environment]::SetEnvironmentVariable("MNEMIFY_HOME", "D:\mnemify-data", "User")
```

The folder is created on first launch. The repo folder holds nothing but code: deleting it, replacing it with a fresh download, or moving it never touches your data.

## Updating

With the one-line installer:

```sh
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.sh | sh -s -- --update
```

```powershell
# Windows (PowerShell)
$env:MNEMIFY_UPDATE='1'; irm https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.ps1 | iex
```

From a manual download or git clone:

1. Get the new code — unzip a newer [release](https://github.com/mnemify-ai/mnemify/releases/latest) over the folder, `git pull`, or unzip a fresh [`main.zip`](https://github.com/mnemify-ai/mnemify/archive/refs/heads/main.zip).
2. Run `sh setup.sh` again (Windows: `setup.bat`).

That's the whole update story. Setup is idempotent, and your data lives elsewhere, so nothing is lost.

## Connect your sources

Open **Build → Sources**. Mnemify harvests **Notion**, **Confluence**, and **Obsidian**, and each connect wizard walks you through pasting a token, validating it, and choosing what to harvest:

- **Notion** — an internal integration token, shared with the pages you want.
- **Confluence** — your Atlassian email plus an [API token](https://id.atlassian.com/manage-profile/security/api-tokens).
- **Obsidian** — the path to your vault. No token at all.
- More will be added soon.

Nothing here needs a file edited. Tokens are written to your data folder, readable only by you, and never to the repo.

Then run a **harvest**, then a **compile**, and the home page turns into a living map of everything you've worked on. (Until you compile, it shows the connect → harvest → compile onboarding screen.) How long it takes depends on the size of your sources and on API latency more than on your hardware: our own first run over ~700 Confluence pages harvested in about 1.5 minutes and compiled in about 6.5 minutes with OpenAI. After that results are cached and later runs are much faster.

## AI models

The **Compile** step and **Chat** need a language model. You have three options, and Mnemify picks up whichever you have. Set keys under **Settings → AI & Models**:

- **OpenAI** (recommended) — set `OPENAI_API_KEY`. This is the default mode and the one we run day to day. Also provides the embeddings (multilingual, best map quality). Cost is small: our first compile of ~700 Confluence pages used about 1.8M input and 0.4M output tokens, roughly $0.40 at current `gpt-6-luna` list prices (under $1 on the previous `gpt-5.6-luna`), plus a few cents of embeddings. Recompiles reuse cached results and cost a fraction of that. Local mode is free.
- **Claude Code** — if the `claude` CLI is installed and logged in, Mnemify detects it automatically and can use your Claude subscription for compile and chat, no API key needed. An Anthropic API key (`ANTHROPIC_API_KEY`) works too. Anthropic has no embeddings API, so with no OpenAI key Mnemify asks before your first compile whether to run a small embedding model on your computer instead (a one-time ~67 MB download, English-only, regions group a little more coarsely).
- **Local** — compiles deterministically with no key and no network. Good for a first look; the map is much better with a real model.

Embeddings (what groups notes into regions) come from OpenAI when an `OPENAI_API_KEY` is set, and otherwise from the on-device model once you agree to the download. Switch between them any time under **Settings → AI & Models → Embedding model**; a change takes effect on the next recompile from scratch.

## What it does (and doesn't)

Mnemify is **read-only**. It never edits Notion, Confluence, or any other source, and it never creates tasks or writes comments back. Your source pages stay the system of record; Mnemify is the map on top of them.

On top of the semantic map, Mnemify pulls out **attention signals** straight from your content — todos, risks, decisions, open questions, owners, and recent changes — and rolls them up into an urgency score for every region and topic. Flip the map into the **Burning** overlay and the same terrain is tinted by what needs attention, without the geography changing under you. Clicking a region or tag shows its summary, active documents, and every signal behind it, each linked back to the source page.

**Chat** works over the compiled map rather than over raw documents: it starts from regions, topics, entities, and attention signals, then cites only the source passages it needs to ground an answer. That keeps context small and fast, and it's the same compact context Mnemify can hand to your other AI tools.

## Coming next

- [ ] **You decide the regions** — **pin**, **rename**, **split**, or **merge** regions and have the compiler respect *your* structure, not only HDBSCAN's.
- [ ] **Real World map** — project your knowledge onto **cities**, **districts**, and **streets**, and explore documents **street-view style**.
- [ ] **Sync between sources** — push selected information from one source to another, e.g. a **Notion** decision into a **Confluence** page.
- [ ] **More connectors** — **Jira**, **Slack**, **Gmail**, and **Google Meet Notes** are built and tested; they ship once the wizards are polished.

---

## Contributing

Issues and pull requests are welcome. [`AGENTS.md`](AGENTS.md) is the orientation guide for anyone working on the code, and each package has its own README ([`backend/`](backend/README.md), [`frontend/`](frontend/README.md)) with setup, commands, and tests.

## License

[MIT](LICENSE) — open source. Use it at work, modify it, redistribute it, and build products on top of it. Just keep the copyright notice.
