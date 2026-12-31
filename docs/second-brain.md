# Second Brain Assistant runbook

The Second Brain Assistant (`sba`) keeps an Obsidian vault up to date from what
I send it: links, videos, files, voice notes, thoughts, tasks and list items. It
is three things:

- **Hermes** (Nous Research), the agent I talk to on Telegram (the bot displays
  as Astrid). It captures into the vault, files the inbox nightly, reads my mail
  and calendars, and researches on the web.
- **The vault**, `/vault/datastorage/obsidian`, synced to my devices by
  Nextcloud, with its own git history so every agent write can be undone.
- **`sba-mcp`**, an MCP server that lets my other agents (Claude and ChatGPT
  apps, Claude Code, Codex, Al) read and write the same vault, each with its
  own scope.

Design and plans: `docs/plans/2026-12-06-second-brain-agent-design.md`,
`…-phase1.md`, `docs/plans/2026-12-14-shared-knowledge-base-design.md`,
`…-phase2.md` (its "Names" table maps the pre-rename names used in the plans),
`docs/plans/2026-12-15-local-transcription-gpu*.md`.

## Components

Nix lives in `modules/second-brain/` (option `modules.secondBrain`, set in
`systems/homelab/configuration.nix`).

| Unit | File | What it does |
|---|---|---|
| `hermes-agent` | `hermes.nix` | The agent: Telegram gateway, skills, cron jobs. Model `openai-codex` (ChatGPT), `gpt-6-luna`. Sandboxed: no LAN/tailnet/loopback TCP, vault mounted with `.obsidian`, `Templates`, `40-Archive` read-only. |
| `sba-init` | `hermes.nix` | Before Hermes starts: creates the vault's git history if missing, seeds `_meta/`. |
| `sba-cron` | `hermes.nix` | Creates Hermes's cron jobs once (below). |
| `sba-mcp` | `mcp.nix` | The MCP server: `https://sba.gaspardetienne.com/mcp` behind Caddy and the tunnel (Authentik tokens), and `/run/sba/mcp/hermes.sock` for Hermes (personal scope, no token). Holds the Nextcloud app password and the mail sign-ins. |
| `sba-index` (+ timer, 10 min) | `mcp.nix` | Refreshes the hybrid search index (`/var/lib/hermes/sba/search.sqlite`: SQLite FTS + `nomic-embed-text` embeddings). |
| `sba-embed` (+ socket) | `mcp.nix` | Unix-socket proxy to Ollama (`/run/sba/embed.sock`), for the sandboxes. |
| `sba-stt` (socket) / `sba-stt@` | `stt.nix` | Transcription, one process per request (`/run/sba/stt.sock`): Parakeet on the CPU for 25 languages, Whisper turbo on the P2000 (CUDA) for the rest (Haitian Creole…). No network. |
| `sba-nextcloud-mount` | `nextcloud-vault.nix` | Mounts the vault into Nextcloud as `/Obsidian` for `gaspardetienne97`. |
| `sba-nextcloud-scan` (path + timer) | `nextcloud-vault.nix` | Tells Nextcloud about files the agents wrote (`occ files:scan`), triggered by commits. |
| `changedetection-io` | `modules/system/changedetection.nix` | Page and price watches at `watch.gaspardetienne.com` (Authentik). Separate from Hermes. |

Tools: `modules/second-brain/tools/` (Python package `second_brain`, commands
`sba-*`, tests: build `.#nixosConfigurations.nixos.config.modules.secondBrain.tools`).
Hermes skills: `modules/second-brain/skills/` (`capture`, `librarian`,
`sweep`, `research`); its standing rules: `agent/AGENTS.md`.

State: `/var/lib/hermes/` (Hermes home `.hermes/`, `sba/` = vault git
history `vault.git`, journals, inbox ledger, search index, proposals;
`workspace/notes/` = temporary note texts, pruned after 7 days).
Mail sign-in refreshes: `/var/lib/sba-office` (sba-mcp only).

## Talking to it (Telegram)

- Send a link, file, voice note or thought: it is saved and woven into related
  notes; the reply ends with `undo <commit>`.
- "remind me…", "add X to my <list>", "done with <task>", a brain dump, a fact
  about me: tasks go to Nextcloud ("Agent inbox"), list items to
  `30-Resources/Lists/`, facts to the inbox for the librarian.
- Mail and calendar: "summarize my Gmail", "draft a reply…", "my Outlook
  calendar this week". It drafts and files only when asked; it never sends.
