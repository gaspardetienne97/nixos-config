# Second-brain agent v2: design

Date: 2026-12-06. Replaces the v1 knowledge agent (`docs/knowledge-agent.md`).

## Goal

Send Hermes an article, video, PDF or thought, and it keeps the Obsidian vault
up to date: a source note, plus the idea woven into the notes it relates to.
Hermes is also a general assistant (chat, web research, reminders, deal
monitoring), reachable on Telegram and at `agent.gaspardetienne.com`.

## Why v1 is replaced

- 5 real captures, all on setup day (2026-09-27); since then only empty weekly
  reviews. The WhatsApp bridge is crash-looping (logged out).
- Most of the code served tasks and email (OB1, CalDAV broker, reconcile
  timer, Gmail digests), not learning.
- Captures were standalone summaries in `00-Inbox`, filed by hand, never
  linked to existing notes.

## Decisions

| Topic | Decision |
|---|---|
| Agent runtime | Hermes Agent (keep), rewritten `hermes.nix` |
| Approach | A: Hermes + a small vault toolkit (CLI tools the agent calls) |
| Channels | Telegram bot + Hermes web dashboard (Chat tab) |
| Model | ChatGPT Plus (`openai-codex` OAuth), already signed in |
| Vault autonomy | Edit and link existing notes; every capture is one git commit |
| Layout | Woven into the existing PARA folders |
| Scope | Capture, answer from the vault, weekly recap, general assistant, reminders, deal monitoring |
| Sync | Nextcloud (External Storage mount of the vault); Syncthing removed |
| Removed | OB1 + its Postgres DB, CalDAV broker, `ka-reconcile`, Gmail/Calendar access, WhatsApp bridge, Ollama classifier models, Syncthing |

## Architecture

```
Telegram ──┐                           ┌─ Sources/<date> <title>.md (one per capture)
           ├─> Hermes (ChatGPT Plus) ──┤
Website  ──┘  agent.gaspardetienne.com └─ PARA notes, appended/edited + [[links]]
  (Hermes dashboard, Authentik OIDC)          │
                                       git commit per capture ─> Nextcloud ─> devices
```

- Vault stays at `/vault/datastorage/obsidian`. **Nextcloud replaces
  Syncthing** (decided 2026-12-06): the vault is a Nextcloud External Storage
  (local) mount `/Obsidian` for my account. Devices: Remotely Save (WebDAV) on
  the phone, the Nextcloud desktop client on the Mac.
- Nextcloud does not notice files written behind its back, so every
  `vault-commit`/`vault-undo` touches a request file; a systemd path unit runs
  `occ files:scan` on the mount (plus a 15-minute safety timer).
- The vault is versioned with git, but the git directory lives outside it
  (`/var/lib/hermes/second-brain/vault.git`, `core.worktree` = the vault), so
  nothing git-related reaches Nextcloud or devices. Backed up by restic with
  the rest of `/var/lib/hermes`.
- Pattern adapted from Hermes' bundled `llm-wiki` skill (Karpathy's LLM Wiki):
  immutable sources, agent-maintained topic notes, `index.md`, `log.md`, lint.
  We write our own skill for the PARA layout rather than enabling `llm-wiki`.

## Vault toolkit (Python package, offline tests run in the Nix build)

| Tool | Does |
|---|---|
| `vault-extract <url\|file>` | Article (Trafilatura, Readability fallback), YouTube (see below), PDF (PyMuPDF). Raw text saved to `/var/lib/hermes/raw/<id>.md` (not synced). |
| `vault-search <query>` | Text search over the vault + `_meta/index.md` |
| `vault-read <path>` | Returns content + a content hash |
| `vault-write` | Create / append section / replace (agent-owned notes only). Refuses if the file's hash changed since it was read. Path allowlist. |
| `vault-commit <message>` | One commit per capture; prints the short hash |
| `vault-undo <hash>` | `git revert` of that commit |
| `vault-lint` | Orphans, broken links, notes missing from the index (report only) |
| `web-read <url>` | Trafilatura page extraction for research; Firecrawl keyless as a fallback |

### YouTube extraction (v1 hit rate limits)

v1 called yt-dlp twice per video and fetched both `en` and `en-orig` (the same
file), and the Whisper path downloads audio, which YouTube bot-checks.

1. `youtube-transcript-api` (nixpkgs 1.2.4): one request. Measured 1.4 s for a
   218-line transcript from this server.
2. yt-dlp (latest), one call: metadata + chapters, captions if step 1 found
   none, one language only, `--sleep-subtitles`.
3. No captions at all: audio via yt-dlp + `bgutil-ytdlp-pot-provider`
   (nixpkgs 2.0.2) for PO tokens, then faster-whisper.
