# Per-service Authentik integration audit

**Date:** 2026-07-28
**Trigger:** Jellyfin's SSO plugin turned out to be archived, so its OIDC login
no longer works. This audits every service in `homelab.services` and picks the
best available integration for each.

## Summary

Only one service actually has a gap. The arr suite, qBittorrent, Ollama,
SyncYomi and Homepage have no OIDC support of their own and never will — for
those, Caddy forward auth against the embedded outpost *is* the correct
integration, and it is already in place. Grafana and Immich do native OIDC and
work. Jellyfin is the outlier, and it drags Jellyseerr along with it.

| Service | Today | Best available | Action |
|---|---|---|---|
| Grafana | native OIDC | native OIDC | none — working |
| Immich | native OIDC | native OIDC | none — working (needed `signing_key`) |
| Jellyfin | OIDC via archived plugin | **LDAP outpost** | replace, see below |
| Jellyseerr | forward auth | inherits Jellyfin accounts | follows from Jellyfin |
| Sonarr / Radarr / Lidarr / Prowlarr | forward auth + `auth.required = "External"` | same | none — correct already |
| Bazarr | forward auth | same | consider matching `auth.required` |
| qBittorrent (qui) | forward auth + own login | same | optionally drop its local login |
| Ollama | forward auth | same | none — API has no auth of its own |
| SyncYomi | forward auth | same | none |
| Homepage | forward auth | same | none — no user concept upstream |

## Jellyfin

> **Superseded 2026-07-29.** `ZL154/JellyfinSecurity` turned out to be a
> maintained plugin that does OIDC *and* covers native clients, so Jellyfin
> uses that instead of LDAP. See "Resolution" at the end of this section; the
> LDAP analysis below is kept because the outpost is still implemented and is
> the right answer for anything that genuinely cannot speak OIDC.

`9p4/jellyfin-plugin-sso` was **archived on 2026-05-12** ("tired of working on
this after all the years"), was self-described alpha, and only ever worked in
the web UI — native clients (Android TV, iOS, Kodi) could not use it.

One integration that covers native clients is Jellyfin's official
**LDAP-Auth plugin** pointed at an **Authentik LDAP outpost**:

- `authentik-outposts.ldap` is in nixpkgs (2025.12.4).
- authentik-nix already exposes `services.authentik-ldap.enable` with an
  `environmentFile` for `AUTHENTIK_HOST` / `AUTHENTIK_TOKEN`.
- The LDAP provider, its application and the outpost object can all be
  declared in `authentik-blueprints.nix`, including the outpost token (the
  same `key: !Env` trick used for the invite token).

Trade-offs to accept:

- **MFA is bypassed on the LDAP path.** LDAP is a bind with username and
  password; TOTP cannot be enforced there. Admin accounts should not rely on
  it.
- **Google-only users cannot use it.** This is the important interaction with
  the guest flow: someone onboarded via `homelab-invite google` has no password
  in Authentik, and LDAP bind needs one. They would have to set a password in
  the user portal, or be onboarded with `homelab-invite link` instead. Worth
  deciding which path is the default advice for people who want Jellyfin on a
  TV.
- One manual step remains: installing the LDAP-Auth plugin from Jellyfin's
  catalogue. Jellyfin plugins live in `/var/lib/jellyfin/plugins` and are not
  packaged in nixpkgs.

### Resolution: JellyfinSecurity

`ZL154/JellyfinSecurity` is maintained, requires Jellyfin 10.11+ (we run
10.11.11) and is a better fit than LDAP on every axis that made us consider it:

- **OIDC against Authentik**, so accounts with no password work — which removes
  the Google-only limitation that LDAP would have imposed.
- **Native clients are covered** by device pairing (approve the TV once from
  Setup → Devices Waiting for Approval) or per-device app passwords, rather
  than by exposing an LDAP bind.
- MFA is preserved instead of bypassed, and it adds TOTP, passkeys, brute-force
  banning and an audit log.
- No extra outpost service to run.

Redirect URI: `https://stream.gaspardetienne.com/TwoFactorAuth/Oidc/Callback/<slug>`,
where the slug comes from the provider's name inside the plugin — keep it
called "Authentik" so it matches the generated blueprint.

Plugin settings that the working configuration needs:

- **Scopes** must include `groups`, i.e. `openid profile email groups`.
  authentik only emits a scope mapping the client actually asks for, so without
  it every account looks group-less and sign-in fails with "not in a group
  allowed to sign in here".
- **Allowed groups** `homelab-admin`, `family`, `friends`; **Admin groups**
  `homelab-admin`. Enter them as plain values — punctuation pasted from
  formatted text ends up inside the comparison.
- **Username claim** `preferred_username`, so accounts are named `alice` rather
  than a UUID.
- **Auto-create accounts** with a **template user**, otherwise every new person
  needs a hand-made Jellyfin account and sign-in fails with "No matching
  Jellyfin account". Existing accounts (yours) are attached instead through
  Setup > Link a new provider; note upstream issue #95, where link state can be
  lost before the callback.

The LDAP outpost remains implemented behind `modules.authentik.ldapOutpost`,
now set to `false`.

## Jellyseerr

> Superseded by the December 2026 Seerr rollout: the explicitly approved OIDC
> preview is now pinned in `modules/system/seerr-preview.nix`, with a native
> Authentik provider and access for admins, family, and friends. Existing users
> link Authentik in Profile → Settings → Linked Accounts. See README.md.

Upstream OIDC is still **preview-only** (`preview-new-oidc` image); the stable
release has no OIDC. No action needed: Jellyseerr authenticates users against
Jellyfin, so once Jellyfin binds to LDAP, Jellyseerr inherits the same
accounts. Keep forward auth in front of it as the outer gate.

## The rest

The arr apps already have `auth.required = "External"` set in `nixarr.nix`,
which is exactly right: it tells them to trust the authenticated request from
the reverse proxy instead of showing their own login. Bazarr should be checked
for the equivalent setting. qBittorrent's qui WebUI still has its own login
behind forward auth — double authentication, which can be relaxed to
whitelisting localhost now that nothing reaches it except Caddy.

Ollama has no authentication of its own at all, which makes forward auth the
only thing standing in front of an unauthenticated inference API. Worth
keeping admin-only.

## Proposed order of work

1. LDAP outpost declared in blueprints (provider, application, outpost, token)
   plus `services.authentik-ldap` wired to a sops secret.
2. Install and configure Jellyfin's LDAP-Auth plugin; verify a native client
   logs in with an Authentik account.
3. Decide and document the guest-onboarding default (password vs Google) in
   light of the LDAP limitation.
4. Small cleanups: Bazarr `auth.required`, qBittorrent local login.