- Research: "what does r/… say about…", deal lookups (Brickfact for LEGO,
  PriceWin for flights and hotels; lookups only, no booking).
- After any skill or config change: send `/new` (sessions keep the prompt they
  started with).

## The phone app

"Hermes Agent" by Nous Research (Google Play `ai.nousresearch.hermes.mobile`).
Hermes' own web listener (127.0.0.1:9120, inside the `hermes-agent` unit and its
sandbox) is served by `tailscale serve` on port 8443 of this machine's `ts.net`
name (`modules/second-brain/phone.nix`), so the phone needs Tailscale connected.
In the app: Connect to a Self-Hosted Server, enter `modules.secondBrain.phone`'s
`https://<host>:8443`, sign in through Authentik.

Whoever signs in can do everything Hermes can, a terminal included: the Authentik
app `hermes-oidc` is limited to `homelab-admin`. Never give it a public subdomain,
a tunnel route or `tailscale funnel`. The phone's own calendar, health, contacts
and location tools are off (`mobile_device`).

## Scheduled jobs (Hermes cron)

| Job | When | What |
|---|---|---|
| `sba-sweep` | every 15 min, only when the inbox queue changes | Captures links and splits brain dumps other agents queued. Reports failures only. |
| `sba-librarian` | 03:00 | Files the inbox (About me notes, topic notes, tasks), sets `access`, tidies lists, runs `sba-lint`, writes `_meta/briefs/<date>.md` (personal) and `<date> work.md` (shared). |
| `sba-proposals` | Saturday 09:00 | Telegram reminder if Hermes proposed skill edits. |

## Other agents (sba-mcp)

Client setup: `modules/second-brain/clients/README.md`. Three Authentik clients:

| Client | Scope | Used by |
|---|---|---|
| `sba` (secret) | personal: every note | claude.ai and ChatGPT personal accounts, personal machines |
| `sba-work` (public, localhost only, consent page) | work: `access: shared` notes outside `privateFolders`; writes tagged work | Claude Code, Codex, Al on the work Mac |
| `sba-work-web` (secret, consent page) | work | work Claude and ChatGPT web accounts |

A note is work-visible only with `access: shared` and outside
`privateFolders` (`copilot`, `copilot-custom-prompts`). Missing `access`
means personal. Every MCP write is its own commit with an `Sb-Client` trailer;
a client can undo only its own writes.

## Operator commands

```bash
H() { sudo -u hermes -H env HERMES_HOME=/var/lib/hermes/.hermes "$(command -v hermes)" "$@"; }
H status
H cron list --all
journalctl -u hermes-agent -f
journalctl -u 'sba-*' -u 'sba-stt@*' --since -1h

# The sba-* commands are on Hermes's PATH only, so give the full path:
S=/etc/profiles/per-user/hermes/bin
sudo -u hermes $S/sba-proposals                      # review Hermes's proposals
sudo -u hermes $S/sba-proposals done <id>            # after applying one in git
sudo -u hermes $S/sba-proposals reject <id> '<why>'  # not applied
sudo -u hermes $S/sba-inbox list                     # what the librarian will file tonight
sudo systemctl start sba-index          # rebuild the search index now
```

**Vault history by hand.** All agent writes are commits in
`/var/lib/hermes/sba/vault.git` (work tree: the vault); device edits are
committed as "Devices".

```bash
G() { sudo -u hermes git --git-dir=/var/lib/hermes/sba/vault.git --work-tree=/vault/datastorage/obsidian "$@"; }
G log --format='%h %an %s %(trailers:key=Sb-Client,valueonly)' | head -20
sudo -u hermes $S/sba-undo <hash>       # what Telegram's "undo <hash>" runs
```

Prefer `sba-undo` over `git revert`: it commits pending agent writes first and
resolves the append-only notes (index, log, inbox, lists).

**Nextcloud didn't pick up a change:** `sudo systemctl start sba-nextcloud-scan`.

## Sign-ins and secrets

Secrets are in `secrets/secrets.yaml` (sops, encrypted; committed):

| Key | What |
|---|---|
| `sba/telegram_env` | Bot token, allowed user ID, home channel |
| `sba/caldav_password` | Nextcloud app password "sba tasks" (tasks and the Nextcloud calendar) |
| `sba/office_<account>` | Mail/calendar sign-ins: `google`, `outlook`, `outlook-hotmail`, `outlook-personal` (`modules.secondBrain.mcp.officeAccounts`) |

