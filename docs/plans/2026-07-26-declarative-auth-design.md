# Declarative Homelab Auth & Service Exposure — Design

**Date:** 2026-07-26
**Status:** Validated with Gaspard (brainstorming session)

## Goal

Make service exposure and access control fully declarative, and support a
Pangolin-style guest flow: send a friend an invitation link, they sign in with
Google (or create a local account), and land with access to exactly the
services their group grants — all from one account.

## Decisions made

| Decision | Choice | Rationale |
|---|---|---|
| Architecture | **Keep cloudflared + Caddy + Authentik** (not Pangolin, not another IdP) | Pangolin's Google/OIDC login is a paid tier, it replaces the whole ingress stack, and it would regress the existing native OIDC integrations (Grafana/Immich/Jellyfin). Authentik already supports the target flow — declaratively, via blueprints. |
| Guest onboarding | **Invitation-gated enrollment** (self-signup closed) | Matches "give a friend a link" exactly; nobody uninvited can register. Invitation links carry the target group. |
| Guest landing page | **Authentik user portal** (`/if/user/`) | Per-user app tiles by construction (driven by the same policy bindings). Homepage has no user concept (upstream declined multi-user) and stays as the admin ops dashboard. |
| Declarative mechanism | **Authentik blueprints generated from Nix** (not Terraform) | Blueprints are Authentik-native, already deployed via tmpfiles symlinks; no extra state backend or apply step. |
| Source of truth | **`homelab.services.<name>` NixOS option** | One attrset entry per service generates Caddy vhost, cloudflared ingress, Authentik blueprint objects, and homepage tile. |

## Architecture

### The `homelab.services` interface

A new module `modules/shared/homelab-services.nix` defines:

```nix
options.homelab.services = lib.mkOption {
  type = lib.types.attrsOf (lib.types.submodule {
    options = {
      subdomain   = ...;  # str, e.g. "stream"
      port        = ...;  # port on localhost
      auth        = ...;  # enum: "forward" | "oidc" | "public"
      groups      = ...;  # list of group names granted access
      displayName = ...;  # for Authentik app tile / homepage
      icon        = ...;  # optional, homepage + authentik tile
      homepage    = ...;  # optional submodule: category, description, widget
      extraCaddyConfig = ...; # optional lines merged into the vhost
    };
  });
  default = { };
};
```

Semantics of `auth`:
- `forward` — Caddy `forward_auth` against the embedded outpost; blueprint gets
  a proxy provider (forward_domain), application, policy bindings, and the
  provider is added to the embedded outpost's provider list.
- `oidc` — no forward auth in Caddy (service authenticates natively);
  blueprint gets application + policy bindings only. The OAuth2 providers for
  Grafana/Immich/Jellyfin keep their existing `state: created` blueprint
  entries and sops-stored client secrets (untouched).
- `public` — no auth, no Authentik objects (website root, www).

### Registration pattern

Each service module registers its own entry inside its existing
`config = lib.mkIf config.modules.<name>.enable { ... }` block — the
`modules.*.enable` pattern is unchanged; this extends it. Grouped flake
services (nixarr) register one entry per exposed sub-service, each guarded by
that sub-service's own enable flag (`lib.mkIf config.nixarr.jellyfin.enable`).
The NixOS module system merges all contributions.

### Consumers (aggregators)

