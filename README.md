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

Managed declaratively via `modules/system/nixarr.nix` using the [nixarr dev branch](https://github.com/nix-media-server/nixarr/tree/dev).

### Directory Layout (trash-guides compliant)

```
/data
├── library/          # Final media library (nixarr manages)
│   ├── movies/       # Radarr root folder
│   ├── shows/        # Sonarr root folder
│   ├── music/        # Lidarr root folder
│   ├── books/        # Readarr root folder
│   └── audiobooks/
├── qbittorrent/      # Download staging (per-arr subdirs)
│   ├── radarr/
│   ├── sonarr/
│   ├── lidarr/
│   └── readarr/
└── .state/nixarr/    # Service state and API keys
```

Hardlinks work because downloads and library share the same `/data` filesystem.

### Download Client

qBittorrent runs in a VPN network namespace. Arr apps connect to it at `192.168.15.1:8085` (VPN bridge). The qui WebUI proxies on port `5252`.

### Indexers

Most public indexers are Cloudflare-protected and require the FlareSolverr proxy (`http://localhost:8191`) to be configured in Prowlarr UI (Settings → Indexers → Proxies). The `flaresolverr` tag is used to route indexers through it.

Declarative indexers in `nixarr.nix` (currently active): 1337x, EZTV, Nyaa.si, The Pirate Bay, SubsPlease, YTS.
Commented out pending re-enable: Internet Archive (timeout), LimeTorrents (timeout), DigitalCore (needs sops secret).

### Quality Management

Recyclarr runs daily and syncs quality definitions and custom formats from trash-guides to Radarr and Sonarr. Quality profiles must exist in Radarr/Sonarr before scores are assigned:
- Radarr: `HD Bluray + WEB`, `UHD Bluray + WEB`
- Sonarr: `WEB-1080p`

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
sudo systemctl start nixarr-recyclarr.service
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
- [ ] **Finish arr stack setup** — complete manual steps from the nixarr setup guide:
  - Radarr/Sonarr: Media Management → enable hardlinks, chmod 775, verify root folders
  - Radarr/Sonarr: create quality profiles (`HD Bluray + WEB`, `UHD Bluray + WEB`, `WEB-1080p`) so recyclarr can assign scores
  - Lidarr: add root folder `/data/library/music`
  - Readarr: add root folder `/data/library/books`
  - Bazarr: configure language profiles and subtitle providers
  - Jellyfin: verify libraries point to `/data/library/{movies,shows,music,books}`
  - Jellyseerr: complete Sonarr connection (mirrors Radarr setup already done)
- [ ] **qBittorrent categories** — set sonarr/radarr/lidarr/readarr categories in the qBittorrent WebUI (`:5252`)
- [ ] **DigitalCore indexer** — add API key to sops, uncomment in nixarr.nix + secrets.nix
- [ ] **Re-enable Internet Archive / LimeTorrents** — retry when servers are stable

### Other Services
- [ ] **Immich** — photo management service (was previously active, needs re-enabling)
- [ ] **Firefly III** — personal finance tracking (was previously active, needs re-enabling)

### nixarr — Available but Not Yet Enabled
These services are available in the nixarr dev branch and can be added to `modules/system/nixarr.nix`:
- [ ] **audiobookshelf** (`nixarr.audiobookshelf.enable`) — self-hosted audiobook and podcast server with mobile app sync
- [ ] **autobrr** (`nixarr.autobrr.enable`) — torrent automation: race for releases, cross-seeding, IRC announce filtering
- [ ] **komga** (`nixarr.komga.enable`) — manga and comic book server with OPDS support (pairs well with Mihon)
- [ ] **sabnzbd** (`nixarr.sabnzbd.enable`) — Usenet (NZB) download client, complement to qBittorrent
- [ ] **anchorr** (`nixarr.anchorr.enable`) — new in nixarr dev, investigate what it does
- [ ] **shelfmark** (`nixarr.shelfmark.enable`) — new in nixarr dev, investigate what it does
- [ ] **ddns** (`nixarr.ddns.enable`) — dynamic DNS updater (useful if server IP is not static)
- Note: `readarr` was removed from the nixarr dev branch in a recent commit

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
