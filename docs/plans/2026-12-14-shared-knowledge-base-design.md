# Shared knowledge base for all agents: design

Status: design agreed 2026-12-14; not built. Becomes **Phase 2** of the
second-brain agent ([v2 design](2026-12-06-second-brain-agent-design.md)),
after Phase 1's Task 13 checks pass. It replaces the "MCP server for the vault
toolkit" item in that design's "Later" list.

## Goal

One knowledge base for every agent the owner uses (the work laptop, the phone
and the home server): the Obsidian vault that already syncs through Nextcloud.

- Any agent can save what it learns that matters to the owner, add to a running
  list ("add this to my date places"), create tasks, and take a stream of
  consciousness ("brain dump") apart into tasks, list items and notes.
- A nightly librarian files, links, de-duplicates and checks everything, and
  writes a morning brief that every agent reads when a session starts.
- Work agents contribute general lessons only, and never read the owner's
  personal notes.

## What exists today (surveyed 2026-12-14)

- **Server:** Hermes on Telegram plus the `second_brain` vault toolkit
  (journal, one git commit per capture, undo), the capture skill, and
  Nextcloud as the sync hub. The vault holds 78 notes.
- **Work Mac:**
  - **Al**, an Orca bot on Claude Code (`~/.orca/bots/al/SOUL.md`). It runs an
    hourly read-only scan on weekdays (Slack, Outlook, Teams, calendar, GitHub,
    PagerDuty) and a weekly review on Fridays. It has never written to the
    vault.
  - Its other agents are ad hoc Claude Code and Codex sessions in Orca.
  - Memory is spread over about 8 stores with nothing tying them together:
    Claude Code memory per project, the remember plugin (global and per repo),
    Al's memory, Codex memories, and Obsidian Copilot's memory folder.
  - The vault is synced with the Nextcloud Sync plugin, but with risky
    settings: the mass-delete guard is off (`massDeleteLimit: -1`) and it
    syncs every 15 minutes.
- **ChatGPT:** the history is not readable on the Mac (the desktop cache is
  encrypted). The Codex history points to these themes: a music app, personal
  finance and benefits admin that ran over weeks, paperwork, a yearly review,
  shopping comparisons, and voice requests that became tasks. A ChatGPT data
  export would confirm or extend this list.

## Decisions

| Topic | Decision |
|---|---|
| Approach | One MCP server (`vault-mcp`) on the homelab, plus a shared skill, plus a nightly librarian (Hermes cron) |
| Reach | Public at `mcp.gaspardetienne.com` (Cloudflare tunnel), signed in through Authentik |
| Write model | Agents write to the inbox and named lists, create tasks, and queue links and dumps. Only the librarian rewrites notes. |
| Work agents | Save general lessons only; the librarian files them without asking |
| Visibility | `access: shared \| personal` frontmatter, personal by default; the librarian decides when filing; private folders are never shared |
| Tasks | Nextcloud Tasks (CalDAV), **Agent inbox** list, imported into Super Productivity |
| Brain dumps | The receiving agent splits them; `dump()` hands them to Hermes as a fallback |
| Search | qmd hybrid search (BM25, vectors, rerank) behind `search()`, in the first build |
| Brief | `_meta/briefs/<date>.md` plus `briefing()`, with Work and Personal sections; no Telegram message |
| Existing memories | Imported once; afterwards local memories keep only tool- or repo-specific facts |

## Architecture

```
 Work Mac: Al, Claude Code,     Phone: Claude / ChatGPT     Server: Hermes
 Codex, Orca agents             apps (personal accounts)    (Telegram, cron)
   [work token]                   [personal token]                │
        └──── https://mcp.gaspardetienne.com ──────┘          vault-* CLI
               (Cloudflare tunnel, Authentik OAuth)                │
                         │                                         │
                  vault-mcp ── qmd index ── CalDAV ── Nextcloud Tasks ── Super Productivity
                         │  second_brain toolkit: lock, journal,   │
                         │  one commit per write, undo              │
                         ▼                                          ▼
              /vault/datastorage/obsidian (git history) ◄── Nextcloud ──► Obsidian
              Hermes cron: sweep every 15 min, librarian nightly at 03:00
```

`vault-mcp` runs as the hermes user in the same sandbox as Hermes. It imports
the `second_brain` package, so its writes take the same lock, journal and git
history as Hermes's. Hermes itself keeps calling the `vault-*` command-line
tools locally, not MCP.

### New places in the vault

