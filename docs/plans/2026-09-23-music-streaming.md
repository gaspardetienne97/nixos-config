# Declarative music streaming plan

Status: Navidrome comparison approved and declared September 23, 2026; activation remains with the owner. The original staged recommendation below is retained for context. See [comparison setup](../../README.md#compare-navidrome-and-jellyfin-for-music) for the implemented configuration and account setup.

## Recommendation

Start with **the existing Lidarr → shared music library → Jellyfin → Finamp stack**. This is the smallest change and best matches the preference for reuse. Validate it on iOS and Android before adding another server.

If a dedicated music interface, OpenSubsonic clients, smart playlists or music-specific integrations matter more than keeping one media server, **Navidrome is the recommended next addition**. Use the native NixOS module and the same files; keep Jellyfin as a fallback during evaluation. Navidrome and Lidarr have different jobs: Lidarr manages acquisition/imports, while Navidrome serves the library to listeners. [Lidarr](https://lidarr.audio/), [Navidrome overview](https://www.navidrome.org/docs/overview/).

This plan assumes streaming your own music collection, including remote and offline phone listening. It does not assume an unlimited subscription catalog or synchronized playback throughout the house. Multiroom playback is an optional later phase.

## What is already reusable

Repository declarations in [`nixarr.nix`](../../modules/system/nixarr.nix) currently provide:

- Native nixarr Lidarr, Prowlarr and VPN-confined qBittorrent services.
- `/data/library/music` as Lidarr's root folder; the current profile is `Any`, metadata profile `Standard`, and default monitoring is `all`.
- A `lidarr` qBittorrent category using `/data/qbittorrent/lidarr`.
- Hardlink imports, the `media` group and group-writable library directories.
- The existing `arr-sync.py` reconciliation for Lidarr's root/download client, which the pinned nixarr revision does not expose natively.
- Jellyfin, its Music library documented in the earlier audit, and the `stream.gaspardetienne.com` route. Recheck the live library and phone login after activation; configuration and past audit results are not current end-to-end playback tests.
- A shared service registry generating Caddy routes, Cloudflare ingress, Homepage tiles and Authentik objects.

Do not add another downloader, music directory tree, metadata database service or container runtime for music. Preserve the existing supplemental reconciliation while upstream lacks equivalent options; no new Python script is needed for streaming.

```mermaid
flowchart LR
  P[Prowlarr] --> L[Lidarr]
  L --> Q[qBittorrent through VPN]
  Q --> I[Lidarr import]
  O[Purchased music / CD rips] --> I
  I --> F["/data/library/music"]
  F --> J[Jellyfin: existing]
  J --> C[Finamp: iOS and Android]
  F --> N[Navidrome: optional native module]
  N --> A[Amperfy: iOS]
  N --> S[Symfonium: Android]
```

## Options and tradeoffs

| Option | Reuse / cost | Recommendation |
|---|---|---|
| Jellyfin + Finamp | Existing server and authentication; one music client on both phone platforms | Default first phase. Finamp supports music playback and offline downloads. [Finamp](https://github.com/finamp-app/finamp) |
| Navidrome + OpenSubsonic clients | One additional native daemon and its own user/library database; same music files | Preferred dedicated music-server upgrade. Offers a web player, transcoding, playlists and scrobbling. [Features](https://www.navidrome.org/docs/overview/) |
| Music Assistant | Another service and player/provider configuration | Add only for speaker control, multiroom playback or combining multiple music sources. It consumes sources such as Jellyfin/OpenSubsonic rather than replacing Lidarr. [Music Assistant](https://www.music-assistant.io/), [sources](https://www.music-assistant.io/music-providers/) |
| Plex/Plexamp | Another media-server ecosystem and account model | Not the default for this deployment; reuse Jellyfin or the native Navidrome module first |
| Enve Music | Alternative client, not a server | Keep as an optional trial. Its site currently lists iOS TestFlight and Android development; don't make the baseline depend on it. [Enve](https://envemedia.com/) |

Navidrome's current documentation also describes an **experimental Jellyfin API**. Do not rely on that to connect Finamp in the baseline: use Finamp with the existing Jellyfin server and supported OpenSubsonic clients with Navidrome. [Configuration options](https://www.navidrome.org/docs/usage/configuration/options/).

## Phase 1 — verify and finish the existing path

1. Check the active Lidarr/qBittorrent/Prowlarr connections and verify that music-capable indexers actually return results. Existing video indexers do not establish music coverage. Check artist metadata lookup as well as downloads.
2. Import a small representative sample: a normal album, a compilation, a multi-disc release and an album with non-ASCII tags. Use existing owned files for the first playback test so discovery problems do not obscure streaming problems.
3. Confirm Jellyfin's Music library points at `/data/library/music`, performs a scan, and exposes these albums to the intended user. Preserve existing IDs, playlists and user state.
4. Connect Finamp on iOS and Android to `https://stream.gaspardetienne.com`. Test the existing JellyfinSecurity authentication/device-pairing path; do not assume an Authentik password is a Jellyfin password.
5. Validate remote playback over cellular, background audio, gapless album playback where supported, seeking, artwork, playlists and offline downloads in airplane mode.

Stop here if the result meets the need. Add Navidrome when there is a concrete reason: preference for its web UI, a particular OpenSubsonic client, playlist/scrobbling requirements, or a demonstrated problem with the existing music experience.

### Library policy

Preserve existing files and current profiles during the initial audit. Proposed policy for new additions: choose wanted artists/albums explicitly rather than automatically acquiring every release. Keep existing lossy files; prefer FLAC for new archival copies if storage permits, and transcode for mobile bandwidth rather than maintaining a second lossy library. Confirm this preference before changing download/upgrade behavior.

Lidarr remains the normal writer/organizer. Prioritize correct album artist, album, disc/track numbers and artwork tags. [MusicBrainz Picard](https://picard.musicbrainz.org/) is an optional interactive repair tool; [beets](https://beets.io/) is an optional import/tagging tool if a substantial unorganized collection warrants it. Do not run either as a competing unattended organizer over Lidarr's library. Retagging hardlinked files in place can also change the seeding copy: work on independent staged copies before importing when repairs are necessary.

Do not assume the existing Recyclarr configuration covers Lidarr. Its documented workflow covers Sonarr/Radarr; keep music profile decisions separate. [Recyclarr](https://recyclarr.dev/guide/getting-started/).

## Phase 2 — native Navidrome, if selected

The pinned nixpkgs already contains **Navidrome 0.64.0** and `services.navidrome`. Unlike Grimmory, it needs no custom container packaging. Reuse `flake.lock`; no additional flake input or overlay is planned.

Implementation outline:

- Add `modules/system/navidrome.nix` with the usual `modules.navidrome.enable` wrapper; import/enable it in the homelab configuration only when proceeding with this phase.
- Set `services.navidrome.enable = true`, `settings.Address = "127.0.0.1"`, `settings.Port = 4533`, and `settings.MusicFolder = "${config.modules.nixarr.mediaDir}/music"`. Keep `openFirewall = false`.
- Reuse the native service user, SQLite database, service hardening and default state directory `/var/lib/navidrome`. Give the user supplementary membership of `media`; the pinned module mounts `MusicFolder` read-only inside the service. Verify actual traversal permissions and startup ordering after tmpfiles creation.
- Declare supported scan, sharing and cache settings through `services.navidrome.settings`, checking their names against the pinned version. Start with periodic scanning, public sharing disabled, and no optional plugins.
- Use `services.navidrome.environmentFile` backed by sops for any external-service secrets; never put credentials in `settings` or a generated store file.
- Register `music.gaspardetienne.com` once in `homelab.services`. Reuse the Caddy/Cloudflare/Homepage/Auth configuration consumers and document its DNS CNAME.
- Include Navidrome's state in the existing backup design with a consistent SQLite backup/snapshot or stopped-service copy. Cache is disposable; users, playlists, favorites and listening history are not. Verify the backup actually restores before calling this complete.

Jellyfin and Navidrome can read the same files without copying them. Their playlists, ratings and listening histories are separate application state; this plan does not promise automatic synchronization between the two servers.

### Authentication must work for phone apps

Do not place every Navidrome endpoint behind browser-only forward authentication. Navidrome documents a split setup: browser authentication through a trusted proxy, and native Subsonic authentication on `/rest/*`. [Externalized authentication](https://www.navidrome.org/docs/usage/integration/authentication/).

Proposed approach:

1. Keep the web UI behind Authentik and bootstrap the first administrator through that protected route. Initially, native Navidrome web login behind the gate is acceptable; trusted-header SSO is a separate refinement, not a prerequisite for streaming.
2. Extend the shared registry with an explicit, default-empty list of paths authenticated by the upstream application. For Navidrome only, match `/rest/*` before the catch-all forward-auth handler. This bypasses the proxy login, **not Navidrome authentication**. Do not misuse `auth = "oidc"`, which currently requires a native OIDC provider declaration, or mark the whole site `public` merely to make an app connect.
3. Strip client-supplied identity headers before proxying native API requests. If enabling trusted-header browser SSO later, trust only the local proxy and overwrite the identity header from Authentik. Never allow an API caller to choose an identity by supplying that header.
4. Create a normal Navidrome user for phone clients and use its native credentials. Authentik group membership alone does not revoke native API access; account disabling/password rotation must include Navidrome.
5. Keep public sharing disabled. Test exact path matching, rejected unauthenticated requests and spoofed headers, as well as successful client login. Preserve all existing service routing behavior.

The current registry's `extraCaddyConfig` is inserted after its normal proxy block. Do not assume appending a matcher there safely implements this split; change the shared route generator deliberately and test its generated Caddy configuration.

### Phone clients

| Server | iOS / iPadOS | Android | Configuration |
|---|---|---|---|
| Existing Jellyfin | Finamp | Finamp | `https://stream.gaspardetienne.com`; validate existing pairing |
| Optional Navidrome | [Amperfy](https://github.com/BLeeEZ/amperfy): open-source, offline listening and CarPlay | [Symfonium](https://symfonium.app/): paid client with offline caching and multiple server types | `https://music.gaspardetienne.com`; native Navidrome user credentials |

These are starting recommendations, not claims that every client feature is identical. Navidrome maintains an [app directory](https://www.navidrome.org/apps/) for alternatives. Server playlists/favorites can follow the same account where clients support them; an identical live queue, seamless device handoff and downloaded-file synchronization are not guaranteed. Test offline edits and conflict behavior before relying on them.

## Phase 3 — optional additions with a demonstrated need

- **Music Assistant:** the pinned nixpkgs has `services.music-assistant`, including selectable `jellyfin`/`opensubsonic` provider dependencies where supported by the pinned package. Use it for actual speaker/multiroom requirements, with narrowly scoped LAN discovery/streaming access. Its native module provisions the service and dependencies; provider accounts and player setup remain application state.
- **Scrobbling / discovery:** consider Navidrome's Last.fm/ListenBrainz support after playback is reliable. Choose one scrobbling path to avoid duplicate events; a separate analytics service is not required initially.
- **Music requests:** first use Lidarr's existing admin interface for selected additions. Evaluate a separate request frontend only if family self-service is needed; do not add another API integration merely to imitate the movie stack.

## Declarative boundary

Nix owns packages, services, paths, permissions, firewall/proxy behavior, supported settings, timers and secret-file references. Applications own accounts, sessions, desired albums, playlists, favorites and listening history unless an upstream module explicitly supports declaring them. Runtime state is backed up, not regenerated on every rebuild. Prefer native module options over API scripts; extend the existing small reconciler only for a specific required setting that upstream genuinely cannot declare.

## Validation and rollout

- Before changes: record library paths, music counts and existing user/playlist state; back up databases. Do not rename or move the collection during the streaming rollout.
- Evaluate NixOS and build the complete system. For a registry change, validate Caddy and compare existing routes; add focused checks for native API authentication and header spoofing.
- The owner runs `sudo nixos-rebuild switch --flake .#nixos`; do not activate on their behalf.
- After switching: verify service health, read-only media access for Navidrome, scan results, one import/hardlink, native login from both phone platforms, cellular playback and airplane-mode playback.
- For Navidrome: confirm database/state survives restart and test a backup restore. Reject login without credentials and verify revoked credentials stop working. Check CPU load while transcoding on the six-core host.
- Rollback: disable the optional Navidrome module and its registry entry, or switch to the prior generation. Keep its state and the shared music files; continue using Jellyfin/Finamp. Do not delete files or databases as part of rollback.

The owner elected to compare Navidrome now, so Phase 2's native server, shared-library access, split authentication routes and database backups are declared. Phase 1's phone/playback comparison remains an after-activation check. The lossless upgrade policy and speaker integration remain future choices; existing acquisition behavior is unchanged.