- **caddy.nix** — maps over `homelab.services`, emits one `@name host …` /
  `handle` block per service on the `:8090` tunnel listener, importing
  `auth_authentik` when `auth == "forward"`. Hand-written special cases
  (Authentik's own vhost, Jellyfin websocket headers) move into
  `extraCaddyConfig` or stay as explicit non-generated blocks.
- **cloudflared.nix** — ingress attrset generated:
  `"${subdomain}.${domain}" = { service = "http://localhost:8090"; }`.
- **homepage.nix** — tiles generated from entries with `homepage` set;
  admin-only dashboard, unchanged behavior otherwise.
- **authentik.nix** — generates blueprint YAML from the service set (below).

### Blueprint generation

Blueprints use custom YAML tags (`!Find`, `!KeyOf`) that no YAML serializer
emits, so generation is **string templating in Nix** (`pkgs.writeText` per
blueprint), not `pkgs.formats.yaml`. Generated files land in the Nix store and
are symlinked into `/var/lib/authentik/blueprints/custom/` via the existing
tmpfiles mechanism. Generated content:

1. **Groups** — from the union of all `groups` lists (admin/family/friends today).
2. **Proxy providers + applications + policy bindings** — one set per
   `auth == "forward"` service; replaces `blueprint-groups-apps.yaml`.
3. **Embedded outpost assignment** — an `authentik_outposts.outpost` entry
   (identified by `managed: goauthentik.io/outposts/embedded`) listing every
   forward-auth provider. This removes today's manual "add providers to
   outpost in the UI" step (currently documented only in a script epilogue).
4. **OIDC providers** — existing `blueprint-oidc.yaml` content folded in,
   keeping `state: created` so client secrets never rotate under sops-configured
   consumers.
5. **Google social login source** (`authentik_sources_oauth.oauthsource`,
   `provider_type: google`) — client ID from config, client secret referenced
   via `!Env` with the env var added to the sops-managed `authentik_env` file.
6. **Invitation-gated enrollment flow** — enrollment flow (designation
   `enrollment`) whose first stage is an invitation stage with
   `continue_flow_without_invitation: false`; prompt + user-write stages; the
   Google source's `enrollment_flow` points at it so "Continue with Google"
   from an invite link enrolls via Google. Invitation objects themselves are
   runtime data, minted in the admin UI or via a small API helper script
   (`invite <name> <group> <expiry>` → prints URL); the invitation's
   `fixed_data` sets the target group, applied by an expression policy /
   user-write stage.

Exact model names and flow wiring are verified against authentik docs during
implementation (reference: docs.goauthentik.io — invitations, social-logins/
google, blueprints/models).

## Migration & compatibility notes

- Objects previously created by the Python scripts used the same names/slugs
  the blueprints use as identifiers, so blueprint application reconciles
  rather than duplicates. Verify on first apply (`ak apply_blueprint` logs /
  admin UI Blueprints page) — especially policy bindings, which the scripts
  and blueprint both create.
- Phase 1 must be a **pure refactor**: generated Caddyfile/ingress compared
  against today's (e.g. diff of rendered Caddyfile from the built system)
  before anything behavioral changes.
- `AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS` stays in the env file (critical for
  Cloudflare Tunnel redirects — see comment in authentik.nix).

## Deletions (validated)

- `modules/system/authelia.nix`, `config/authelia-users.yml`, its sops
  secrets and the disabled import (dormant fallback, superseded).
- `scripts/setup-authentik-*.py`, `scripts/fix-jellyfin-redirect.py`
  (superseded by blueprints; the invite helper is new and API-based).
- `secrets/secrets.yaml.backup*`, `secrets/Building` (stale artifacts in git).
- The commented-out virtualHosts graveyard in caddy.nix.

## Prerequisites (manual, Gaspard)

1. Google Cloud Console OAuth client (web application; redirect URI
   `https://sso.gaspardetienne.com/source/oauth/callback/google/`) — client ID
   into config, secret into sops (`authentik_env`).

## Rollout phases

Each phase ends at a buildable config, verified with
`nixos-rebuild dry-activate` (via nix-agent); Gaspard runs the actual
switches and live tests.

1. **Phase 1 — abstraction, zero behavior change.** Add `homelab.services` +
   registrations in each module; generate Caddy/cloudflared/homepage; verify
   generated output ≡ current output.
2. **Phase 2 — generated blueprints.** Replace hand-written blueprint YAML
   with generated files (groups, proxy providers, apps, bindings, outpost,
   OIDC). Verify blueprint apply is clean and forward auth still works.
3. **Phase 3 — guest flow.** Google source, invitation-gated enrollment flow,
   invite helper script, Authentik portal as guest landing. Test with a real
   invite + a Google account.
4. **Phase 4 — cleanup.** Deletions listed above; README/docs update.

## Risks

- **Blueprint reconciliation vs. script-created objects** (dup bindings) —
  mitigated by identifier match + verification step in Phase 2.
- **Outpost entry shape** (managed-identifier update semantics) — verify
  against docs; fallback is a one-time manual assignment, no worse than today.
- **Enrollment-flow subtleties** (Google→invitation context carry-over) — a
  known-fiddly area per upstream discussions; Phase 3 includes explicit
  end-to-end testing with a throwaway Google account before inviting real
  friends.