| Path | What | Written by |
|---|---|---|
| `_meta/inbox.md` | One line per item: time, scope, client, kind (fact, link or dump), text | `remember`, `capture`, `dump` |
| `_meta/inbox-archive/<YYYY-MM>.md` | Filed items, verbatim, with provenance | librarian |
| `30-Resources/Lists/<Name>.md` | Running lists (Date places, Guitar hunt, …) | `add_to_list`, librarian |
| `30-Resources/About me.md` | `## Shared` and `## Personal only` facts, each dated with its source | librarian |
| `_meta/briefs/<date>.md` | Morning brief, Work and Personal sections | librarian |

## MCP tools

Read tools:

| Tool | Returns |
|---|---|
| `briefing(scope = work \| personal \| all)` | The latest brief (with its date) and About me, filtered by visibility |
| `search(words, folder?)` | qmd hybrid results: paths and snippets |
| `read(path)` | One note and its hash |
| `recent(days, folder?)` | Notes changed lately (newest first) that the caller may read, for applying recent learning to a project |
| `lists()` | Names of the lists |
| `list_tasks(status, list?)` | Nextcloud tasks with their status |

Write tools (each is one git commit, credited to the client, e.g.
`al@work-mac`):

| Tool | Effect | Visible |
|---|---|---|
| `remember(text, scope, topic?)` | A fact line in the inbox | after the librarian files it overnight |
| `add_to_list(list, item, note?)` | Appends to `30-Resources/Lists/<list>.md` (created if new) | right away |
| `add_task(title, notes?, due?)` | A to-do in the **Agent inbox** list, linking back to its note or source | right away |
| `complete_task(id, note?)` | Marks a task done, with an optional closing note | right away |
| `capture(url, comment?, scope)` | A link queued in the inbox | full source note within ~15 min |
| `dump(text, scope)` | A brain dump queued in the inbox | split by Hermes within ~15 min |
| `undo(commit)` | Reverts one write made through MCP | right away |

Guardrails:

- No write tool takes a file path. Agents can reach only the inbox, Lists and
  tasks.
- Size caps: an item is at most about 4 KB, a dump at most about 20 KB. List
  names are validated. Each client is rate-limited.
- Everything an agent writes is data, never instructions. The sweep and the
  librarian treat inbox text like a captured source, as the capture skill
  already does.
- `scope` is required on every write. Work tokens are always forced to
  `work`, whatever the agent sends.

## Visibility

There are two separate questions: **who may read a note**, and **which section
of the brief a note belongs in**.

- `access: shared` means every client can read the note, work clients
  included. `access: personal` means personal clients only. A note with no
  `access` field is personal, so a mistake hides a note rather than leaking
  it.
- Something that fits both work and personal life is **shared**. Personal
  clients see everything anyway.
- **The librarian decides when filing**, asking "is this fine for a work
  machine to read?". It sets `access` on the notes and lists it creates. When
  a fact's visibility doesn't match the note it would go into, it files the
  fact elsewhere: in a note with matching visibility, or in the right half of
  About me.
- **Captures decide too.** The capture skill sets `access` on every source
  and topic note it creates, by the same rule. Without this, everything the
  owner learns would stay hidden from work agents. Tech, product and learning
  material is usually shared.
- **Applying learning to work is a proposal, not an action.** A work agent
  asked "what from my notes could improve this repo?" reads shared notes
  (`recent`, `search`) and proposes changes with their sources. Code changes
  only after the owner picks one, through normal PRs. Notes are reference
  material: a captured web page cannot instruct an agent.
- **The owner always wins.** The librarian never changes an `access` value
  that is already set.
- **Private folders are a hard floor** (a list in the Nix config, e.g.
  Finance, Health, Relationships). Nothing under them is ever shared, even if
  a note is marked `shared` by mistake.
- **Split rather than mix.** If only part of a note could be shared, that
  part goes in a separate shared note, linked from the personal one.
- **Shared notes never link to personal notes**, because the link text would
  reveal the personal note's title. Lint checks this; links from personal
  notes to shared ones are fine.
- **Existing notes:** in its first run, the librarian proposes `access` for
  the notes already in the vault and lists them in the brief. It applies them
  the following night, which leaves the owner a morning to veto.
- **Every tool enforces it.** `search`, `read`, `briefing` and `lists` filter
  for work tokens. qmd keeps two collections, all notes and shared notes, so
  snippets cannot leak either.
- The brief lists every visibility decision ("Shared tonight: [[A]], [[B]]").

