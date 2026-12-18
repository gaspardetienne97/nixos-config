# NixOS Homelab Configuration

A comprehensive NixOS configuration for a personal homelab server with self-hosted services, monitoring, security hardening, and automation.

## Current Setup

**Domain:** gaspardetienne.com (Cloudflare managed)
**Server:** Single NixOS homelab server
**Repository:** ~/nixos-config

### Active Services

- **Reverse Proxy:** Caddy with Cloudflare integration
- **Identity Provider:** Authentik for SSO
- **Media Server:** Jellyfin for streaming
- **Cloud Storage:** Nextcloud for file sync/sharing
- **Home Dashboard:** Homepage for service overview
- **Media Management:** Nixarr suite (Sonarr, Radarr, Lidarr, Readarr, Bazarr, Prowlarr, Jellyseerr)
- **Downloads:** qBittorrent with VPN (WireGuard) + FlareSolverr for Cloudflare bypass
- **AI Services:** Ollama for local AI models
- **Network:** Tailscale for VPN access
- **Security:** Fail2ban for intrusion prevention
- **Tunnel:** Cloudflared for secure external access
- **Monitoring:** Prometheus + Grafana + Loki (needs dashboard setup)
- **Backups:** Restic automated backups (needs verification)
- **MCP Servers:** Claude Code with declarative MCP server management

## Configuration Structure

```
nixos-config/
├── flake.nix                    # Main flake configuration with inputs/outputs
├── claude.md                    # Claude Code project context
├── systems/
│   ├── homelab/
│   │   ├── configuration.nix    # Main system configuration
│   │   ├── home.nix             # Home-Manager configuration
│   │   └── hardware-configuration.nix
│   └── base/                    # Shared configurations
├── modules/
│   ├── system/                  # System-level services
│   │   ├── caddy.nix            # Reverse proxy (Cloudflare DNS-01, forward auth)
│   │   ├── authentik.nix        # Identity provider (SSO, blueprints, invite CLI)
│   │   ├── authentik-blueprints.nix  # Generates Authentik config from the registry
│   │   ├── nixarr.nix           # Media suite (arr apps, qBittorrent, recyclarr)
│   │   ├── monitoring.nix       # Prometheus + Grafana + Loki
│   │   ├── backup.nix           # Restic backup automation
│   │   ├── nextcloud.nix        # Cloud storage
│   │   ├── homepage.nix         # Service dashboard
│   │   ├── security.nix         # Security hardening
│   │   ├── fail2ban.nix         # Intrusion prevention
│   │   └── ...
│   ├── home/                    # User-specific configurations
│   │   ├── mcp.nix              # MCP server management (claude-code-nix + mcp-servers-nix)
│   │   ├── firefox.nix
│   │   ├── vscodium.nix
│   │   └── ...
│   └── shared/
│       ├── homelab-services.nix # Registry of exposed services (single source of truth)
│       ├── secrets.nix          # SOPS secret management
│       └── config.nix
├── docs/plans/                  # Design and implementation plans
├── overlays/                    # Custom package overlays
└── secrets/                     # Encrypted secrets (SOPS/age)
```

## Service Access

Every exposed service is declared once in the `homelab.services` registry
(see below), which generates its Caddy vhost, tunnel ingress, Authentik
objects and homepage tile. Authentik lives at `auth.gaspardetienne.com`
(`sso.` still redirects there); everything else is a subdomain of
gaspardetienne.com.

To list what is currently exposed:

```bash
nix eval --json .#nixosConfigurations.nixos.config.homelab.services \
  | jq 'map_values({subdomain, port, auth, groups})'
```

## Adding a service

One attrset entry, inside the owning module's `config = lib.mkIf ... enable`
block, so that disabling the module removes the route, the tile and the
Authentik application together:

```nix
homelab.services.paperless = {
  displayName = "Paperless";
  subdomain = "docs";          # docs.gaspardetienne.com
  port = 28981;
  auth = "forward";            # forward | oidc | public
  groups = [ "homelab-admin" "family" ];
  icon = "paperless.png";
  homepage = {
    category = "Cloud & Productivity";   # category is an enum, see the option
    description = "Document archive";
  };
};
```

Then `nixos-rebuild switch` and add the DNS CNAME (`docs` →
`<tunnel-id>.cfargotunnel.com`, proxied). Nothing else to touch.

- `auth = "forward"` puts Caddy forward auth in front and generates a proxy
  provider, application and group policies.
- `auth = "oidc"` means the service authenticates natively; it also needs an
  entry in the `oidcProviders` table in `modules/system/authentik-blueprints.nix`
  (evaluation fails with instructions if you forget).
- `auth = "public"` skips Authentik entirely.

## Media Stack