4. On 429 / bot check the tool exits 3; the agent schedules a one-shot Hermes
   cron job to retry (30 min, 2 h, 8 h) and says so instead of failing.
   The PO-token provider (step 3) is only added if acceptance testing shows
   caption-less videos getting bot-checked.

No logged-in cookies (account bans), no paid transcript API unless blocks
persist.

## Capture flow

1. Extract (above). Telegram voice notes use Hermes' speech-to-text.
2. Source note `Sources/YYYY-MM-DD <title>.md`: summary, key points, notable
   quotes (timestamps for video), my comment if I added one, `topics:` links.
   Plain thoughts go into today's note `Periodic Notes/Daily/YYYY-MM-DD.md`
   under the template's existing `## Quick Captures` heading (created from
   `Templates/Daily Note.md` if the day's note does not exist yet).
3. Weave in: read `_meta/index.md`, search, then
   - notes I wrote: append a bullet + `[[source]]` under `## Learned` at the
     end; never rewrite my prose;
   - notes the agent created (`maintained_by: agent`): may restructure, notes
     contradictions (`contradictions:` frontmatter);
   - new topic note in `30-Resources/` once a topic has 2+ sources;
   - update `_meta/index.md`, append `_meta/log.md`.
4. `vault-commit`, then reply on Telegram with what changed and `undo <hash>`.

Writable: `Sources/`, `Periodic Notes/`, `10-Projects/`, `20-Areas/`,
`30-Resources/`, `_meta/`. Read-only: `.obsidian/`, `Templates/`,
`40-Archive/`, everything else.

Questions ("what did I learn about X?") read the index and notes and answer
with `[[links]]`; filed as a note only when I say "save that".

## General assistant

- Search: self-hosted SearXNG on 127.0.0.1 (`services.searx`, `SEARXNG_URL`).
- Reminders and scheduled jobs: Hermes cron, delivered to Telegram.
- Deal monitoring: `deal-watch` skill, watchlist in
  `/var/lib/hermes/deals/watchlist.yaml` (item, max price, condition, sources,
  expiry 60 days), seen-items store to avoid repeat alerts.

| Source | How | Check |
|---|---|---|
| eBay | Official Browse API (free dev account, app token), `sort=newlyListed` | 30 min |
| Slickdeals, Reddit deal subs | RSS / JSON feeds | 1 h |
| Amazon | CamelCamelCamel price-drop feeds per product | 3 h |
| Craigslist | HTML search page (`cl-static-search-result`; RSS returns 403), jitter, back off 24 h on 403 | 2 h |
| Facebook Marketplace | I share a listing; agent judges it against eBay and web prices | on demand |

## Security

One sandbox for Telegram, dashboard and cron (systemd hardening):

| Allowed | Blocked |
|---|---|
| Internet | Home dir, `nixos-config`, `/etc`, other services' data |
| Writes: own state dir + the vault folders above | `sudo`, `systemctl`, own `config.yaml` (read-only) |
| Own tools in a scratch workspace | Secrets other than its own (ChatGPT, Telegram, eBay, Firecrawl) |

- Telegram: allowlist of my user ID.
- Dashboard: Caddy + homelab services registry, Authentik OIDC
  (`dashboard.oauth.self_hosted`). Hermes accepts any user the IdP
  authenticates, so the Authentik application is bound to my account only.
- Approvals: manual on chat (Telegram buttons / dashboard prompt); denied for
  cron.

## Rollout

0. Snapshot the vault, `git init`, commit "before agent v2". Dump the `ob1`
   database to a file, then drop it.
1. Phase 1: Telegram + capture flow (article, YouTube, PDF, thought), commits,
   undo. Migrate the 5 v1 captures into `Sources/` and weave them in.
2. Phase 2: answers from the vault, weekly recap (+ lint findings), website.
3. Phase 3: SearXNG, `web-read`, reminders, deal monitoring.

Each phase ends with an acceptance checklist run from Telegram: article, long
video, video without captions, PDF, thought, undo, and an edit conflict (edit
a note on the phone while the agent writes it).

Failures (YouTube block, eBay errors, Craigslist 403) reach Telegram once,
not on every retry. `docs/knowledge-agent.md` is rewritten for v2.

## Later

- `qmd` hybrid local search, once the vault outgrows `index.md` + text search.
- Proactive feeds: `rss-feeds`/`blogwatcher` to suggest posts worth capturing.
- MCP server for the vault toolkit (option B) so Claude Code / the Claude app
  can use the vault.
- **Facebook Marketplace monitoring (experiment).** A headless browser logged
  into a separate throwaway Facebook account, checking a few searches a couple
  of times a day. It's fragile, breaks Facebook's terms, and may get that
  account banned, so don't build it until the rest works.