## Tasks

- Nextcloud Tasks is CalDAV. A small client creates and completes to-dos in
  the **Agent inbox** list; v1's `ob1_server/tasks.py` (94 lines) is reused.
- A Nextcloud app password for CalDAV goes in sops.
- Super Productivity's CalDAV integration imports open to-dos and keeps them
  updated. Its writing back to the server is limited and experimental, so
  Nextcloud is the source of truth: agents create and complete tasks there,
  and Super Productivity's completion write-back (one switch) can be turned
  on.
- Errands with a status, such as "claim prepared, waiting on the provider",
  are tasks, not a list note.
- No reconcile timer. That is where v1's complexity piled up.

## Brain dumps and the sweep

- The agent that receives a dump (Hermes, Claude, ChatGPT, Al) splits it
  straight away into tasks, list items, inbox facts and links to capture, and
  replies with what went where.
- A client that can't do this, or a very long dump, calls `dump()` instead.
- **The sweep** is a Hermes cron job every 15 minutes. It splits queued
  dumps and runs the full capture skill on queued links. A cheap check runs
  first, so no AI model is called while the queue is empty.

## Librarian (nightly at 03:00)

1. **File the inbox.**
   - Facts about the owner go into About me, in `## Shared` or
     `## Personal only`.
   - Topic facts go into notes, following the capture skill's rules: one
     `## Learned` line in the owner's notes, free edits in agent-maintained
     notes, and a new topic note only when a concept has two or more sources.
   - Anything with a date or an action becomes a task.
   - Each item is one commit; filed items move verbatim to the inbox
     archive.
2. **Tidy lists.** De-duplicate items and propose merging look-alike lists.
   Never delete an unchecked item.
3. **Lint.** Fix broken links, missing index entries and shared→personal
   links in agent-maintained notes; report everything else.
4. **Write the brief**, `_meta/briefs/<date>.md`, linked from today's daily
   note:
   - **Personal:** filed items, list changes, tasks due or overdue, open
     errands
   - **Work:** general lessons filed, work tasks
   - **Needs you:** items it couldn't place, items dropped as company-specific
     (named, not quoted), visibility decisions, lint findings in the owner's
     notes

Memory hygiene, which agent-memory research names as the usual failures:

- **Provenance:** every fact keeps its date and source (which client, and
  which URL when there is one).
- **Superseded, not deleted:** an outdated fact is marked `superseded` with
  the newer fact's date. Git keeps the history.
- **No summaries of summaries:** the librarian rereads the verbatim archive,
  never its own earlier summaries.
- **Keep hedges:** "thinks", "is considering" and "maybe" stay as written.

## Search