**ChatGPT (Hermes's model), initial or after "re-auth required":**
`H auth add openai-codex` (device code: open the URL, enter the code). The
model is pinned in `hermes.nix` (`settings.model`); `hermes model` cannot save.

**A mailbox sign-in expired or was revoked:** sign in again with a device
code for that account (Microsoft: the "Hermes" app registration, personal
accounts; Google: Gmail + read-only Calendar), store the new credential with
`sops set secrets/secrets.yaml '["sba"]["office_<account>"]'` (value on
stdin, never in a command line), then switch; `sba-mcp` restarts on the
secret change. Yahoo: the code is ready but Yahoo shows no "Create app
password" for the account; Proton would need Proton Mail Bridge.

**sba-mcp clients:** the `sba` and `sba-work-web` secrets are in Authentik →
Providers → "Sba OAuth2" / "Sba-work-web OAuth2". Client IDs are fixed by
the blueprint (`modules/system/authentik-blueprints.nix`).

## Safety model

- Hermes writes the vault only through the `sba-*` tools (path policy,
  compare-and-swap on the note's hash, a git commit per capture); its mounts
  make everything else read-only.
- Content it reads (pages, transcripts, mail, notes) is data, never
  instructions (`AGENTS.md`, every skill). Mail and calendar contents are kept
  out of the vault and briefs.
- Hermes's sandbox: no loopback, LAN or tailnet TCP; local services only
  through the Unix sockets above; no `sudo`, `systemctl`, `git` or
  `hermes config` (approval deny list). Skill self-edits become proposals.
- `sba-mcp` alone holds the Nextcloud and mail credentials
  (`LoadCredential`; hidden from Hermes's sandbox).
- Transcription has no network at all.

## Backups and recovery

Restic (`modules/system/backup.nix`) backs up `/vault/datastorage` (the vault)
daily and weekly, and `hermes.nix` adds `/var/lib/hermes` (Hermes's sign-ins,
sessions, the vault's git history). **Both repositories are on the same disk
as the vault** (`/vault/backups/restic-local`, `…/restic-remote`): they give
version history, not protection from disk failure.

Restore a note: from the vault's git history (`G show <hash>:<path>`), or from
restic. Restore Hermes after a disk loss: restore `/var/lib/hermes`, switch,
and check `H auth list` (sign in to ChatGPT again if needed).

## Troubleshooting

- **A client says the sign-in service "turned down" the connection:** the
  connector has no client ID. Authentik offers no dynamic registration: enter
  the client ID (and secret for `sba`/`sba-work-web`) in the connector's
  advanced settings.
- **Every token rejected, "Fail to fetch data from the url … 403":**
  Cloudflare blocks Python's default User-Agent; `sba-mcp` sets its own.
- **New apps missing in Authentik after a deploy:** one bad entry blocks the
  whole `oidc.yaml` blueprint. Check `journalctl -u authentik-worker | grep
  'Blueprint validation failed'`. A binding whose order clashes with an older
  one in the database is the usual cause; renumber it (the API needs the full
  binding, `target` included, or it errors out).
- **A new subdomain answers nothing:** the registry adds Caddy and tunnel
  routes, not DNS. Add the record:
  `cloudflared tunnel route dns b80518d1-9def-4a06-bd24-e2ec0a18b12d <host>`.
- **`sba-mcp` slow to stop:** open MCP streams; it waits at most 10 s.
- **Voice note answered "not transcribed":** `journalctl -u 'sba-stt@*'`
  (`unusable` = no speech or garbage; `too_long` = over 45 min).
- **Search returns only keyword results** (`mode: keyword`): Ollama or
  `sba-embed` is down; it recovers on its own.

## Upgrading Hermes

Hermes is pinned in `flake.nix` (`hermes-agent`, not following our nixpkgs:
its uv2nix venv is built against the nixpkgs it locks). When bumping: read the
changelog for config keys used in `hermes.nix` (approvals, hooks, cron,
`mcp_servers`, stt), build, check `H status` after the switch, and send `/new`.
Also bump the two official plugins in `hermes.nix` to the revisions in that
version's `plugin-catalog/*.yaml` (nothing installs or updates itself). Try it
first on a throwaway `HERMES_HOME` with the generated `hermes-config.yaml`.

The first start of a new version copies `/var/lib/hermes` to
`/var/lib/hermes-snapshots/before-<package hash>` (the two newest are kept),
because Hermes upgrades its databases in place. To go back: stop `hermes-agent`,
move `/var/lib/hermes` aside, copy the snapshot back with `cp -a`, and switch to
the old configuration.
