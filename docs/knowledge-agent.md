# Knowledge agent runbook

A self-hosted personal agent: things I send over WhatsApp become notes in an
Obsidian vault, tasks in Nextcloud, and memories in OB1; I can ask about them
from WhatsApp, Open WebUI and the Claude app.

Config: `modules/knowledge-agent/` (one file per component), enabled in
`systems/homelab/configuration.nix` under `modules.knowledgeAgent`.

| Phase | Status | What |
|-------|--------|------|
| 0 | done 2026-09-27 (6/6 acceptance tests) | Hermes on WhatsApp, ChatGPT Plus + Ollama fallback |
| 1 | done 2026-09-27 (video + article captured and synced to phone; Mac deferred) | vault, Syncthing, extractors, capture skill |
| 2 | done 2026-09-27 (task on phone via Super Productivity, completion → processed, duplicate detected) | OB1, CalDAV tasks, reconciliation |
| 3 | – | mail/calendar digests, briefs |
| 4 | – | Open WebUI, MCP gateway for Claude, Quartz |

## Components and where they live

### Hermes Agent (`hermes.nix`)

- Upstream: `github:NousResearch/hermes-agent`, pinned in `flake.nix`
  (rev `7b761da`). Not following our nixpkgs.
- Unit: `hermes-agent.service`, user `hermes`, runs `hermes gateway`.
- State: `/var/lib/hermes`; `HERMES_HOME=/var/lib/hermes/.hermes`.
  - `config.yaml`: generated from `services.hermes-agent.settings` on every
    activation (deep merge; keys set in Nix win).
  - `.env`: rewritten on every activation from `environment` and the sops file.
  - `auth.json`: ChatGPT OAuth tokens (refreshed at runtime).
  - `platforms/whatsapp/session/`: the WhatsApp login. **A credential.** Never
    in git; included in restic backups (encrypted).
- Models: main = `openai-codex` (ChatGPT Plus). Fallback =
  `gemma4:e4b` on local Ollama (Hermes needs ≥64K context; Ollama is
  started with `OLLAMA_CONTEXT_LENGTH=65536`). Fallback is per turn.
- Other local models (`ollama-models.nix`): `qwen3:4b` (classification),
  `qwen3:8b`, `qwen3.5:4b` (vision), `nomic-embed-text` (embeddings).
  Pulled by `ollama-model-loader.service`. The server is CPU-only, so
  fallback answers are slow (minutes for a first reply are possible).
- Voice notes: Hermes' local faster-whisper (`stt.local.model = small`);
  Ollama has no Whisper models.

### WhatsApp bridge (`whatsapp-bridge/`)

Hermes' Baileys bridge, built into the Nix store with our patch instead of
being copied into `$HERMES_HOME` and `npm install`ed at runtime.

- Listens on `127.0.0.1:3087` (upstream default 3000 is the website, and the
  adapter kills whatever owns its port on startup).
- `outbound_gate.js` rejects any outbound request whose target is not on
  `WHATSAPP_ALLOWED_USERS`. Upstream's `/send` has no auth and no outbound
  allowlist, so without the gate any local process could message anyone.
- Tests run during the build (`checkPhase`); a failing gate cannot deploy.
  Locally: `node --test modules/knowledge-agent/whatsapp-bridge/outbound_gate.test.mjs`.

### Vault (`vault.nix`)

- `/vault/datastorage/obsidian` (`modules.knowledgeAgent.vaultDir`), backed
  up by restic with the rest of `/vault/datastorage`.
- Owned `gaspard:vault`, setgid, default ACL `group:vault:rwX` (re-applied
  at boot). Group `vault`: gaspard, syncthing, hermes.
- Folders: `00-Inbox` (the only place Hermes writes), `10-Projects`,
  `20-Areas`, `30-Resources`, `40-Archive`, `Sources`, `_dashboards`.
- Migrated 2026-09-27 from `~/Personal-Transfer/Notes/Obsidian Vault`
  (PARA folders renamed to the numbered scheme; original left in place).

