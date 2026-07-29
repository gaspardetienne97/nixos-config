# Declarative Homelab Auth & Service Exposure — Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.
> Design doc: `docs/plans/2026-07-26-declarative-auth-design.md` — read it first.

**Goal:** One `homelab.services.<name>` attrset entry per service generates the Caddy vhost, cloudflared ingress, Authentik blueprint objects, and homepage tile; plus Google social login with invitation-gated enrollment so a friend can be onboarded from a single link.

**Architecture:** New shared NixOS option `homelab.services` (attrsOf submodule) that every service module registers into; caddy.nix / cloudflared.nix / homepage.nix / authentik.nix become consumers that map over the merged set. Authentik blueprints are generated YAML (string templating — blueprints need custom tags like `!Find`/`!KeyOf`/`!Env` that no serializer emits) symlinked into `/var/lib/authentik/blueprints/custom/` by the existing tmpfiles mechanism.

**Tech Stack:** NixOS modules, authentik-nix, Authentik blueprints, sops-nix, Caddy, cloudflared, gethomepage.

**Verification model (replaces TDD's red/green):** this repo has no test suite; every task ends with
1. `nix build .#nixosConfigurations.nixos.config.system.build.toplevel --no-link` (must succeed), and
2. where output is refactored, a **diff of the rendered artifact against a baseline** captured in Task 1.
Switches (`nixos-rebuild switch`) are run by Gaspard, not the executor — flag "READY TO SWITCH" checkpoints.

**Repo caveat:** the working tree/index is dirty with unrelated WIP. Every commit must be path-scoped: `git add <paths> && git commit -m "..." -- <paths>`. Never bare `git commit` (it would sweep the staged WIP in).

---

## Phase 1 — `homelab.services` abstraction (zero behavior change)

### Task 1: Capture baseline artifacts

**Files:** none (outputs to `/tmp/baseline/`)

**Step 1:** Build the current rendered configs:

```bash
mkdir -p /tmp/baseline
nix build .#nixosConfigurations.nixos.config.services.caddy.configFile -o /tmp/baseline/caddyfile
nix eval --json .#nixosConfigurations.nixos.config.services.cloudflared.tunnels | python3 -m json.tool > /tmp/baseline/cloudflared.json
nix eval --json .#nixosConfigurations.nixos.config.services.homepage-dashboard.services | python3 -m json.tool > /tmp/baseline/homepage.json
```

If the homepage attribute path differs, find it with `grep -n "services\." modules/system/homepage.nix` and adjust.

**Step 2:** Confirm all three files are non-empty. No commit (nothing changed).

### Task 2: Create the `homelab.services` option module

**Files:**
- Create: `modules/shared/homelab-services.nix`
- Modify: `systems/base/configuration.nix` (add import — check it imports `modules/shared/config.nix` already and mirror that pattern; if shared modules are imported elsewhere, follow that location instead)

**Step 1:** Write the module:

```nix
# Single source of truth for exposed homelab services.
# Service modules register entries; caddy/cloudflared/homepage/authentik
# consume the merged set. See docs/plans/2026-07-26-declarative-auth-design.md
{ lib, config, ... }:
let
  domain = config.defaultConfigurationOptions.websiteHostName;
in
{
  options.homelab = {
    domain = lib.mkOption {
      type = lib.types.str;
      default = domain;
      description = "Base domain for all exposed services.";
    };

    services = lib.mkOption {
      default = { };
      description = "Exposed services; each entry generates Caddy vhost, tunnel ingress, Authentik objects, homepage tile.";
      type = lib.types.attrsOf (lib.types.submodule ({ name, ... }: {
        options = {
          displayName = lib.mkOption {
            type = lib.types.str;
            default = name;
            description = "Human-readable name (Authentik app tile, homepage).";
          };
          subdomain = lib.mkOption {
            type = lib.types.str;
            description = "Subdomain under homelab.domain.";
          };
          port = lib.mkOption {
            type = lib.types.port;
            description = "Local port Caddy proxies to.";
          };
          auth = lib.mkOption {
            type = lib.types.enum [ "forward" "oidc" "public" ];
            default = "forward";
            description = "forward = Caddy forward_auth via Authentik embedded outpost; oidc = service does native OIDC (no forward auth, still gets Authentik app + policies); public = no auth, no Authentik objects.";
          };
          groups = lib.mkOption {
            type = lib.types.listOf lib.types.str;
            default = [ "homelab-admin" ];
            description = "Authentik groups granted access (policy bindings).";
          };
          icon = lib.mkOption {
            type = lib.types.nullOr lib.types.str;
            default = null;
            description = "Icon name, e.g. \"jellyfin.png\" (homepage) — Authentik uses initials otherwise.";
          };
          websockets = lib.mkOption {
            type = lib.types.bool;
            default = false;
            description = "Add Upgrade/Connection header_up lines to the Caddy proxy block.";
          };
          preserveHost = lib.mkOption {
            type = lib.types.bool;
            default = false;
            description = "Pass the original Host header upstream (Jellyfin needs this for correct redirect URIs) instead of the proxy_headers snippet default.";
          };
          extraCaddyConfig = lib.mkOption {
            type = lib.types.lines;
            default = "";
            description = "Extra Caddyfile lines inside this service's handle block.";
          };
          homepage = lib.mkOption {
            default = null;
            description = "Homepage tile; null = no tile.";
            type = lib.types.nullOr (lib.types.submodule {
              options = {
                category = lib.mkOption { type = lib.types.str; };
                description = lib.mkOption { type = lib.types.str; default = ""; };
                widget = lib.mkOption {
                  type = lib.types.nullOr (lib.types.attrsOf lib.types.anything);
                  default = null;
                  description = "Verbatim gethomepage widget attrset (API keys via {{HOMEPAGE_VAR_*}}).";
                };
              };
            });
          };
        };
      }));
    };
  };
}
```

**Step 2:** Add the import next to wherever `modules/shared/config.nix` is imported.

**Step 3:** Verify: `nix build .#nixosConfigurations.nixos.config.system.build.toplevel --no-link` → succeeds (option unused so far).

**Step 4:** Commit:
```bash
git add modules/shared/homelab-services.nix systems/base/configuration.nix
git commit -m "feat: add homelab.services single-source-of-truth option" -- modules/shared/homelab-services.nix systems/base/configuration.nix
```

### Task 3: Register all current services

**Files (modify, adding a `homelab.services.* = ...` block inside each module's existing `mkIf`):**
- `modules/system/immich.nix` → `immich = { subdomain = "photos"; port = 2283; auth = "oidc"; groups = [ "homelab-admin" "family" ]; homepage = { category = "Media & Entertainment"; ... }; }`
- `modules/system/monitoring.nix` → `grafana = { displayName = "Monitoring"; subdomain = "monitoring"; port = 3001; auth = "oidc"; websockets = true; }`
- `modules/system/homepage.nix` → `homepage = { displayName = "Homepage"; subdomain = "services"; port = 8082; auth = "forward"; groups = [ "homelab-admin" "family" ]; }` (no homepage tile for itself)
- `modules/system/ollama.nix` → `ollama = { displayName = "Ollama"; subdomain = "ai"; port = 11434; }`
- `modules/system/syncyomi.nix` → `syncyomi = { subdomain = "manga"; port = 8282; groups = [ "homelab-admin" "family" ]; }`
- `modules/system/firefly.nix` → `firefly = { subdomain = "finance"; port = 8080; groups = [ "homelab-admin" "family" ]; }` (module currently disabled on the host — the registration rides the same mkIf, so nothing is emitted; that's correct)
- `modules/system/nixarr.nix` → per-sub-service entries guarded by that sub-service's enable flag, e.g.:

```nix
homelab.services = lib.mkMerge [
  (lib.mkIf config.nixarr.jellyfin.enable {
    jellyfin = {
      displayName = "Jellyfin"; subdomain = "stream"; port = 8096;
      auth = "oidc"; groups = [ "homelab-admin" "family" "friends" ];
      websockets = true; preserveHost = true;
      homepage = { category = "Media & Entertainment"; description = "Media streaming server"; widget = { ... copy from current homepage.nix ... }; };
    };
  })
  (lib.mkIf config.nixarr.sonarr.enable   { sonarr   = { displayName = "Sonarr";   subdomain = "sonarr";   port = 8989; homepage = { category = "Media Management"; description = "TV series management"; widget = { ... }; }; }; })
  (lib.mkIf config.nixarr.radarr.enable   { radarr   = { displayName = "Radarr";   subdomain = "radarr";   port = 7878; homepage = { category = "Media Management"; description = "Movie management"; widget = { ... }; }; }; })
  (lib.mkIf config.nixarr.lidarr.enable   { lidarr   = { displayName = "Lidarr";   subdomain = "lidarr";   port = 8686; homepage = { category = "Media Management"; description = "Music management"; }; }; })
  (lib.mkIf config.nixarr.prowlarr.enable { prowlarr = { displayName = "Prowlarr"; subdomain = "prowlarr"; port = 9696; homepage = { category = "Media Management"; description = "Indexer management"; }; }; })
  (lib.mkIf config.nixarr.bazarr.enable   { bazarr   = { displayName = "Bazarr";   subdomain = "bazarr";   port = 6767; homepage = { category = "Media Management"; description = "Subtitle management"; }; }; })
  (lib.mkIf config.nixarr.readarr.enable  { readarr  = { displayName = "Readarr";  subdomain = "readarr";  port = 8787; homepage = { category = "Media Management"; description = "Book management"; }; }; })
  (lib.mkIf config.nixarr.transmission.enable { torrents = { displayName = "Torrents"; subdomain = "torrents"; port = 9091; homepage = { category = "Media Management"; description = "Torrent client"; }; }; })
  (lib.mkIf config.nixarr.jellyseerr.enable { jellyseerr = { displayName = "Jellyseerr"; subdomain = "requests"; port = 5055; groups = [ "homelab-admin" "family" ]; homepage = { ... }; }; })
];
```

Check the actual nixarr option names first (`grep -n "enable" modules/system/nixarr.nix` and nixarr docs) — sub-service flags may be `config.nixarr.<svc>.enable` or wrapped by this repo's own options. Match ports/groups exactly to the table in the design doc (which mirrors today's caddy.nix + blueprint).

**Not registered (stay hand-written in caddy.nix):** root website + www (`localhost:3000`, public), Authentik itself (`sso` → 9000, special Host handling), Authelia's `auth` vhost (dies in Phase 4).

**Every registration gets a `homepage` attr** (decision 2026-07-27: all services exposed and tiled). Copy existing tile config (icon/description/widget) verbatim from `modules/system/homepage.nix` where a tile already exists; for services without one today (bazarr, readarr, lidarr, prowlarr, torrents, ollama, syncyomi, grafana), add a plain tile (category + description, widget optional — widgets need API keys in the homepage env file, add later if wanted). Nextcloud's tile references a disabled service — give the nextcloud module a registration too (`cloud`/port per module) so the tile only appears when enabled; today it silently 502s.

**Step 2:** Verify build succeeds and the merged set looks right:

```bash
nix eval --json .#nixosConfigurations.nixos.config.homelab.services | python3 -m json.tool
```

Expect 14–16 entries matching today's caddy.nix subdomains (bazarr/readarr present; nextcloud/firefly absent because disabled).

**Step 3:** Commit (path-scoped, all touched modules).

### Task 4: Generate Caddy vhosts from the registry

**Files:**
- Modify: `modules/system/caddy.nix`

**Step 1:** Replace the hand-written per-service `@name`/`handle` blocks inside `virtualHosts.":8090".extraConfig` with:

```nix
virtualHosts.":8090".extraConfig =
  let
    domain = config.homelab.domain;
    svcBlock = name: svc: ''
      @${name} host ${svc.subdomain}.${domain}
      handle @${name} {
        ${lib.optionalString (svc.auth == "forward") "import auth_authentik"}
        reverse_proxy localhost:${toString svc.port} {
          ${if svc.preserveHost then ''
          header_up Host {http.request.host}
          header_up X-Real-IP {remote_host}
          header_up X-Forwarded-For {remote_host}
          header_up X-Forwarded-Proto https
          header_up X-Forwarded-Host {http.request.host}
          '' else "import proxy_headers"}
          ${lib.optionalString svc.websockets ''
          header_up Upgrade {>Upgrade}
          header_up Connection {>Connection}
          ''}
        }
        ${svc.extraCaddyConfig}
      }
    '';
  in
  ''
    # --- hand-written special cases ---
    @root host ${domain} www.${domain}
    handle @root { reverse_proxy localhost:3000 { import proxy_headers } }

    @sso host sso.${domain}
    handle @sso {
      # Authentik: pass original Host so it builds correct external URLs
      reverse_proxy localhost:9000 {
        header_up Host {http.request.host}
        header_up X-Real-IP {remote_host}
        header_up X-Forwarded-For {remote_host}
        header_up X-Forwarded-Proto https
        header_up X-Forwarded-Host {http.request.host}
      }
    }

    @auth host auth.${domain}
    handle @auth { reverse_proxy localhost:9092 { import proxy_headers } }

    # --- generated from homelab.services ---
    ${lib.concatStringsSep "\n" (lib.mapAttrsToList svcBlock config.homelab.services)}

    handle {
      respond "Service not found for host: {http.request.host}" 404
    }
  ''
```

Keep the snippets (`auth_authentik`, `proxy_headers`, `security_headers`) in `extraConfig` as-is. Delete the giant commented-out `/* virtualHosts ... */` graveyard while here (it's noise, not behavior).

**Step 2:** Diff against baseline:

```bash
nix build .#nixosConfigurations.nixos.config.services.caddy.configFile -o /tmp/new-caddyfile
diff <(caddy fmt /tmp/baseline/caddyfile 2>/dev/null || cat /tmp/baseline/caddyfile) \
     <(caddy fmt /tmp/new-caddyfile 2>/dev/null || cat /tmp/new-caddyfile)
```

Acceptable diffs: block ordering, whitespace, matcher names (`@jellyfin` vs `@stream`), the removed comment graveyard, and **new bazarr/readarr-style blocks only if they existed before** (they did — caddy had them; confirm nothing else appears/disappears). Anything semantic beyond that = stop and fix.

**Step 3:** `caddy validate --adapter caddyfile --config /tmp/new-caddyfile` (run via `nix shell nixpkgs#caddy` if needed). Expect: valid. (Env-var placeholder for the CF token may need `CF_API_TOKEN=dummy` exported.)

**Step 4:** Commit `modules/system/caddy.nix`.

### Task 5: Generate cloudflared ingress + homepage tiles

**Files:**
- Modify: `modules/system/cloudflared.nix`, `modules/system/homepage.nix`

**Step 1 (cloudflared):** replace the hand-written ingress attrset:

```nix
ingress =
  let domain = config.homelab.domain;
  in {
    "${domain}" = { service = "http://localhost:8090"; };
    "www.${domain}" = { service = "http://localhost:8090"; };
    "sso.${domain}" = { service = "http://localhost:8090"; };
    "auth.${domain}" = { service = "http://localhost:8090"; };  # dies in Phase 4
  }
  // lib.mapAttrs' (_: svc:
       lib.nameValuePair "${svc.subdomain}.${domain}" { service = "http://localhost:8090"; })
     config.homelab.services;
```

**Step 2 (homepage):** replace the hand-written `services` list with one grouped from the registry:

```nix
services =
  let
    tiles = lib.filterAttrs (_: svc: svc.homepage != null) config.homelab.services;
    byCategory = lib.groupBy (t: t.category) (lib.mapAttrsToList (name: svc: {
      inherit (svc.homepage) category description widget;
      inherit name svc;
    }) tiles);
  in
  lib.mapAttrsToList (category: entries: {
    ${category} = map (e: {
      ${e.svc.displayName} =
        { href = "https://${e.svc.subdomain}.${config.homelab.domain}"; }
        // lib.optionalAttrs (e.svc.icon != null) { icon = e.svc.icon; }
        // lib.optionalAttrs (e.description != "") { description = e.description; }
        // lib.optionalAttrs (e.widget != null) { widget = e.widget; };
    }) entries;
  }) byCategory;
```

Keep non-service tiles (e.g. "Personal Website") as a hand-written extra category appended to the generated list. Keep the widgets/env-file config untouched.

**Step 3:** Diff both against baseline:

```bash
nix eval --json .#nixosConfigurations.nixos.config.services.cloudflared.tunnels | python3 -m json.tool > /tmp/new-cloudflared.json
diff /tmp/baseline/cloudflared.json /tmp/new-cloudflared.json
nix eval --json .#nixosConfigurations.nixos.config.services.homepage-dashboard.services | python3 -m json.tool > /tmp/new-homepage.json
diff /tmp/baseline/homepage.json /tmp/new-homepage.json
```

Expected cloudflared diff: **+bazarr, +readarr** (drift fix — caddy routed them but the tunnel never did; they need Cloudflare DNS CNAMEs to actually resolve, see checkpoint note). Expected homepage diff: ordering/category grouping only.

**Step 4:** Full build + commit both files.

**READY TO SWITCH checkpoint #1 (Gaspard):** `sudo nixos-rebuild switch`, then spot-check: website root, one forward-auth service (sonarr), one OIDC service (grafana), homepage tiles render (including the new bazarr/readarr/lidarr/prowlarr/torrents/ollama/syncyomi tiles). Add `bazarr` and `readarr` CNAMEs in the Cloudflare dashboard (proxied, target `b80518d1-9def-4a06-bd24-e2ec0a18b12d.cfargotunnel.com`) — decision: all services are exposed.

---

## Phase 2 — Generated Authentik blueprints

### Task 6: Blueprint generator

**Files:**
- Create: `modules/system/authentik-blueprints.nix` (pure functions → YAML strings; imported by authentik.nix)
- Modify: `modules/system/authentik.nix`

**Step 1:** Generator emitting one YAML doc from `config.homelab.services` (string templating; `!Find`/`!KeyOf` tags are why we don't use a YAML serializer). Content per design doc §Blueprint generation:

- groups (union of all `groups` lists),
- per `auth == "forward"` service: proxyprovider (`state: present`, `mode: forward_domain`, `external_host`, `cookie_domain = homelab.domain`, token validities as today), application (slug = service name, `meta_launch_url`), policy bindings (one per group, `order` = list index),
- per `auth == "oidc"` service: application + policy bindings only (providers stay in the OIDC section),
- **embedded outpost**: 

```yaml
- model: authentik_outposts.outpost
  state: present
  identifiers:
    managed: goauthentik.io/outposts/embedded
  attrs:
    providers:
      - !KeyOf provider-<name>   # one per forward service
```

(Verify attr merge semantics on the outpost model against https://docs.goauthentik.io/customize/blueprints/v1/models — if `attrs.providers` replaces rather than merges that's what we want anyway.)

**Step 2:** In authentik.nix: `blueprintFile = pkgs.writeText "groups-apps.yaml" (generate config);` and point the existing tmpfiles `L+` rule at it, **keeping the filename** `groups-apps.yaml` (so no stale symlink lingers in `/var/lib/authentik/blueprints/custom/`). Same treatment for `oidc.yaml`: move the current hand-written content into the generator verbatim (it's already correct; keep `state: created` on the OAuth2 providers so client secrets never rotate).

**Step 3:** Verify generated YAML ≈ hand-written:

```bash
nix build .#nixosConfigurations.nixos.config.environment.etc  # or: nix eval the writeText path
nix eval --raw .#nixosConfigurations.nixos.config.<internal option holding the path> # simplest: temporarily `nix repl` and build the writeText
diff config/authentik/blueprint-groups-apps.yaml result-yaml  # expect ordering/format diffs only, same objects
python3 -c "import yaml,sys; yaml.SafeLoader.add_multi_constructor('!', lambda l,s,n: None); yaml.safe_load(open(sys.argv[1]))" <generated>  # parses
```

**Step 4:** Full toplevel build; commit `modules/system/authentik-blueprints.nix modules/system/authentik.nix`.

**READY TO SWITCH checkpoint #2 (Gaspard):** switch, then in Authentik admin → Customization → Blueprints: both blueprints applied without errors; Outposts → embedded outpost lists all forward providers; test forward auth on sonarr in a private window. Watch for **duplicate policy bindings** (script-era vs blueprint) — if present, delete script-created dupes in the UI once (they'll never come back).

### Task 7: Delete superseded static blueprint files

**Files:**
- Delete: `config/authentik/blueprint-groups-apps.yaml`, `config/authentik/blueprint-oidc.yaml`

Only after checkpoint #2 passes. `git rm` + build + commit.

---

## Phase 3 — Google login + invitation-gated enrollment

### Task 8: Google OAuth client (manual — Gaspard)

Google Cloud Console → APIs & Services → Credentials → Create OAuth client ID (Web application):
- Authorized redirect URI: `https://auth.gaspardetienne.com/source/oauth/callback/google/` (final domain — Task 11's sso→auth move happens first)
- OAuth consent screen: External, add yourself + test users initially.

Then: client **ID** goes in config (Task 9 option), client **secret** into sops:
`sops secrets/secrets.yaml` → append `GOOGLE_OAUTH_CLIENT_SECRET=...` line to the `authentik_env` entry (it's an env-file style secret; the new var rides the existing file).

### Task 9: Google source + enrollment flow blueprint

**Files:**
- Modify: `modules/system/authentik-blueprints.nix`, `modules/system/authentik.nix` (new option `modules.authentik.googleClientId` (nullOr str); `modules.authentik.domain` is `auth.gaspardetienne.com` after Task 11's move)

**Step 1:** Before writing YAML, verify current model/field names against docs (they drift between versions):
- https://docs.goauthentik.io/users-sources/sources/social-logins/google/cloud/
- https://docs.goauthentik.io/users-sources/user/invitations/
- The invitation example blueprint: `blueprints/example/flows-enrollment-2-stage.yaml` in the authentik repo, and `flow-default-source-enrollment.yaml`.

**Step 2:** Add a third generated blueprint `guest-onboarding.yaml` (only emitted when `googleClientId != null`), containing approximately:

```yaml
# Enrollment flow, gated by invitation
- model: authentik_flows.flow
  state: present
  id: flow-homelab-enrollment
  identifiers: { slug: homelab-enrollment }
  attrs:
    name: Homelab Enrollment
    title: Welcome! Create your account
    designation: enrollment
    authentication: require_unauthenticated

- model: authentik_stages_invitation.invitationstage
  state: present
  id: stage-invitation
  identifiers: { name: homelab-invitation-stage }
  attrs:
    continue_flow_without_invitation: false

# prompt stage (username/name/email prefilled from Google when present),
# user_write stage (create_users_as_inactive: false),
# user_login stage; flowstagebindings order 10/20/30/40.

# Group assignment from invitation fixed_data: expression policy bound to
# the user_write binding that reads request.context["prompt_data"]["groups_to_add"]
# and adds the group — copy the exact pattern from the invitations docs example.

# Google source
- model: authentik_sources_oauth.oauthsource
  state: present
  id: source-google
  identifiers: { slug: google }
  attrs:
    name: Google
    provider_type: google
    consumer_key: "<googleClientId from config>"
    consumer_secret: !Env GOOGLE_OAUTH_CLIENT_SECRET
    enrollment_flow: !KeyOf flow-homelab-enrollment
    authentication_flow: !Find [authentik_flows.flow, [slug, default-source-authentication]]
    user_matching_mode: email_link   # returning Google users link to their account by email

# Show the Google button on the login page
- model: authentik_stages_identification.identificationstage
  state: present
  identifiers: { name: default-authentication-identification }
  attrs:
    sources:
      - !KeyOf source-google
```

The exact prompt/user_write/policy YAML is the one part expected to need iteration — treat the docs examples as source of truth, not this sketch.

**Step 3:** Build; YAML parse check as in Task 6. Commit.

**READY TO SWITCH checkpoint #3 (Gaspard + executor together):**
1. Switch; blueprints page shows guest-onboarding applied.
2. Admin UI → Directory → Invitations → create invitation: flow `homelab-enrollment`, `fixed_data: {"groups_to_add": ["friends"]}`, expiry 7 days → copy link.
3. Private window + throwaway Google account: open link → Continue with Google → account created, lands in user portal showing **only Jellyfin**.
4. Negative test: visiting `https://auth.<domain>/if/flow/homelab-enrollment/` **without** an invite token must dead-end at the invitation stage.
5. Returning-user test: log out, log in via Google button on the normal login page → same account (email_link).

### Task 10: Invite helper script

**Files:**
- Create: `scripts/invite` (or a `writeShellApplication` in authentik.nix exposed in systemPackages — prefer the Nix-native form)

**Step 1:** Gaspard creates an API token in Authentik (admin → Tokens, intent: API) and adds it to sops as `authentik/api_token`.

**Step 2:** `writeShellApplication` named `homelab-invite`:

```bash
# usage: homelab-invite <name> <group> [days=7]
# POST /api/v3/stages/invitation/invitations/ with
#   {"name": "...", "expires": <now+days>, "single_use": true,
#    "flow": <pk of homelab-enrollment>, "fixed_data": {"groups_to_add": ["<group>"]}}
# then print https://auth.<domain>/if/flow/homelab-enrollment/?itoken=<pk>
```

Token read from the sops secret path at runtime; curl + jq; look up the flow pk via `GET /api/v3/flows/instances/homelab-enrollment/`.

**Step 3:** Test: `homelab-invite testfriend friends 1` → URL works in a private window. Commit.

---

## Phase 4 — Cleanup

### Task 11: Remove Authelia; move Authentik from `sso.` to `auth.` (decision 2026-07-27)

**Ordering note:** this task now runs BEFORE Tasks 8–10, so the Google OAuth
client and enrollment URLs are created against the final `auth.` domain.

**Files:**
- Delete: `modules/system/authelia.nix`, `config/authelia-users.yml`
- Modify: `systems/homelab/configuration.nix` (drop import + `authelia.enable`), `modules/shared/secrets.nix` (drop `authelia/*` secrets — file is read-protected for the executor; Gaspard edits or grants access), `secrets/secrets.yaml` (Gaspard: `sops` edit to remove authelia keys)
- Modify: `modules/system/caddy.nix` — the `@auth` block now serves Authentik (port 9000, `import preserve_host`); add an `@sso` block that 301-redirects `sso.<domain>/*` → `https://auth.<domain>{uri}` (transition alias for stale bookmarks/mobile apps; drop it in a later cleanup); delete the unused `(auth)` Authelia snippet
- Modify: `modules/system/cloudflared.nix` — keep both `auth.` and `sso.` ingress (both → 8090); `sso.` removable later with the redirect
- Modify: `modules/system/monitoring.nix` — the four Grafana OAuth URLs (`auth_url`, `token_url`, `api_url`, `signout_redirect_url`) change `sso.` → `auth.`; better: derive them from `config.modules.authentik.domain`
- Modify: `modules/system/authentik.nix` — `domain` option default is already `auth.gaspardetienne.com`; make sure everything derives from it

**Manual (Gaspard, after switch):**
- Immich admin → OAuth settings: issuer URL `sso.` → `auth.`
- Jellyfin SSO plugin config: OIDC endpoint `sso.` → `auth.`
- Users re-login once (Authentik session cookies are host-bound)
- Optionally later: delete `sso` CNAME in Cloudflare once nothing hits the redirect

Build + commit. Verify: `https://auth.<domain>` serves Authentik login, `https://sso.<domain>` redirects to it, Grafana OIDC round-trip works.

### Task 12: Remove imperative scripts and stale files

**Files:**
- Delete: `scripts/setup-authentik-*.py` (4 files), `scripts/setup-authentik-groups-scope.py`, `scripts/fix-jellyfin-redirect.py`, `secrets/secrets.yaml.backup`, `secrets/secrets.yaml.backup-20260228-023746`, `secrets/Building`

`git rm` (backups may be untracked-but-staged — check `git status` first; if they hold the only copy of anything, Gaspard confirms before deletion). Build + commit.

### Task 13: Documentation

**Files:**
- Modify: `README.md` — new section: "Adding a service" (the one-attrset workflow, 10 lines), "Inviting a friend" (`homelab-invite` usage), delete references to the Python scripts.

Commit.

**READY TO SWITCH checkpoint #4 (final):** switch; run through: root site, forward-auth service, OIDC service (Grafana login), Jellyfin SSO, guest portal view, invite flow. Done.

---

## Task-order dependencies (resequenced 2026-07-27: sso→auth move before Google work)

1 → 2 → 3 → 4/5 → checkpoint#1 → 6 → checkpoint#2 → 7 → **11 (authelia removal + sso→auth move) → checkpoint** → 8 (manual) → 9 → checkpoint#3 → 10 → 12/13.

## Known risk areas (from design doc)

- Blueprint vs script-created object reconciliation (dup policy bindings) — checkpoint #2 explicitly looks for it.
- Outpost `providers` list semantics on managed outpost — verify in docs; manual fallback is acceptable.
- Enrollment flow context (Google → invitation `fixed_data` carry-over) — iterate at checkpoint #3 with a throwaway account; upstream discussions flag this as the fiddly part.