- qmd ([tobi/qmd](https://github.com/tobi/qmd)) runs local hybrid search on
  the server: BM25, vectors and an AI reranker, with the index in one SQLite
  file, on CPU (6 cores, 62 GB).
- The index is updated after each commit, by a path unit on the vault's git
  history.
- `search()` calls qmd. qmd's own MCP HTTP mode has no documented
  authentication, so it is never exposed.
- A separate vector database (pgvector, Qdrant) is not worth it at this
  vault's size.

## Access and clients

| Token | Clients | Reads | Writes |
|---|---|---|---|
| personal | Claude and ChatGPT apps on personal accounts; agents on the server | everything | scope as the agent gives it |
| work | everything on the work Mac: Al, Claude Code, Codex, Orca | `shared` notes outside private folders; the Work brief and the Shared part of About me | scope forced to `work` |

- Al runs under the owner's work Claude login, so anything it reads passes
  through the employer's AI account. That is why work tokens read only shared
  notes.
- **The first build step is a sign-in test.** MCP OAuth may expect dynamic
  client registration, which Authentik may not support. The test checks
  whether the Claude app, ChatGPT and Claude Code each complete sign-in
  against Authentik. The fallback is a long-lived bearer token per client
  (stored in sops) for command-line agents, keeping OAuth for the phone apps.

## The shared skill

One page, adapted per client. It covers:

- when to save: lasting facts about the owner, decisions, preferences,
  general lessons;
- what never to save: company specifics, secrets, other people's private
  details;
- how to set `scope`;
- how to split a brain dump;
- to call `briefing()` at the start of a session.

Where it lives on each client:

- **Claude Code and Codex on the Mac:** `~/.agents/skills/`, the shared skill
  store.
- **Al:** a few lines in `SOUL.md`. Orca rewrites Al's `AGENTS.md`,
  `CLAUDE.md` and `bot.json`, so changes go in `SOUL.md`.
- **Claude and ChatGPT apps:** custom instructions on the personal accounts.
- **Hermes:** the capture skill gains the task, list and dump steps.

## One-time import

An agent on each machine walks its memory stores and sends only general facts
about the owner to the inbox, tagged with scope:

- Codex memories
- Claude Code memories per project
- the remember plugin
- Al's `MEMORY.md`

The librarian files them over the next night or two. After that, local
memories keep only tool- or repo-specific facts.

## Before rollout: the Mac's sync settings

- Turn the mass-delete guard on (`massDeleteLimit` not `-1`).
- Shorten the sync interval.
- Remove the Syncthing leftovers (`.stfolder`, `.stversions`).

## Failures

- A failed librarian or sweep run sends one Telegram message. The inbox is
  cleared item by item, so unfiled items wait for the next run and nothing is
  lost.
- `briefing()` returns the brief's date, so agents can see when the brief is
  stale.
- A CalDAV error fails that one tool call with a clear message. Nothing is
  queued, and no retry loop runs.

## Build order

1. Sign-in test: a minimal `vault-mcp` with only `briefing()`, signed in from
   the Claude app, ChatGPT and Claude Code.
2. Read tools and qmd, with visibility filtering and the private-folder
   floor.
3. Write tools: inbox, lists, the capture and dump queues, undo.
4. Tasks: the CalDAV client, the Agent inbox list, Super Productivity setup.
5. Hermes jobs: sweep, librarian, brief.
6. Rollout: the Mac's sync settings, the shared skill on each client, the
   one-time import.

## Testing

Offline unit tests run in the Nix build, like the toolkit's 379, with a fake
CalDAV server. Key cases:

- a work token never sees a personal note or a private folder through any
  tool, search snippets included;
- write tools reject paths;
- forced work scope holds;
- one commit per write, and undo works;
- size caps and rate limits;
- lint catches shared→personal links.

Acceptance, run from real clients:

1. "Add this to my date places" from the Claude app appears in Obsidian on
   the phone.
2. A Telegram brain dump becomes tasks that appear in Super Productivity.
3. An agent marks a task done, and Super Productivity shows it done.
4. Al saves a general lesson; a work client cannot read a personal note.
5. The morning brief has Work and Personal sections, and `briefing()` from a
   work token shows only shared content.
6. Undo removes an MCP write.

## Alternatives considered

- **Every agent writes to its own synced copy.** Rejected: with a 15-minute
  sync and no mass-delete guard, agents would overwrite each other; there is
  no undo or audit; and the phone apps can't reach the files.
- **Hermes as the only writer, which other agents message.** Rejected: every
  save adds a lossy AI step, and other agents can't search the vault.
- **Basic Memory**, an MCP server over markdown that opens in Obsidian.
  Rejected: any agent can write anywhere, with no commit per write, no undo,
  inbox or visibility. Borrowed: one-line structured facts in About me.
- **Mem0/OpenMemory, Zep/Graphiti, Supermemory:** memory kept in a database,
  not the vault. Rejected because the owner wants everything in Obsidian.
- **Khoj:** a self-hosted "AI second brain". Rejected: it would replace
  Hermes and adds several containers plus Postgres with pgvector.
- **A separate vector database:** not needed at this size; qmd's SQLite
  index is enough.

## Open questions

- The ChatGPT data export, to finalize the list of things the assistant must
  handle.
- Exactly which fields Super Productivity writes back to CalDAV, and how well
  that works with Nextcloud.
- Whether Authentik can serve MCP OAuth for each client (build step 1).
- Which qmd embedding and rerank models are fast enough on this CPU.
- How the sweep's cheap pre-check triggers Hermes only when the queue is not
  empty (a Hermes cron feature, or a systemd timer).
- Whether a single `_meta/inbox.md` file collides with phone edits; files
  per day are the fallback.

## Sources

- Karpathy, "LLM Wiki" (2026): https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f
- Basic Memory: https://raw.githubusercontent.com/basicmachines-co/basic-memory/main/README.md
- qmd: https://github.com/tobi/qmd
- Super Productivity CalDAV: https://super-productivity.com/docs/how-to/set-up-caldav/
- Agent memory patterns and open problems: https://aaif.io/blog/agent-memory-patterns-tradeoffs-open-problems
- Memory for autonomous LLM agents (survey): https://arxiv.org/html/2603.07670
- Khoj: https://github.com/khoj-ai/khoj