### Syncthing (`syncthing.nix`)

- Tailnet only: listens on 22000, which the firewall opens only on
  `tailscale0`; global/local discovery, relays and NAT traversal off.
  Server tailnet name: `nixos.tail0d0887.ts.net` (<server tailnet IP>).
- Devices and the `Obsidian` folder (id `obsidian-vault`) are declared in
  Nix (`modules.knowledgeAgent.syncthing.devices`); GUI edits are reverted.
- Deleted/overwritten files are kept 30 days in `.stversions` (trashcan).
- GUI: `ssh -L 8384:127.0.0.1:8384 nixos`, then http://localhost:8384;
  password: `sudo cat /run/secrets/knowledge-agent/syncthing_gui_password`.
- Server device ID: `5PJ2XFS-2ZDRGKZ-ZAVRSF2-5NDE2EO-XUEDYEZ-QESGKAZ-PUIDDXD-AHAROQB`
  (show again with:
  `sudo -u syncthing syncthing device-id --home /var/lib/syncthing/.config/syncthing`)

### Capture (`capture.nix`, `tools/`, `skills/capture/`)

Flow for a link, shared PDF, note or voice note sent on WhatsApp:

1. `capture-prepare SOURCE` (or `--note-file`): detects the type, runs
   `extract-article` (Trafilatura, Readability fallback), `extract-video`
   (yt-dlp captions, rolling lines de-duplicated, chapters; faster-whisper
   `small` if there are no English captions, videos ≤ 2 h) or `extract-pdf`
   (PyMuPDF). Stores everything in `/var/lib/hermes/workspace/captures/<id>/`
   (kept 30 days).
2. The main model (ChatGPT) reads the text and writes `summary.json`.
3. `capture-finish <id>`: validates the summary (one repair retry), tags and
   classifies it on Ollama `qwen3:4b` from the summary (≈15–20 s on this CPU;
   from the raw text it was ≈50 s), then `write-note` renders the note and
   writes it atomically to `00-Inbox/` (mode 0660, never overwriting).

- Hermes has no per-skill model routing, so the ChatGPT/Ollama split lives
  in the tools. If Ollama fails twice, tags fall back to `<type>`,
  `unsorted`, `needs-tags`.
- The skill is a read-only store path (`skills.external_dirs`) and
  auto-loaded; standing rules are `workspace/AGENTS.md` (`agent/AGENTS.md`).
- Tests: offline ones run in the package build; real URLs:
  see the header of `tools/tests/test_network.py`.
- Debug a capture: `sudo ls /var/lib/hermes/workspace/captures/`; each
  directory has `extraction.json`, `text.md`, `summary.json`,
  `classification.json`, `note.json`.
- **After changing skills, `AGENTS.md` or skill settings, send `/new` in
  WhatsApp.** A chat keeps its session, including the system prompt built
  when it started, across gateway restarts; new skills are invisible to it
  until a new session. (2026-09-27: links got chat summaries because the
  session predated the capture skill.)
- Disabled built-in skills (compete with capture): `youtube-content`,
  `obsidian` (`settings.skills.disabled` in `capture.nix`).
- **Filing is manual (by choice).** Review a note from the dashboard, then
  move it to the folder matching its `category` (Resource → `30-Resources`,
  Area → `20-Areas`, Project → `10-Projects`) or delete it. Hermes never
  moves notes out of `00-Inbox`.
- Dashboard: `_dashboards/needs-review.base` (Obsidian Bases; seeded once,
  edits are kept). Needs the core plugins *Bases* and *Properties* enabled.

### OB1 memory and the task loop (`ob1.nix`, `ob1/`)