Managed declaratively via `modules/system/nixarr.nix` using [nixarr](https://github.com/rasmus-kirk/nixarr), pinned by `flake.lock`.

### Directory Layout (trash-guides compliant)

```
/data
├── library/          # Final media library (nixarr manages)
│   ├── movies/       # Radarr root folder
│   ├── shows/        # Sonarr root folder
│   ├── music/        # Lidarr root folder
│   ├── books/        # Existing Jellyfin book library; Readarr is retired
│   ├── audiobooks/   # Legacy directory, no longer used for new downloads
│   └── podcasts/     # Retained former podcast downloads (no active podcast service)
├── bookdrop/         # Optional manual BookDrop import staging
├── qbittorrent/      # Existing Sonarr/Radarr downloads remain here
│   └── lidarr/       # Music category save path
└── .state/nixarr/    # Service state and API keys
```

Hardlinks work because downloads and library share the same `/data` filesystem.

### Books and audiobooks

Grimmory serves ebooks, comics and audiobooks at `https://books.gaspardetienne.com`.
Shelfmark remains the search/download service at `https://shelfmark.gaspardetienne.com`.
Both use the `homelab-admin` Authentik group. The service registry
manages Caddy, Cloudflare tunnel ingress, Authentik protection and Homepage tiles.
Shelfmark's state remains under `/data/.state/nixarr/shelfmark`. Nix declares Universal search, Hardcover metadata for books/audiobooks/combined searches, Prowlarr release searches, and the VPN-confined qBittorrent client. Prowlarr's API key is loaded through a systemd credential after `prowlarr-api.service` prepares it. Shelfmark uses ordinary server networking; qBittorrent
remains VPN-confined.

Audiobookshelf is disabled. Its service, public route and Homepage tile disappear
on the next switch. Existing files under `/data/library/audiobooks`, podcast files,
and Audiobookshelf state under `/data/.state/nixarr/audiobookshelf` are retained.
Listening progress, accounts and metadata from Audiobookshelf are not automatically
migrated. The old `audiobooks` DNS record can be removed; use `books` for listening.

### Shelfmark provider credentials

Hardcover's token is encrypted as `hardcover/api_key` in `secrets/secrets.yaml`.
SOPS installs it root-readable at `/run/secrets/hardcover/api_key`; systemd passes
it privately to Shelfmark using `LoadCredential`. The launcher exports it only at
runtime. Updating the secret restarts Shelfmark on activation. Rotate it with
SOPS, never through a plaintext Nix value. The path is configured through
`modules.nixarr.shelfmarkHardcoverApiKeyFile`.

After switching, test Prowlarr and qBittorrent connections in Shelfmark's settings.
Prowlarr must have working indexers supporting ebook/audiobook categories; a
successful connection does not guarantee book search results. Downloads use the
`shelfmark` qBittorrent category and `/data/qbittorrent/shelfmark` staging directory.
Environment-managed settings take precedence over saved UI and per-user settings.
Nixarr's arr settings-sync does not configure Shelfmark; its native environment
configuration and a small credential-loading launcher do this without an API
reconciliation script.

### Grimmory and Kindle reading

`modules/system/grimmory.nix` enables Grimmory at `https://books.gaspardetienne.com`, protected by the `homelab-admin` Authentik group. Its official v3.5.0 image and MariaDB 11.4.8 image are pinned by digest and Nix content hash and fetched at build time. NixOS manages both Podman services, their network, health-based startup ordering and persistent directories. Only Grimmory's web port is published, on `127.0.0.1:6060`; MariaDB is reachable on the dedicated container network.

Shelfmark saves ebooks and audiobooks directly to `/data/library/books`, mounted
as `/books` in Grimmory. Both use title folders; audiobook filenames add a part number for multi-track downloads:

```text
books/Author/Title/
  Title.epub
  Title.pdf
  Title.m4b
```

Use one folder per title, including separate folders for each book in a series.
Matching author/title metadata is needed for independently downloaded formats to
land together; reconcile differing edition titles before scanning. Keep multi-track
audiobooks together within the title folder. Existing loose files at the library
root remain separate entries until organized; this configuration does not move or
rename existing files. `/data/bookdrop` remains available for optional manual imports.
Both Shelfmark library links open Grimmory.

After switching:

1. Add a proxied Cloudflare CNAME for `books` → `b80518d1-9def-4a06-bd24-e2ec0a18b12d.cfargotunnel.com`.
2. Open Grimmory through Authentik and use **Books**. Nix API sync manages this existing library at `/books` with **Book Per Folder**, ebook/comic/audiobook formats and folder watching. The existing library ID and reading progress are retained. Keep each title's formats in the same folder; see [Grimmory organization modes](https://grimmory.org/docs/library/organization-modes/).
3. In Grimmory's email settings, configure your SMTP provider and sender, using an app password where required. Enter credentials in Grimmory, never in a plain Nix file or chat. Add your Kindle's Send-to-Kindle address as the recipient. See [Grimmory email setup](https://grimmory.org/docs/email-setup/).
4. In Amazon's Personal Document Settings, approve that sender and enable personal-document archiving. Use Send to Kindle with **Add to your library** enabled. Deliver each ebook once, then download that same cloud document on each device.
5. Sign in to the same Amazon account on your Kindle and the Kindle apps for Android/iOS, and enable reading synchronization. Amazon synchronizes progress between these readers; it does not send that progress back to Grimmory. USB copies and separate downloads into other reading apps do not participate in this workflow.

The web authentication gate is suitable for this Kindle delivery workflow. Direct OPDS/KOReader clients would require a separate native-auth route; they are not configured here. SMTP settings, Kindle recipients, administrator credentials and library records remain application state and require the initial setup above. No email is sent by the Nix deployment.

Check after activation:

```bash
systemctl status grimmory-prepare podman-grimmory-db podman-grimmory
journalctl -u podman-grimmory-db -u podman-grimmory -b --no-pager
curl --fail http://127.0.0.1:6060/api/v1/healthcheck
```

State is under `/data/.state/grimmory`: `data/` holds application files, `database/` holds MariaDB, and root-only `secrets/` holds generated database credentials. Runtime environment files are root-only under `/run/grimmory-credentials`. Keep the persistent credentials with the database when restoring; missing credentials alongside an initialized database cause startup to fail instead of generating an incompatible replacement. Existing backup jobs do not automatically cover these new `/data` paths. For a consistent offline backup, stop `podman-grimmory` then `podman-grimmory-db`, copy the entire state directory plus books, audiobooks and BookDrop, then start the database and app again. Do not back up only the live MariaDB files.

### iOS and Android clients

For the architecture and comparison criteria, see the [music streaming plan](docs/plans/2026-09-23-music-streaming.md). Navidrome is now declared alongside Jellyfin for comparison; activation is left to the owner.

Use the apps below together to access the collection; there is no single configured app that combines Jellyfin, Grimmory and Immich. First apply the server configuration and complete each service's initial setup. Links lead to the projects' download pages or documentation, including their store links. Client availability checked September 23, 2026.

| Library | iPhone / iPad | Android | Server / connection |
|---|---|---|---|
| Movies and TV | [Jellyfin Mobile](https://jellyfin.org/downloads/clients/all/); [Swiftfin](https://jellyfin.org/downloads/clients/all/) is a video-focused alternative | [Jellyfin for Android](https://jellyfin.org/downloads/clients/all/) | `https://stream.gaspardetienne.com` |
| Music | [Finamp](https://github.com/finamp-app/finamp) | [Finamp](https://github.com/finamp-app/finamp) | Same Jellyfin URL and account; includes offline music downloads |
| Music via Navidrome | [Amperfy](https://github.com/BLeeEZ/amperfy) | [Symfonium](https://symfonium.app/) | `https://music.gaspardetienne.com`; use Navidrome credentials |
| Audiobooks | Grimmory in Safari | Grimmory in Chrome | `https://books.gaspardetienne.com`; use the audiobook library/player |
| Ebooks with Kindle progress sync | [Amazon Kindle](https://www.amazon.com/kindle-dbs/fd/kcp) | [Amazon Kindle](https://www.amazon.com/kindle-dbs/fd/kcp) | Your Amazon account, using the Send-to-Kindle workflow above; no homelab server URL in the Kindle app |
| Entire ebook/comic catalog, including books not sent to Kindle | Grimmory in Safari | Grimmory in Chrome | `https://books.gaspardetienne.com`; sign in through Authentik, then Grimmory |
| Photos and personal videos | [Immich](https://docs.immich.app/features/mobile-app/) | [Immich](https://docs.immich.app/features/mobile-app/) | `https://photos.gaspardetienne.com`; use the server's OAuth/SSO sign-in |

#### Connect and sign in

1. **Jellyfin / Finamp:** enter `https://stream.gaspardetienne.com` as the server. Sign in to Jellyfin in a browser through Authentik first. For a client offering [Quick Connect](https://jellyfin.org/docs/general/server/quick-connect/), request its code and authorize it from the signed-in Jellyfin account menu, if enabled. Use the JellyfinSecurity device-pairing flow where offered. An Authentik password is not automatically a Jellyfin local password; native-client pairing with this installation still needs an end-to-end check. If a client cannot complete pairing, use Jellyfin in the browser until its login is configured. Finamp shows the Jellyfin Music library, not the Lidarr management interface.
2. **Audiobooks:** open Grimmory through Authentik and use its audiobook player. Browser playback is the configured access method; native clients such as Enve still need a client-compatible authentication route. Audiobookshelf clients no longer apply to this setup.
3. **Kindle:** send the book from Grimmory to your Kindle address, then download that same document from your Amazon library on the Kindle and both phone apps. Use one Amazon account and enable sync. Only books delivered to Amazon appear here; browse the full server collection in Grimmory. Kindle progress stays in Amazon, separate from Grimmory and audiobook listening progress.
4. **Immich:** enter the photos URL and use OAuth/SSO. Select phone albums and enable backup only if you want automatic uploads; viewing the existing photo library does not require enabling uploads.

#### Enve: books and audiobooks in one phone app

[Enve Book Player](https://envemedia.com/) is available for **iOS and Android**, with store links on its website. Its [server documentation](https://envemedia.com/docs/servers) lists native Audiobookshelf and Grimmory integrations, so it is an alternative for combining your ebook and audiobook collections in one app, with downloads and server-supported progress sync.

After configuring a client-compatible authentication route, follow [Enve's setup guide](https://envemedia.com/docs/getting-started) and add one source:

| Source type | Server URL | Library |
|---|---|---|
| Grimmory | `https://books.gaspardetienne.com` | Ebooks, comics and audiobooks |

Use Grimmory's supported credentials. This connection has not been tested against this installation; the current Authentik browser gates still require the native-client authentication changes described above. Enve's server/KOReader synchronization does **not** synchronize with Amazon's stock Kindle reader: retain the Kindle apps for the Kindle-to-phone workflow.

Enve also offers separate Music and Video players with Jellyfin support, using `https://stream.gaspardetienne.com`. These are additional apps, not features of Book Player. The [Enve website](https://envemedia.com/) currently lists iOS TestFlight releases, Android Music in development, and Android Video in closed testing; check availability before choosing them over Jellyfin/Finamp.

#### Optional ebook-reader apps

For direct browsing and downloading from Grimmory, its [OPDS integration](https://grimmory.org/docs/integration/opds/) lists **Yomu on iOS** and **Moon+ Reader on Android**. These are alternatives to the Kindle workflow, not a way to synchronize with a stock Kindle.

This connection is **not enabled for native clients by the current authentication routing**. After configuring a client-compatible authenticated route, enable OPDS in Grimmory's settings, create a dedicated OPDS username/password, and add the catalog URL shown there (normally `https://books.gaspardetienne.com/api/v1/opds`) to the reader. OPDS credentials are separate from the Authentik login. OPDS supplies the catalog and downloads; reading-position sync requires a separate supported integration such as KOReader. Keep using the Grimmory browser reader while the forward-auth gate is in place.

#### Requests and the mobile dashboard

Bookmark `https://services.gaspardetienne.com` as the entry point to all services. Use Safari/Chrome for movie/TV requests at `https://requests.gaspardetienne.com` and book/audiobook searches at `https://shelfmark.gaspardetienne.com`. You can add these pages to the phone's home screen. Seerr and Shelfmark request or acquire media; playback happens in the library clients above. Requests are subject to the account's group permissions, and the new book services initially allow `homelab-admin` only.

Seerr uses the experimental OIDC source pinned in `modules/system/seerr-preview.nix`.
Authentik's `jellyseerr-oidc` application allows `homelab-admin`, `family`, and
`friends`. Existing Seerr users must sign in with their existing login once, then
link **Authentik** under **Profile → Settings → Linked Accounts**. Subsequent
sign-ins use the Authentik button. New users receive Seerr's default permissions.
The confidential client credentials and OIDC settings live in Seerr's private
`settings.json`, outside the Nix store; Authentik blueprints preserve the generated
credentials. Back up the complete state directory before changing preview revisions.
Rollback to stable requires restoring the pre-upgrade database and settings together.
The initial rollout backup and rollback script are under
`/data/.state/nixarr/setup-backups/seerr-oidc-20261211/` (root-only).
Persistent systemd overrides apply only Seerr and its Caddy route until the next
NixOS switch; `seerr-oidc-rollout-cleanup` then removes those overrides.

### Compare Navidrome and Jellyfin for music

`modules/system/navidrome.nix` uses the native NixOS Navidrome module, with no container or additional API reconciler. Both servers read `/data/library/music`; Lidarr remains the importer. Navidrome's service mounts the music library read-only and scans every 15 minutes. Its own state lives at `/var/lib/navidrome`. Playlists, favorites and listening history are separate from Jellyfin.

After switching:

1. Add a proxied Cloudflare CNAME for `music` → `b80518d1-9def-4a06-bd24-e2ec0a18b12d.cfargotunnel.com`.
2. Open `https://music.gaspardetienne.com`, sign in through Authentik as `homelab-admin`, and create the first Navidrome administrator. The browser then uses Navidrome's own login as well; trusted-header SSO is disabled.
3. Create a normal Navidrome listening account. Connect **Amperfy on iOS** or **Symfonium on Android** to the music URL using that account's Navidrome username/password, not the Authentik password. Native clients use `/rest/*`, which skips the browser gate but still requires Navidrome authentication. Client-supplied proxy identity headers are stripped. Revoking Authentik group membership alone does not revoke these credentials: disable the Navidrome user too.
4. Compare the same albums with **Finamp → `https://stream.gaspardetienne.com`** and **Amperfy/Symfonium → `https://music.gaspardetienne.com`**. Check tags/artwork, compilation and multi-disc handling, seeking, playlists, cellular streaming, background audio, and downloaded albums in airplane mode. Symfonium can also connect to Jellyfin if you want to compare both servers using the same Android app.

```bash
systemctl status navidrome
journalctl -u navidrome -b --no-pager
curl --fail http://127.0.0.1:4533/ping
```

The shared registry's `nativeAuthPaths` option supplies the narrow native-API route; other services retain their current authentication. Navidrome binds only to localhost. Public sharing and optional plugins are disabled for this comparison.

Navidrome creates a consistent database backup daily at 01:00, retaining seven copies under `/var/lib/navidrome/backups`. Both enabled Restic jobs include that directory. These backups contain application database state, not music files; protect the music collection separately. Verify a backup appears after the first scheduled run and verify Restic completes before relying on off-host recovery. Restore with the Navidrome service stopped, following its [backup documentation](https://www.navidrome.org/docs/usage/admin/backup/).

To stop the comparison, set `modules.navidrome.enable = false` and rebuild. Jellyfin and the shared files remain; Navidrome's state is retained for later use.

### Download Client

qBittorrent runs in a VPN network namespace. Arr apps connect to it at `192.168.15.1:8085` (VPN bridge). The qui WebUI proxies on port `5252`.

### Indexers

The FlareSolverr proxy (`http://localhost:8191`) is declared in Nix and associated with the `flaresolverr` tag. It cannot guarantee access to every Cloudflare-protected indexer.

Declared indexers: 1337x, EZTV, LimeTorrents, Nyaa.si, The Pirate Bay, SubsPlease, YTS. Internet Archive and DigitalCore remain commented out in Nix. Existing manually added entries are not deleted; several had connectivity failures during the September 23 audit.

### Quality Management

Recyclarr runs daily and creates the following declared quality profiles, definitions and custom-format scores:
- Radarr: `HD Bluray + WEB`, `UHD Bluray + WEB`
- Sonarr: `WEB-1080p`

### Declarative settings and activation

`modules/system/nixarr.nix` is the source of truth:

- Native nixarr options manage services, VPN confinement, directories, API-key extraction, Sonarr/Radarr download clients, Prowlarr apps/indexers, Bazarr connections and Recyclarr.
- `nixarr-sync-fixes.nix` patches only the pinned upstream Bazarr form-data transport/connection flags and Prowlarr's unnecessary saves of unchanged indexers. It retains upstream options, generated config, users and services. Patch anchors deliberately fail on incompatible upstream changes so an input update cannot silently lose the fixes.
- `syncConfig` declares settings not exposed by this nixarr revision: root folders and import permissions, Lidarr's download client, qBittorrent categories, Prowlarr's proxy, and Seerr's named profiles. `arr-sync.py` reconciles only those fields, preserving other settings and unrelated entries. Credentials are loaded at runtime, never embedded in the store.
- `arr-library-sync.service` creates missing settings and corrects declared drift. Existing `tv-sonarr` and `radarr` categories deliberately keep their empty save paths; changing these declarations can relocate active torrents.
- `arr-seerr-sync.service` waits for Recyclarr to create profiles, then resolves profile names to IDs. Ordinary requests use `WEB-1080p` / `HD Bluray + WEB`. The UHD Radarr profile is available but is not the default request profile.

Build and apply from the repository root:

```bash
nix build .#nixosConfigurations.nixos.config.system.build.toplevel
sudo nixos-rebuild switch --flake .#nixos
systemctl status arr-library-sync arr-seerr-sync bazarr-sync-config prowlarr-sync-config
journalctl -u recyclarr -u arr-seerr-sync -b --no-pager
```

The September 23 implementation was built but left for the owner to switch. Earlier live API changes were backed up under `/data/.state/nixarr/setup-backups/20260923-004453` (root-only). Jellyfin's existing Movies, Shows, Music and Books library paths were verified; its library database is not managed by these extra settings. Bazarr subtitle languages/profiles and provider accounts still need the owner's choices. The two new setup services are intended for the currently enabled Sonarr/Radarr/Lidarr/Prowlarr/Seerr stack.

## Authentik SSO

Authentik is configured entirely by **generated blueprints**. There is no
hand-written YAML and no setup script:
`modules/system/authentik-blueprints.nix` renders three documents from the
`homelab.services` registry.

| Generated blueprint | Contents |
|---------------------|----------|
| `custom/groups-apps.yaml` | Groups, proxy providers, applications, access policies, embedded-outpost assignment, cleanup of superseded objects |
| `custom/oidc.yaml` | Groups scope mapping, OAuth2 providers and apps for Grafana, Immich, Jellyfin |
| `custom/guest-onboarding.yaml` | Invitation-gated enrollment flows, Google login source, invite API token |

To force reapplication: `sudo systemctl restart authentik-worker`.

Three things about this that are easy to get wrong:

- **`blueprints_dir` is a store path.** authentik-nix points Authentik at
  `${staticWorkdirDeps}/blueprints` and Authentik scans *only* that directory,
  so `/var/lib/authentik/blueprints/` is never read. The module overrides
  `blueprints_dir` with a merged tree of the bundled defaults plus ours.
- **That tree must contain real files.** `BlueprintInstance.retrieve_file()`
  resolves symlinks and rejects anything landing outside `blueprints_dir`, and
  `clear_failed_blueprints` then *deletes* instances that fail retrieval — a
  `symlinkJoin` wipes every blueprint, defaults included. Hence `cp -rL`.
- **Client secrets are preserved by omission.** The importer applies partial
  updates to existing objects, so the OAuth2 provider entries deliberately never
  declare `client_id`/`client_secret`. They do set `signing_key`, without which
  Authentik signs id_tokens with HS256 and Immich refuses them.
- **One bad entry fails the whole document.** A blueprint that references a
  deleted object (`!Find` on a removed user) or an invalid value silently stops
  applying *everything* in that file, while the objects it created earlier stay
  behind — so it looks like it is still working. When something declarative
  stops taking effect, read the reason rather than the status:
  `journalctl -u authentik-worker | grep -i "entry invalid" | tail -3`
- **Signing certificates do not renew themselves.** authentik creates its
  self-signed certificate only when none of that name exists and never checks
  expiry; ours lapsed and Jellyfin rejected every id_token with `IDX10249`
  while Immich carried on. Hence `modules.authentik.signingCertificate`
  pointing at a 10-year RSA-4096 certificate, plus the expiry alerts in
  `monitoring.nix`.

## Inviting someone

`homelab-invite` handles both supported onboarding paths. Authentik cannot
combine them: a social-login redirect drops the flow context that carries an
invitation ([#17293](https://github.com/goauthentik/authentik/discussions/17293)),
so invite-gated Google signup is not currently expressible.

```bash
# Invitation link → they choose a username and password
homelab-invite link friends 7

# Pre-create an account so that Gmail address can just "Continue with Google"
homelab-invite google alice@gmail.com alice family

homelab-invite list
```

Self-signup is closed in both directions: the enrollment flows dead-end without
a valid invitation token, and the Google source uses `email_link` matching, so
an unknown Google account hits a deny stage instead of registering.

Groups are `homelab-admin`, `family` and `friends`; there is one enrollment
flow per invitable group, because group membership has to come from the
UserWriteStage — invitations cannot carry it in `fixed_data`.

## MCP Servers

Claude Code is installed from the `claude-code-nix` flake (avoiding broken nixpkgs tarball) and configured with MCP servers via `mcp-servers-nix`:

- nixos, memory, sequential-thinking, context7, serena, playwright (via mcp-servers-nix)
- cloudflare-docs, compass, cloudflare management, discord (custom)

## Security Commands

```bash
# Rebuild and switch
sudo nixos-rebuild switch --flake .#nixos

# SOPS secrets
sops secrets/secrets.yaml

# nixarr API keys
sudo nixarr list-api-keys

# Sync arr app configs
sudo systemctl start sonarr-sync-config.service
sudo systemctl start radarr-sync-config.service
sudo systemctl start prowlarr-sync-config.service

# Recyclarr manual run
sudo systemctl start recyclarr.service
```

## TODO

### High Priority
- [ ] **Fix Homepage dashboard** — update service URLs and widgets to reflect current services
- [ ] **Properly set up monitoring** — verify Grafana dashboards are working, set up alerts, connect Loki
- [ ] **Properly set up backups** — verify Restic is backing up correctly, test restore procedure

### Authentik
- [x] **Add Google login** — done, generated by `guest-onboarding.yaml`
- [x] **Fix auth subdomain** — Authentik now serves `auth.`, `sso.` redirects to it
- [x] **Jellyfin SSO** — JellyfinSecurity plugin, OIDC against Authentik, with
      auto-created accounts from a template user
      (`docs/plans/2026-07-28-service-auth-integration.md`). Every service is
      now integrated as well as upstream allows.
- [ ] **Pair a TV client** — confirm the device-pairing path works on the
      native apps, which is why this plugin was chosen over LDAP
- [ ] **Retire the `sso.` alias** — drop the redirect block, tunnel ingress and
      DNS record once nothing hits it
- [ ] **Add Facebook login** — Facebook OAuth source in Authentik
- [ ] **Apply good themes** — configure Authentik UI branding/themes for a polished look

### Media Stack
- [x] Declare library roots, hardlinks/import permissions, download categories and Lidarr's download client.
- [x] Declare Recyclarr profiles and Seerr's Sonarr/Radarr defaults.
- [x] Retain native nixarr sync with targeted Bazarr/Prowlarr compatibility fixes.
- [ ] **Apply configuration** — owner runs `sudo nixos-rebuild switch --flake .#nixos`, then checks the setup services above.
- [ ] **Bazarr subtitle preferences** — choose languages and providers; supply any required credentials via SOPS before declaring provider settings.
- [ ] **DigitalCore indexer** — migrate its existing manually configured credential to SOPS if retaining it; verify account/indexer connectivity.
- [ ] **Indexer health** — verify failing providers; Internet Archive is not managed by the current Nix indexer list.

### Other Services
- [ ] **Immich** — photo management service (was previously active, needs re-enabling)
- [ ] **Firefly III** — personal finance tracking (was previously active, needs re-enabling)

### nixarr — Available but Not Yet Enabled
Available in the pinned nixarr revision, but disabled here:

| Service | Purpose | Nix option |
|---|---|---|
| Komga | Comics and manga library server | `nixarr.komga.enable` |
| Autobrr | Automated grabs from tracker announcements and filters | `nixarr.autobrr.enable` |
| SABnzbd | Usenet download client; requires a Usenet provider | `nixarr.sabnzbd.enable` |
| Anchorr | Discord media-request bot | `nixarr.anchorr.enable` |
| Plex | Alternative media server | `nixarr.plex.enable` |
| Transmission | Alternative torrent client | `nixarr.transmission.enable` |
| Whisparr | Adult-media library automation | `nixarr.whisparr.enable` |
| Dynamic DNS | Njalla or 1984 DNS updates | `nixarr.ddns.njalla.enable`, `nixarr.ddns.nineteenEightyFour.enable` |

Nixarr also has optional SSH exposure through its VPN (`nixarr.openssh.expose.vpn.enable`), disabled here; normal server SSH is configured separately. Seerr is already enabled; Jellyseerr is its legacy alias. Readarr was removed upstream and is not an available service in this revision.

### Medium Priority
- [ ] **YubiKey integration** — hardware authentication tokens
- [ ] **Tandoor Recipe Manager** — recipe and meal planning
- [ ] **Calibre Server** — e-book management
- [ ] **Actual Budget Server** — personal finance and budgeting
- [ ] **AI Suite Integration** — expose Ollama through a web interface
- [ ] **SvelteKit DevShell** — auto-starting development environment
- [ ] **Extract configuration variables** — make domain, paths etc easily configurable (zaney-os style)

### Low Priority
- [ ] **OIDC SvelteKit App** — custom authentication with Lucia
- [ ] **Development Tools** — enhanced development workflow automation

### Security
- [ ] Do a multi agent in depth security audit of this configuration
## Change Log

### 2026-07-28 - Declarative Service Exposure & Guest Onboarding
- **Added:** `homelab.services` registry (`modules/shared/homelab-services.nix`) — one entry per exposed service generates the Caddy vhost, tunnel ingress, homepage tile and Authentik objects
- **Converted:** caddy.nix, cloudflared.nix, homepage.nix and authentik.nix into consumers of that registry; rendered output verified identical to the pre-refactor baseline
- **Added:** `modules/system/authentik-blueprints.nix` — generates all Authentik config, including the embedded-outpost assignment that used to be a manual UI step
- **Fixed:** blueprints had never actually applied — authentik-nix only scans `blueprints_dir`, so `/var/lib/authentik/blueprints/custom/` was ignored; a symlinked tree then tripped `retrieve_file()`'s path check and `clear_failed_blueprints` deleted everything
- **Fixed:** proxy providers need `invalidation_flow`; OIDC providers need `signing_key` (without it id_tokens are HS256 and Immich rejects them)
- **Added:** invitation-gated enrollment flows, Google login source and the `homelab-invite` CLI
- **Removed:** Authelia module, six imperative `setup-authentik-*.py` scripts, hand-written blueprint YAML
- **Moved:** Authentik from `sso.` to `auth.` (with a redirect); exposed qBittorrent and Bazarr

### 2026-04-13 - Media Stack & MCP Setup
- **Added:** Full nixarr media suite (Sonarr, Radarr, Lidarr, Readarr, Bazarr, Prowlarr, Jellyseerr, qBittorrent, FlareSolverr, Recyclarr)
- **Configured:** qBittorrent with VPN (WireGuard) — arr apps connect via `192.168.15.1:8085`
- **Fixed:** qBittorrent `MaxRatioAction = 0` (pause, not remove) — required for Sonarr/Radarr completed download handling
- **Wired:** qBittorrent as declarative download client in Sonarr and Radarr via `settings-sync.downloadClients`
- **Added:** Declarative Prowlarr indexers with FlareSolverr tag for Cloudflare-protected trackers
- **Added:** Recyclarr with trash-guides quality definitions and custom formats for Radarr/Sonarr
- **Cleaned:** Removed redundant `/data/media`, `/data/torrents`, `/data/usenet` directories
- **Enabled:** Jellyseerr at `requests.gaspardetienne.com`
- **Added:** MCP server configuration via `mcp-servers-nix` + `claude-code-nix` flake
- **Fixed:** Claude Code package override (broken nixpkgs tarball → claude-code-nix flake)

### 2026-04-06 - Authentik Blueprint Migration
- **Added:** `config/authentik/blueprint-groups-apps.yaml` — declarative groups, proxy providers, applications, policies
- **Added:** `config/authentik/blueprint-oidc.yaml` — Groups scope mapping and OAuth2/OIDC providers
- **Updated:** `authentik.nix` — blueprints deployed via `systemd.tmpfiles` symlinks
- **Disabled:** Authelia module (`authelia.enable = false`) — Authentik handles all auth

### 2025-07-18 - Monitoring Stack Refactoring
- **Refactored:** monitoring.nix following NixOS best practices
- **Updated:** Loki from deprecated boltdb-shipper to tsdb index store
- **Improved:** Prometheus alerting rules, Alertmanager config, dashboard structure

### 2025-01-10 - Phases 1–5 Complete
- Phase 1: Caddy reverse proxy with subdomain routing and security headers
- Phase 2: Security hardening (SSH, Fail2ban, AppArmor, kernel parameters)
- Phase 3: Monitoring stack (Prometheus, Grafana, Loki, Alertmanager)
- Phase 4: Backup & disaster recovery (Restic, PostgreSQL dumps, retention policies)
- Phase 5: SSO integration (Authentik, OAuth/OIDC, forward auth, blueprints)

## Orca IDE (temporary PR integration)

The homelab Home Manager configuration installs Orca IDE using the flake from
[upstream PR #20129](https://github.com/stablyai/orca/pull/20129), pinned to commit
`a2650725f8d4acff5dcc5c1fba118f20dce3c51f`. It wraps the official **1.4.200**
AppImage and provides the `orca-ide` command, desktop launcher, and icons.
The input follows this configuration's nixpkgs. Installation takes effect after
the normal system switch; to try just the package beforehand:

```bash
nix run --impure --expr '(builtins.getFlake (toString ./.)).inputs.orca.packages.${builtins.currentSystem}.default'
```

Once the PR merges, replace the pinned `inputs.orca.url` in `flake.nix` with
`github:stablyai/orca`, run `nix flake update orca`, then build and switch normally.
The Home Manager package entry can stay. To remove Orca entirely, remove that
entry and the `orca` argument from `systems/homelab/home.nix`, remove the flake
input, and run `nix flake lock` before switching.

## Agent skills

Cloudflare's 14 selected skills are shared by Codex and Claude Code through
[the Home Manager module](modules/home/agent-skills.nix). The `cloudflare-skills`
flake input pins their source revision and hash in `flake.lock`. Home Manager's
native `programs.codex.skills` and `programs.claude-code.skills` options manage
individual skills in `~/.codex/skills` and `~/.claude/skills`, preserving other
manually installed skills. There is no npm installer at activation time.

To update the source deliberately:

```bash
nix flake update cloudflare-skills
nix build .#nixosConfigurations.nixos.config.system.build.toplevel
sudo nixos-rebuild switch --flake .#nixos
```

Review the source changes before switching. Add or remove names in the module's
explicit list to change the selection; new upstream skills are not automatically
enabled. Set `modules.agent-skills.enable = false` to disable this collection.
Skills provide instructions and supporting files; MCP servers are managed
separately in `modules/home/mcp.nix`. Tools required by a particular skill belong
in that project's Nix development shell when needed.

The initial installation linked only these skills from a built Home Manager file
tree, without activating the pending system changes. Its temporary GC root is
`~/.local/state/nix/roots/cloudflare-skills`; after the first normal system switch,
that link can be removed because the system generation retains the skills.
Start a new agent turn to load the installed skills; restart the agent if needed.

References: [Cloudflare skills](https://github.com/cloudflare/skills),
[Codex skill discovery](https://learn.chatgpt.com/docs/build-skills).

## Key Technologies

- **NixOS** — declarative system configuration
- **Nix Flakes** — reproducible builds
- **Home-Manager** — user-specific configuration
- **SOPS/age** — secret management and encryption
- **Caddy** — reverse proxy with automatic HTTPS
- **Authentik** — identity provider and SSO
- **nixarr** — declarative media server management (dev branch)
- **mcp-servers-nix** — declarative MCP server management
- **Cloudflare** — DNS, tunneling, CDN
- **PostgreSQL** — database backend

## References

- [NixOS Manual](https://nixos.org/manual/nixos/stable/)
- [Home Manager](https://nix-community.github.io/home-manager/)
- [SOPS-nix](https://github.com/Mic92/sops-nix)
- [Authentik Docs](https://goauthentik.io/docs/)
- [nixarr](https://github.com/nix-media-server/nixarr/tree/dev)
- [Trash Guides](https://trash-guides.info)
- [Recyclarr](https://recyclarr.dev/wiki/yaml/config-reference/)

### Declarative Grimmory library setup

`modules.grimmory.settingsSync` configures libraries through Grimmory's local API.
It is enabled for the homelab. Administrator credentials are encrypted in SOPS
as `grimmory/admin_credentials` and loaded privately by systemd. It does not create/reset users, delete
libraries, move media, or replace paths. The default declaration is one `Books`
library at `/books`, with `BOOK_PER_FOLDER`, folder watching, and ebook/comic/audio
formats enabled. Existing undeclared settings and other libraries are preserved.
An existing library with different paths or organization mode requires a separate
migration; sync fails before making changes rather than rebuilding its catalog.

The encrypted value is a JSON object with `username` and `password`. The module
declares the SOPS secret with mode `0400` and restarts sync when it changes.
The equivalent configuration is:

```nix
sops.secrets."grimmory/admin_credentials" = {
  mode = "0400";
  restartUnits = [ "grimmory-settings-sync.service" ];
};
modules.grimmory.settingsSync = {
  enable = true;
  credentialsFile = config.sops.secrets."grimmory/admin_credentials".path;
};
```

Declare overrides in `modules.grimmory.settingsSync.libraries`. The oneshot service
runs after the healthy Grimmory container at startup and when its declaration
changes. `systemctl restart grimmory-settings-sync` reapplies it manually.
Credentials are loaded by systemd; passwords and session tokens stay out of the
Nix store and logs. SMTP, Kindle recipients, user accounts and reading progress
remain application state. The reconciler targets the pinned Grimmory v3.5.0 API.