Port of [OB1](https://github.com/NateBJones-Projects/OB1) @ `238df6c`, self-hosted:

- Database `ob1`, schema `ob1` on the shared Postgres (role `ob1`, peer
  auth). `ob1-migrate.service` applies `ob1/schema.sql` idempotently.
- `ob1.service` on `127.0.0.1:8098` (token required): upstream's MCP tools
  (`search_thoughts`, `list_thoughts`, `thought_stats`, `capture_thought`) +
  `lookup_source`, a REST API for the capture tools, and the **CalDAV broker**
  for the `agent-inbox` list. Only this service holds the Nextcloud app
  password; the agent can only create tasks in `agent-inbox` through it.
- Differences from upstream: embeddings are Ollama `nomic-embed-text`
  (768-dim, with nomic's `search_document:`/`search_query:` prefixes)
  instead of OpenRouter 1536-dim; metadata extraction runs on `qwen3:4b`;
  explicit `kind`/`subject` columns; no Supabase RLS (one role, one
  service); search threshold 0.35 (nomic similarities run lower).
- Added tables: `sources` (canonical URL, first seen, capture count, note),
  `proposals` (tasks proposed; needed to notice deletions), `outcomes`
  (completed = accepted, deleted = not), `runs` (per capture stage: status,
  model, error, duration).
- Duplicate links: `capture-prepare` asks OB1 first; the canonical form strips
  tracking params, resolves shorteners, and reduces every YouTube URL shape
  to `watch?v=ID`.
- Tasks: `capture-finish` proposes at most one task per note (the first; the
  rest go in its description) as a VTODO in `agent-inbox` (PRIORITY:9, link
  `obsidian://open?vault=obsidian&file=...`), then writes `task_uid`/
  `task_url` into the note. One task per note because the note contract has
  one `task_uid`.
- `ka-reconcile.timer` (every 15 min, user `ka-reconcile`, vault write, no
  Nextcloud credentials, localhost only): completed tasks set the note's
  `status: processed` + `completed: <date>`, found by note id even after I
  move it; the edit is compare-and-swap, so a note I am editing is retried
  next run. Deleted tasks are recorded as not accepted. Run now:
  `sudo systemctl start ka-reconcile; journalctl -u ka-reconcile -n 5`.

### Mail, calendar and briefs (`briefs.nix`, skills `mail-digest`, `morning-brief`, `weekly-review`)

- Google access: **only `gmail.readonly` + `calendar.readonly`** (Google
  refuses sending, replying, forwarding, labels, event creation). Token
  `/var/lib/hermes/.hermes/google_token.json` (0600, in restic), from
  `ka-google-auth`; the tools refuse a token with any other scope.
- Hermes' bundled `google-workspace` skill is **disabled** (its setup treats a
  read-only token as partial and steers to send/Drive scopes) and its scripts
  are in `approvals.deny`. Chat questions use `mail-search`, `mail-show`,
  `calendar-agenda` instead.
- Jobs (kept identical to `briefs.nix` by `hermes-cron-sync.service`,
  matched by name; times in `America/New_York` via Hermes `timezone`):
  - `mail-digest` `0 */3 * * *` → OB1 entries (kind email/calendar); only
    actionable mail becomes a type-email note (+ at most one task). Delivered
    locally; **failures** go to WhatsApp. Watermark in
    `workspace/mail/state.json`, committed only after a successful run.
  - `morning-brief` `0 7 * * 1-5` → WhatsApp.
  - `weekly-review` `0 18 * * 0` → a review note in 00-Inbox + WhatsApp.
- Delivery target `whatsapp` = `WHATSAPP_HOME_CHANNEL` from sops
  (`knowledge-agent/hermes_home_env`); `/sethome` cannot persist it.
- Run a job now: `sudo -u hermes -H hermes cron list`, then
  `sudo -u hermes -H hermes cron run <id>`.
- Token lifetime depends on the Google project's publishing status: in
  **Testing**, refresh tokens expire after 7 days (re-run `ka-google-auth`;
  the digest's failure notice on WhatsApp says when); **In production**
  (unverified, personal use) they last until revoked.
- Consent / re-auth: `ka-google-auth` (as me; it runs as hermes with the
  Desktop client from sops `knowledge-agent/google_client_secret`).
  Client lives in the existing "Home server" Google Cloud project (a separate
  Desktop client, not Authentik's web client).


### Task clients (my devices)

- **Super Productivity** (Android; desktop the same), CalDAV issue provider:
  URL `https://cloud.gaspardetienne.com/remote.php/dav`, resource
  `agent-inbox`, user `gaspardetienne97`, its own app password.
  **Two-way sync / Status = both** (default `pullOnly` never pushes a
  completion back, and the reconciler would never see it). Title: pullOnly;
  Notes: pullOnly (shows the why + obsidian:// link). Confirmed working
  2026-09-27.
- Deleting a task in Super Productivity likely does not delete it on the
  server (only status syncs); to reject a proposal, delete it in the
  Nextcloud Tasks web app.
- DAVx5 + Tasks.org not needed (spec alternative, not set up).

### Nextcloud (`modules/system/nextcloud.nix`, shared homelab service)

- Nextcloud 35 at https://cloud.gaspardetienne.com (registry, `auth = "oidc"`):
  login via the `user_oidc` app against Authentik; provider upserted by
  `nextcloud-oidc-provider.service` (client id `nextcloud`, secret
  `nextcloud/oidc_client_secret` = `NEXTCLOUD_OIDC_SECRET` in `authentik_env`).
- Break-glass local admin `root` (`nextcloud/admin_pass`). Apps: calendar,
  contacts, deck, notes, tasks, user_oidc (from nixpkgs; app store off).
- nginx on 127.0.0.1:8095 behind Caddy; data in
  `/vault/datastorage/nextcloud-data`; DB `nextcloud` on the shared Postgres.
- Incident 2026-09-27: the first switch failed `postgresql-setup` (CREATE
  DATABASE refused: template1 collation 2.40 vs glibc 2.42), which took
  Authentik down until `REINDEX DATABASE template1` + `ALTER DATABASE
  template1 REFRESH COLLATION VERSION`. Creating any new database hits this
  while other databases still carry the old collation version.

## Safety model

| Requirement | Enforced by |
|---|---|
| Only my number can talk to the agent | `WHATSAPP_ALLOWED_USERS` (sops), `whatsapp.unauthorized_dm_behavior: ignore` |
| Agent can message nobody but me | Bridge outbound gate; `send_message` is not an agent tool upstream; `approvals.deny` blocks `hermes send*` and direct calls to the bridge port |
| Agent cannot loosen its own policy | `config.yaml` and `.env` are read-only inside the unit (`ReadOnlyPaths`); `hermes config*`/`auth*` denied |
| Dangerous commands need my yes | `approvals.mode: manual`; cron/one-shot/unattended sessions: `deny` |
| Agent-written skills | `skills.write_approval: true` (staged, `/skills pending`) |
| Notes follow the contract | Notes only enter via `write-note` (schema-validated; `status: needs-review` and `publish: false` are set by the tool, not taken from input); Hermes' file tools cannot write the vault (`HERMES_WRITE_SAFE_ROOT` = state dir) |
| Extracted content is untrusted | Skill and AGENTS.md say so; the classifier prompt fences it; nothing in a note can trigger an action |
| Writes limited to its state dir + `00-Inbox` | `ProtectSystem=strict`, `ProtectHome=true`, `ReadWritePaths` = state dir; `/vault` replaced by an empty read-only tmpfs with only the vault bound back read-only and `00-Inbox` read-write; `HERMES_WRITE_SAFE_ROOT` for its file tools |
| No unsandboxed process launcher | `users.users.hermes.linger = false` (no `systemd --user` manager); cron runs as a sandboxed child (`cron.require_restart_safe_scope: false`) |

Note: Hermes' approval system only understands shell-command patterns; it has
no "ask before this action" hook. Outbound actions are therefore made
impossible (gate, read-only OAuth scopes in Phase 3) rather than approval-gated.

## Secrets (sops-nix, `secrets/secrets.yaml`)

| Key | Format | Used by |
|---|---|---|
| `knowledge-agent/hermes_env` | dotenv: `WHATSAPP_ALLOWED_USERS=<country code + number, digits only>` | Hermes `.env` |
| `knowledge-agent/syncthing_gui_password` | random string (generated) | Syncthing GUI (`guiPasswordFile`) |
| `knowledge-agent/ob1_token` | random hex (generated) | OB1 API/MCP bearer token (ob1, hermes, ka-reconcile via LoadCredential) |
| `knowledge-agent/caldav_password` | Nextcloud app password for `gaspardetienne97` | ob1.service only (agent-inbox broker) |
| `knowledge-agent/hermes_home_env` | dotenv: `WHATSAPP_HOME_CHANNEL=<number>@s.whatsapp.net` | Hermes cron delivery target |
| `knowledge-agent/google_client_secret` | Desktop OAuth client JSON (`{"installed": …}`) | `ka-google-auth` consent |
| `nextcloud/oidc_client_secret` + `NEXTCLOUD_OIDC_SECRET` in `authentik_env` | same random value | Nextcloud login via Authentik |

```yaml
knowledge-agent:
    hermes_env: |
        WHATSAPP_ALLOWED_USERS=15551234567
```

## Operator commands

`sudo` resets the environment, so always pass `-H` (HOME=/var/lib/hermes,
which makes `~/.hermes` the right HERMES_HOME):

```bash
H() { sudo -u hermes -H "$(command -v hermes)" "$@"; }
H status
H auth list
journalctl -u hermes-agent -f
```

Bridge output (QR codes, reconnects, outbound-gate denials) goes to a file,
not the journal:

```bash
sudo grep outbound_gate /var/lib/hermes/.hermes/platforms/whatsapp/bridge.log
```

### Sign in to ChatGPT (initial, or after "re-auth required")

```bash
H auth add openai-codex      # device code: open the URL, enter the code
H model                      # pick "ChatGPT or Codex Subscription" + a model
```

`hermes model` cannot save (config.yaml is Nix-managed): pin the chosen model
in `hermes.nix` (`settings.model.default`, currently `gpt-6-luna`) and switch.

### The agent's WhatsApp account

The agent has its **own** number (a free Google Voice number), registered in
the **WhatsApp Business** app on my phone, next to my personal WhatsApp.
Hermes runs in bot mode: I message that number; the allowlist holds my
personal number. Never pair with my personal account: in bot mode it ignores
my own messages, and the bridge would receive every personal chat.

Keeping it alive:
- Open WhatsApp Business at least every ~2 weeks; WhatsApp logs out linked
  devices when the primary phone stays offline too long.
- Use the Google Voice number now and then (a text or call); Google reclaims
  inactive numbers.

Check which account is linked (the part before `:` is the number):

```bash
sudo -u hermes jq -r '.me.id' /var/lib/hermes/.hermes/platforms/whatsapp/session/creds.json
```

### Pair (or re-pair) WhatsApp

On the phone, in **WhatsApp Business** (the agent's account): Settings →
Linked Devices → Link a Device.

```bash
sudo systemctl stop hermes-agent
hermes-whatsapp-pair          # QR in the terminal (≥60 columns); exits when paired
sudo systemctl start hermes-agent
```

To force a fresh pairing, delete `/var/lib/hermes/.hermes/platforms/whatsapp/session`
first (or unlink the device on the phone).

## Backups and recovery

- restic (`modules/system/backup.nix`) includes `/var/lib/hermes`
  (added from `hermes.nix`): OAuth tokens, WhatsApp session, sessions DB.
- Restore: stop `hermes-agent`, restore `/var/lib/hermes`, `chown -R
  hermes:hermes /var/lib/hermes`, start. If WhatsApp was unlinked in the
  meantime, re-pair. If ChatGPT tokens were revoked, sign in again.

## Future tasks

- **Postgres collation version mismatch (all databases).** glibc went 2.40 →
  2.42 without a refresh; text indexes may mis-sort or miss rows. Per
  database: `REINDEX DATABASE <db>;` then `ALTER DATABASE <db> REFRESH
  COLLATION VERSION;` (during a quiet window; Immich/Authentik are the big
  ones). Found 2026-09-27. template1 was fixed during the
  Nextcloud incident; the rest (postgres, authentik, immich, grafana,
  personal-website) still need it.
- **Open tasks in Super Productivity from notes.** Its URL scheme can only
  create/complete tasks (desktop + iOS, not Android); opening a task by id is
  super-productivity#9941. When that ships, point `task_url` (or a new
  `task_app_url`) at the deep link; today `task_url` opens the Nextcloud
  Tasks web app.
- **Evaluate moving task proposals to Nextcloud Deck** (for per-card status:
  stacks like proposed / doing / done / rejected, instead of a VTODO's
  open/done). Blocked on Super Productivity's Deck provider syncing
  completion back (super-productivity#982, card-loading fixes in #8154); the
  loop depends on that. Would replace the CalDAV broker with Deck's REST API
  and the reconciler's VTODO check with card stack/done state. Deck is
  already installed (added 2026-09-27) for my own boards.
- **Automatic filing (optional).** A timer script running as gaspard, not
  Hermes, that moves `status: processed` notes from `00-Inbox` to their
  `category` folder. Alternative: the Auto Note Mover Obsidian plugin.
- **Auto-upgrade is broken (not part of this project).** `nixos-upgrade.service`
  (`system.autoUpgrade`, `systems/base/configuration.nix`) runs as root and
  fails: git refuses `/home/gaspard/nixos-config` because another user owns
  it. Surfaced as a failed unit during a switch on 2026-09-27. Fix: disable
  auto-upgrade (switches are deliberate anyway), or `safe.directory` for root.
- **Off-machine backups.** `/vault` is on the same LUKS filesystem as `/`,
  so both restic repositories (`/vault/backups/restic-local` and, despite its
  name, `/vault/backups/restic-remote`) share a disk with the data they
  protect. They cover mistakes, not a dead disk. Point `homelab-remote` at
  real off-machine storage (rclone is already installed). Most exposed: the
  WhatsApp session and tokens in `/var/lib/hermes`, and the OB1 database
  (Phase 2). The vault itself also lives on synced devices.
- **Sync the vault to the MacBook** (work laptop, deferred by choice).
  Install Syncthing there, add the server (`tcp://<server tailnet IP>:22000`,
  Introducer and Auto Accept off), then add the Mac's ID under
  `modules.knowledgeAgent.syncthing.devices` and switch. Keep the folder
  name `obsidian` so obsidian:// links resolve.
- **Unify storage under one root.** Target: `/data` owned `root:root 0755`
  with `media/` (nixarr dataDir, `media` group), `personal/` (vault,
  nextcloud-data) and `backups/`. Needs nixarr's `dataDir` moved from `/data`
  to `/data/media` (all *arr, Jellyfin, Navidrome, Grimmory, qBittorrent
  paths): its own migration. The vault then moves by changing
  `modules.knowledgeAgent.vaultDir` and `mv`.
- **Bridge log rotation.** `platforms/whatsapp/bridge.log` is appended
  forever (planned for Phase 1).

## Upgrading Hermes

1. Bump the rev in `flake.nix`, `nix flake lock --update-input hermes-agent`.
2. Rebuild. If `bridge-outbound-gate.patch` no longer applies, regenerate it
   against the new `scripts/whatsapp-bridge/bridge.js` (the two hunks are an
   import and one `app.use` before the first route).
3. Update `npmDepsHash` in `whatsapp-bridge/package.nix` if the lockfile moved.
4. Re-check the module source for hardening changes
   (`nix/nixosModules.nix`, `commonServiceConfig`).
