# Authentik blueprint generator — NOT a NixOS module.
#
# Imported from authentik.nix as:
#   import ./authentik-blueprints.nix { inherit lib config; }
# Returns { groupsApps = <yaml string>; oidc = <yaml string>; } which
# authentik.nix materialises with pkgs.writeText and symlinks into
# /var/lib/authentik/blueprints/custom/.
#
# Blueprint YAML relies on authentik's custom tags (!Find, !KeyOf) which no
# YAML serializer emits, so the documents are built by string templating from
# the homelab.services registry (modules/shared/homelab-services.nix).
{ lib, config }:

let
  iconUrl = import ../shared/dashboard-icon-url.nix;
  domain = config.homelab.domain;
  services = config.homelab.exposedServices;
  url = svc: "https://${svc.subdomain}.${domain}";

  forwardServices = lib.filterAttrs (_: s: s.auth == "forward") services;
  oidcServices = lib.filterAttrs (_: s: s.auth == "oidc") services;
  forwardKeys = lib.attrNames forwardServices; # attrNames is sorted → deterministic output
  oidcKeys = lib.attrNames oidcServices;

  # OAuth2 providers/apps are hand-maintained in this table: their client
  # credentials live outside Nix (Immich's DB, Jellyfin's plugin config, sops
  # for Grafana), so the blueprint never declares client_id/client_secret and
  # relies on partial updates to leave them alone. One entry per native-OIDC
  # integration; the attr name must match the homelab.services registry key.
  # Adding/removing an OIDC integration is a single edit here.
  oidcProviders = {
    jellyseerr = {
      appName = "Seerr";
      redirectUris = [
        "${url services.jellyseerr}/login"
        "${url services.jellyseerr}/profile/settings/linked-accounts"
      ];
      grantTypes = [ "authorization_code" "refresh_token" ];
    };
    grafana = {
      appName = "Grafana";
      redirectUris = [ "${url services.grafana}/login/generic_oauth" ];
    };
    immich = {
      # Display name only ("OIDC" suffix dropped per user decision);
      # the app slug stays immich-oidc — blueprint apply renames in place.
      appName = "Immich";
      redirectUris = [
        "${url services.immich}/auth/login"
        "app.immich:/"
      ];
    };
    headscale = {
      appName = "Headscale";
      redirectUris = [ "${url services.headscale}/oidc/callback" ];
      # headscale reads these from its config file, so they cannot be whatever
      # authentik happens to generate; the secret comes from the same sops
      # value both sides see.
      clientId = "headscale";
      clientSecretEnv = "HEADSCALE_OIDC_SECRET";
    };
    nextcloud = {
      appName = "Nextcloud";
      # user_oidc's callback, with and without Nextcloud's front controller.
      redirectUris = [
        "${url services.nextcloud}/apps/user_oidc/code"
        "${url services.nextcloud}/index.php/apps/user_oidc/code"
      ];
      # Fixed like headscale: nextcloud-oidc-provider.service passes the same
      # client id and the sops secret to `occ user_oidc:provider`.
      clientId = "nextcloud";
      clientSecretEnv = "NEXTCLOUD_OIDC_SECRET";
      # Created after authentik's grant_types backfill; see mkOauth2Provider.
      grantTypes = [
        "authorization_code"
        "refresh_token"
      ];
    };
    grimmory = {
      appName = "Grimmory";
      # Grimmory's OIDC docs: exact callback; public client using PKCE. The
      # second is the mobile app's (Grimmory's default oidc_redirect_uris);
      # PKCE keeps an intercepted code useless to another app on the scheme.
      redirectUris = [
        "${url services.grimmory}/oauth2-callback"
        "grimmory://oauth2-callback"
      ];
      clientId = "grimmory";
      clientType = "public";
      # Grimmory asks for refresh tokens.
      extraScopes = [ "offline_access" ];
      grantTypes = [
        "authorization_code"
        "refresh_token"
      ];
    };
    jellyfin = {
      appName = "Jellyfin";
      # JellyfinSecurity plugin; the last path segment is the slug of the
      # provider as named inside the plugin, so keep that provider called
      # "Authentik". The old 9p4 SSO plugin used /sso/OID/redirect/Authentik
      # and is archived — see docs/plans/2026-07-28-service-auth-integration.md.
      redirectUris = [ "${url services.jellyfin}/TwoFactorAuth/Oidc/Callback/authentik" ];
    };
  }
  # Gated with the site's own wiring in personal-website.nix: the provider
  # pins client_secret to !Env PERSONAL_WEBSITE_OIDC_SECRET, so applying it
  # before that value exists in authentik's environmentFile would create a
  # provider with no usable secret.
  // lib.optionalAttrs config.modules.website.auth.enable {
    personal-website = {
      appName = "Personal Site";
      # Served at the apex by caddy.nix's @root handler, so there is no
      # homelab.services entry and no subdomain of its own; launchUrl, icon
      # and groups live here instead. See tableOnlyOidc.
      launchUrl = "https://${domain}";
      icon = "svelte.png";
      # Deliberately narrow. The site creates an account on first sign-in for
      # anyone authentik lets through, and it is a personal site — see
      # handoff/homelab-auth.md in the website repo.
      groups = [ "homelab-admin" ];
      # Better Auth's callback. The provider id "authentik" is part of the
      # path, so this URI is not freely chosen.
      redirectUris = [ "https://${domain}/api/auth/callback/authentik" ];
      # Fixed like headscale and nextcloud: the site reads the same sops value
      # through its EnvironmentFile, so both ends must agree up front rather
      # than using whatever authentik would generate.
      clientId = "personal-website";
      clientSecretEnv = "PERSONAL_WEBSITE_OIDC_SECRET";
      # Required: this provider is created fresh, and authentik 2026.8 refuses
      # any flow absent from grant_types (only providers predating migration
      # 0032 were backfilled). Without this the authorization-code flow is
      # rejected and sign-in fails.
      grantTypes = [
        "authorization_code"
        "refresh_token"
      ];
    };
  }
  # client_secret is !Env PAPERLESS_OIDC_SECRET, from sops
  # paperless/oidc_secret through paperless.nix's authentik-paperless.env.
  // lib.optionalAttrs (config.modules.paperless.enable or false) {
    paperless = {
      appName = "Paperless";
      # django-allauth's OpenID Connect callback; "authentik" is the
      # provider_id in PAPERLESS_SOCIALACCOUNT_PROVIDERS (paperless.nix).
      redirectUris = [ "${url services.paperless}/accounts/oidc/authentik/login/callback/" ];
      clientId = "paperless";
      clientSecretEnv = "PAPERLESS_OIDC_SECRET";
      grantTypes = [
        "authorization_code"
        "refresh_token"
      ];
    };
  }
  # client_secret is !Env SURE_OIDC_SECRET, from sops sure/oidc_secret
  # through sure.nix's authentik-sure.env.
  // lib.optionalAttrs (config.modules.sure.enable or false) {
    sure = {
      appName = "Sure";
      # omniauth's openid_connect strategy (Sure's config/auth.yml).
      redirectUris = [ "${url services.sure}/auth/openid_connect/callback" ];
      clientId = "sure";
      clientSecretEnv = "SURE_OIDC_SECRET";
      # Sure signs in or links an account only for a verified email.
      emailVerified = true;
      grantTypes = [
        "authorization_code"
        "refresh_token"
      ];
    };
  }
  # The Hermes phone app (modules/second-brain/phone.nix), served on the tailnet
  # only: table-only, no registry entry. Whoever gets through can run commands
  # as Hermes, hence the admin group and a consent page on every sign-in.
  // lib.optionalAttrs (config.modules.secondBrain.enable && config.modules.secondBrain.phone.enable) {
    hermes = {
      appName = "Hermes";
      launchUrl = config.modules.secondBrain.phone.url;
      icon = "hermes.png";
      groups = [ "homelab-admin" ];
      redirectUris = [ "${config.modules.secondBrain.phone.url}/auth/callback" ];
      clientId = "hermes";
      clientType = "public"; # PKCE; Hermes checks the ID token itself
      authorizationFlow = "default-provider-authorization-explicit-consent";
      extraScopes = [ "offline_access" ];
      grantTypes = [
        "authorization_code"
        "refresh_token"
      ];
    };
  }
  # client_secret is !Env LINKWARDEN_OIDC_SECRET, generated by linkwarden.nix.
  // lib.optionalAttrs (config.modules.linkwarden.enable or false) {
    linkwarden = {
      appName = "Linkwarden";
      # NextAuth's callback; "authentik" is its provider id.
      redirectUris = [ "${url services.linkwarden}/api/v1/auth/callback/authentik" ];
      clientId = "linkwarden";
      clientSecretEnv = "LINKWARDEN_OIDC_SECRET";
      # Linkwarden links the prepared owner account only for a verified email.
      emailVerified = true;
      grantTypes = [
        "authorization_code"
        "refresh_token"
      ];
    };
  }
  // lib.optionalAttrs (config.modules.secondBrain.enable && config.modules.secondBrain.mcp.enable) (
    let
      # MCP clients sign in through these. The apps call back to their own
      # servers; Claude Code and Codex listen on a random local port.
      claudeApps = [
        "https://claude.ai/api/mcp/auth_callback"
        "https://claude.com/api/mcp/auth_callback"
      ];
      # ChatGPT gives each connector its own callback (seen in the Phase 2
      # spike); its form shows it before the connector is created. Safe as a
      # pattern only for confidential clients: a connector still needs the secret.
      chatgptConnectors = {
        mode = "regex";
        url = ''https://chatgpt\.com/connector/oauth/[A-Za-z0-9_-]+'';
      };
      localCallback = {
        mode = "regex";
        url = ''http://(localhost|127\.0\.0\.1):[0-9]+/.*'';
      };
      mcpProvider = extra: {
        grantTypes = [
          "authorization_code"
          "refresh_token"
        ];
        extraScopes = [ "offline_access" ]; # the apps keep a refresh token
      } // extra;
    in
    {
      # Personal scope: the phone apps and the owner's own machines. The
      # client ids are pinned: sba-mcp maps each to its scope (mcp.nix).
      sba = mcpProvider {
        appName = "Second Brain Assistant";
        clientId = "sba";
        redirectUris = claudeApps ++ [
          chatgptConnectors
          localCallback
        ];
      };
      # Work scope: the work Mac's agents (Claude Code, Codex, Al) see only
      # shared notes. Table-only: it shares sba's subdomain, so it has
      # no registry entry. Public (PKCE, no secret): Codex would keep a secret
      # in plain text in ~/.codex/config.toml (seen in the Phase 2 spike).
      # Without a secret, any web app could be set up with this client id, so
      # codes only go to a local listener (the CLIs), and the consent page
      # makes a stray sign-in link visible instead of silently approved.
      sba-work = mcpProvider {
        appName = "Second Brain Assistant (work)";
        clientId = "sba-work";
        clientType = "public";
        authorizationFlow = "default-provider-authorization-explicit-consent";
        launchUrl = "https://sba.${domain}/";
        icon = "obsidian.png";
        groups = [ "homelab-admin" ];
        redirectUris = [ localCallback ];
      };
      # Work scope for the work Claude and ChatGPT web accounts (company
      # workspaces): confidential, so a connector needs the secret, which lives
      # only in those connectors' settings; consent page as for sba-work.
      sba-work-web = mcpProvider {
        appName = "Second Brain Assistant (work web)";
        clientId = "sba-work-web";
        authorizationFlow = "default-provider-authorization-explicit-consent";
        launchUrl = "https://sba.${domain}/";
        icon = "obsidian.png";
        groups = [ "homelab-admin" ];
        redirectUris = claudeApps ++ [ chatgptConnectors ];
      };
    }
  );
  knownOidcKeys = lib.attrNames oidcProviders;

  # A service registering auth = "oidc" without a matching provider/app above
  # would get policy bindings pointing at nothing — fail loudly at eval instead.
  checkedOidcKeys = map (
    key:
    if lib.elem key knownOidcKeys then
      key
    else
      throw ''
        homelab.services.${key} is registered with auth = "oidc" but has no OAuth2
        provider/application blueprint: add an OAuth2 provider + app for ${key} to
        authentik-blueprints.nix oidcProviders table.''
  ) oidcKeys;

  groupUnion = svcs: lib.unique (lib.naturalSort (lib.concatMap (s: s.groups) (lib.attrValues svcs)));
  allGroups = groupUnion services;

  # Providers in oidcProviders with no homelab.services entry. The registry
  # gives every service one subdomain vhost, which cannot describe the
  # personal site: caddy.nix serves it at the apex from a hand-written @root
  # handler. Such providers are declared in the table only and carry their own
  # launchUrl, icon and groups.
  tableOnlyOidc = lib.filterAttrs (key: _: !(services ? ${key})) oidcProviders;

  # Table groups win over the registry's, so a table-only provider can be
  # scoped more tightly than the service it sits next to.
  oidcGroupsFor = key: oidcProviders.${key}.groups or oidcServices.${key}.groups;
  oidcGroups = lib.unique (
    lib.naturalSort (lib.concatMap oidcGroupsFor (lib.attrNames oidcProviders))
  );

  header = ''
    # GENERATED from homelab.services by modules/system/authentik-blueprints.nix
    # — do not edit in Authentik UI (manual changes to managed fields are overwritten).
  '';

  # Indent every non-empty line by two spaces so entries sit under "entries:".
  indent =
    s: lib.concatMapStringsSep "\n" (l: if l == "" then l else "  " + l) (lib.splitString "\n" s);

  mkGroup = idPrefix: name: ''
    - model: authentik_core.group
      state: present
      id: "${idPrefix}${name}"
      identifiers:
        name: "${name}"
      attrs:
        name: "${name}"
  '';

  # HAZARD: provider identity is the display name ("<displayName> Proxy") —
  # renaming a service's displayName creates a new provider and orphans the old
  # one; add a state: absent entry for the old "<oldName> Proxy" to
  # legacyAbsentEntries (see Torrents → qBittorrent).
  mkProxyProvider = key: svc: ''
    - model: authentik_providers_proxy.proxyprovider
      state: present
      id: "provider-${key}"
      identifiers:
        name: "${svc.displayName} Proxy"
      attrs:
        name: "${svc.displayName} Proxy"
        authorization_flow: !Find [authentik_flows.flow, [slug, default-provider-authorization-implicit-consent]]
        # Required by the provider serializer (required=True, allow_null=False in
        # authentik/core/api/providers.py) — omitting it fails the whole blueprint.
        invalidation_flow: !Find [authentik_flows.flow, [slug, default-provider-invalidation-flow]]
        mode: forward_domain
        external_host: "${url svc}"
        cookie_domain: "${domain}"
        access_token_validity: "hours=24"
        refresh_token_validity: "days=30"
  '';

  mkApp = key: svc: ''
    - model: authentik_core.application
      state: present
      id: "app-${key}"
      identifiers:
        slug: "${key}"
      attrs:
        name: "${svc.displayName}"
        slug: "${key}"
        meta_launch_url: "${url svc}"
        icon: ${builtins.toJSON (iconUrl svc.icon)}
        open_in_new_tab: true
        provider: !KeyOf "provider-${key}"
  '';

  # One binding per group; list order in the registry entry = binding order.
  mkBindings =
    {
      targetId,
      groupIdPrefix,
      groups,
    }:
    lib.imap0 (order: group: ''
      - model: authentik_policies.policybinding
        state: present
        identifiers:
          target: !KeyOf "${targetId}"
          group: !KeyOf "${groupIdPrefix}${group}"
        attrs:
          order: ${toString order}
          enabled: true
          negate: false
          timeout: 30
    '') groups;

  # Assign every forward-auth proxy provider to the embedded outpost
  # (replaces the old manual assignment step in the Authentik admin UI).
  # state: present overwrites the providers list with exactly this set.
  outpostEntry =
    ''
      # Embedded outpost: serves forward_auth for all proxy providers above.
      - model: authentik_outposts.outpost
        state: present
        identifiers:
          managed: goauthentik.io/outposts/embedded
        attrs:
          providers:
    ''
    + lib.concatMapStrings (key: "      - !KeyOf \"provider-${key}\"\n") forwardKeys;

  # Proxy-era objects superseded by the OIDC split or by disabled modules.
  # state: absent deletes the object if it exists and is a no-op otherwise.
  # Apps are removed before their providers, and this block sits at the end of
  # the document so the torrents app is re-pointed to the new qBittorrent
  # provider before the old Torrents Proxy is deleted (provider deletion may
  # cascade via Django .delete()).
  legacyAbsentEntries = [
    ''
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: jellyseerr
    ''
    ''
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Jellyseerr Proxy
    ''
    ''
      # ── Legacy cleanup (proxy-era objects) ──────────────────────────────────
      # Grimmory now uses native OIDC (app slug grimmory-oidc); slug grimmory was the proxy-era app.
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: grimmory
    ''
    ''
      # Grimmory proxy provider superseded by native OIDC (public client, PKCE).
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Grimmory Proxy
    ''
    ''
      # Jellyfin now uses native OIDC (app slug jellyfin-oidc); slug jellyfin was the proxy-era app.
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: jellyfin
    ''
    ''
      # Immich now uses native OIDC (app slug immich-oidc); slug immich was the proxy-era app.
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: immich
    ''
    ''
      # Nextcloud now uses native OIDC (app slug nextcloud-oidc); slug nextcloud was the proxy-era app.
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: nextcloud
    ''
    ''
      # Firefly module is disabled; app no longer registered in homelab.services.
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: firefly
    ''
    ''
      # Monitoring (Grafana) now uses native OIDC (app slug grafana-oidc); slug monitoring was the proxy-era app.
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: monitoring
    ''
    ''
      # Jellyfin proxy provider superseded by native OIDC (Jellyfin OAuth2).
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Jellyfin Proxy
    ''
    ''
      # Immich proxy provider superseded by native OIDC (Immich OAuth2).
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Immich Proxy
    ''
    ''
      # Nextcloud proxy provider superseded by native OIDC (user_oidc).
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Nextcloud Proxy
    ''
    ''
      # Firefly proxy provider: module disabled.
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Firefly Proxy
    ''
    ''
      # Monitoring proxy provider superseded by native OIDC (Grafana OAuth2).
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Monitoring Proxy
    ''
    ''
      # Old Transmission-era provider; the torrents app now uses "qBittorrent Proxy".
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Torrents Proxy
    ''
    ''
      # The finance trial (finance-trial.nix, ended 2026-12-19; Sure stayed at
      # finance.<domain>): its four forward-auth apps and proxy providers.
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: finance-firefly
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: finance-firefly-import
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: finance-actual
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: finance-sure
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Firefly III (trial) Proxy
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Firefly importer (trial) Proxy
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Actual Budget (trial) Proxy
      - model: authentik_providers_proxy.proxyprovider
        state: absent
        identifiers:
          name: Sure (trial) Proxy
    ''
    ''
      # vault-mcp / vault-mcp-work became sba / sba-work (2026-12-16 rename).
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: vault-mcp-oidc
      - model: authentik_core.application
        state: absent
        identifiers:
          slug: vault-mcp-work-oidc
      - model: authentik_providers_oauth2.oauth2provider
        state: absent
        identifiers:
          name: Vault-mcp OAuth2
      - model: authentik_providers_oauth2.oauth2provider
        state: absent
        identifiers:
          name: Vault-mcp-work OAuth2
    ''
  ];

  groupsAppsEntries =
    map (mkGroup "group-") allGroups
    ++ lib.concatMap (
      key:
      let
        svc = forwardServices.${key};
      in
      [
        (mkProxyProvider key svc)
        (mkApp key svc)
      ]
      ++ mkBindings {
        targetId = "app-${key}";
        groupIdPrefix = "group-";
        groups = svc.groups;
      }
    ) forwardKeys
    ++ [ outpostEntry ]
    ++ legacyAbsentEntries;

  # ── OIDC document ──────────────────────────────────────────────────────────
  # Scope mapping + OAuth2 providers are hand-maintained (see oidcProviders:
  # client credentials are never declared, so partial updates leave the
  # Grafana/Immich/Jellyfin client secrets untouched). Groups are
  # re-declared here under different blueprint ids (oidc-group-*) but the same
  # identifiers, since !KeyOf cannot reference entries in another file; both
  # files reconcile to the same group objects.
  scopeMappingEntry = ''
    # Adds group membership to OAuth2 tokens — required for Grafana role mapping
    - model: authentik_providers_oauth2.scopemapping
      state: present
      id: scope-groups
      identifiers:
        name: Groups
      attrs:
        name: Groups
        scope_name: groups
        description: "OAuth2 Groups Scope - includes group membership in token"
        expression: |
          return {"groups": [g.name for g in request.user.ak_groups.all()]}
    # authentik's default email mapping says email_verified: False; apps that
    # only accept verified emails (Sure) get this one instead. Every account
    # here is made by the admin, so the address is known good.
    - model: authentik_providers_oauth2.scopemapping
      state: present
      id: scope-email-verified
      identifiers:
        name: Email (verified)
      attrs:
        name: Email (verified)
        scope_name: email
        description: "Email address, marked verified"
        expression: |
          return {"email": request.user.email, "email_verified": True}
  '';

  mkOauth2Provider =
    name: p:
    ''
      - model: authentik_providers_oauth2.oauth2provider
        # state: present, not created: the importer applies partial updates to
        # existing objects (importer.py sets partial=True), so fields we omit —
        # crucially client_id/client_secret — are left untouched, while fields
        # we do declare are enforced. state: created would skip these entirely
        # and the signing_key below would never reach existing providers.
        state: present
        id: provider-${name}-oidc
        identifiers:
          name: "${lib.toSentenceCase name} OAuth2"
        attrs:
          name: "${lib.toSentenceCase name} OAuth2"
          authorization_flow: !Find [authentik_flows.flow, [slug, ${p.authorizationFlow or "default-provider-authorization-implicit-consent"}]]
          invalidation_flow: !Find [authentik_flows.flow, [slug, default-provider-invalidation-flow]]
          # Without a signing key authentik signs id_tokens with HS256 and serves
          # an empty JWKS; Immich (oauth4webapi) rejects that with "unexpected JWT
          # alg header parameter". A signing key switches id_tokens to RS256.
          # Watch the certificate's expiry: authentik never renews it, and once
          # lapsed Jellyfin rejects every id_token with IDX10249.
          signing_key: !Find [authentik_crypto.certificatekeypair, [name, "${config.modules.authentik.signingCertificate}"]]
          sub_mode: hashed_user_id
          include_claims_in_id_token: true
          # Most integrations keep whatever credentials authentik generated, so
          # the blueprint stays silent about them and partial updates leave them
          # alone. headscale needs both ends to agree up front, so it pins them.
          # Kept to one line each: a multi-line interpolation loses its column.
          ${lib.optionalString (p ? clientId) "client_id: \"${p.clientId}\""}
          ${lib.optionalString (p ? clientSecretEnv) "client_secret: !Env ${p.clientSecretEnv}"}
          # authentik 2026.8 refuses flows not in grant_types, and a provider
          # created today gets an empty list (only pre-existing ones were
          # backfilled by migration 0032). Set per provider, so providers that
          # already work are not touched.
          ${lib.optionalString (p ? grantTypes) "grant_types: [${lib.concatStringsSep ", " p.grantTypes}]"}
          # Public clients (PKCE, no secret), e.g. Grimmory; default confidential.
          ${lib.optionalString (p ? clientType) "client_type: ${p.clientType}"}
          property_mappings:
            ${if p.emailVerified or false then "- !KeyOf scope-email-verified" else "- !Find [authentik_providers_oauth2.scopemapping, [managed, \"goauthentik.io/providers/oauth2/scope-email\"]]"}
            - !Find [authentik_providers_oauth2.scopemapping, [managed, "goauthentik.io/providers/oauth2/scope-openid"]]
            - !Find [authentik_providers_oauth2.scopemapping, [managed, "goauthentik.io/providers/oauth2/scope-profile"]]
            - !KeyOf scope-groups
            ${lib.concatMapStringsSep "\n        " (s: "- !Find [authentik_providers_oauth2.scopemapping, [managed, \"goauthentik.io/providers/oauth2/scope-${s}\"]]") (p.extraScopes or [ ])}
          # redirect_uris is deliberately the last attr: its list items are
          # appended below this template, so nothing may follow the splice.
          redirect_uris:
    ''
    + lib.concatMapStrings (
      # A string is matched exactly; { mode = "regex"; url; } is a regex,
      # single-quoted so YAML keeps its backslashes.
      u:
      if builtins.isAttrs u then
        "      - matching_mode: ${u.mode}\n        url: '${u.url}'\n"
      else
        "      - matching_mode: strict\n        url: \"${u}\"\n"
    ) p.redirectUris;

  # `key` matches the homelab.services registry key, except for providers in
  # tableOnlyOidc: those are served somewhere the registry cannot describe, so
  # they carry their own launch URL and icon.
  mkOidcApp = key: p: ''
    - model: authentik_core.application
      state: present
      id: "app-${key}-oidc"
      identifiers:
        slug: "${key}-oidc"
      attrs:
        name: "${p.appName}"
        slug: "${key}-oidc"
        meta_launch_url: "${p.launchUrl or (url services.${key})}"
        icon: ${builtins.toJSON (iconUrl (p.icon or services.${key}.icon))}
        open_in_new_tab: true
        provider: !KeyOf "provider-${key}-oidc"
  '';

  oidcEntries =
    [ scopeMappingEntry ]
    ++ lib.mapAttrsToList mkOauth2Provider oidcProviders
    ++ lib.mapAttrsToList mkOidcApp oidcProviders
    ++ map (mkGroup "oidc-group-") oidcGroups
    ++ lib.concatMap (
      key:
      mkBindings {
        targetId = "app-${key}-oidc";
        groupIdPrefix = "oidc-group-";
        groups = oidcGroupsFor key;
      }
      # checkedOidcKeys comes first so the registry/table consistency check is
      # still forced. Table-only providers need bindings too: without one,
      # every authentik user can reach the application.
    ) (checkedOidcKeys ++ lib.attrNames tableOnlyOidc);

  # ── Guest onboarding document ──────────────────────────────────────────────
  # Two supported ways in, because authentik cannot combine them into one:
  # an invitation carries flow context that a social-login redirect discards
  # (see goauthentik/authentik#17293), so invite-gated Google signup is not
  # currently expressible.
  #
  #   1. Invitation link  → local account (username + password), invite-gated.
  #      One flow per group, because group assignment must come from the
  #      UserWriteStage's create_users_group; invitations cannot carry groups
  #      in fixed_data (they need DB relations established post-creation).
  #   2. "Continue with Google" → only links to an account that already exists
  #      with that email (user_matching_mode: email_link). Unknown Google users
  #      hit the deny flow below, so this is not open self-signup.
  #
  # homelab-invite drives both: it either mints an invitation token for (1) or
  # pre-creates the user in the target group for (2).

  # Groups worth inviting into — everything except the admin group.
  invitableGroups = lib.filter (g: g != "homelab-admin") allGroups;

  # LDAP base DN, derived from the domain: gaspardetienne.com → dc=gaspardetienne,dc=com
  ldapBaseDn = lib.concatMapStringsSep "," (p: "dc=${p}") (
    lib.splitString "." config.homelab.domain
  );

  mkEnrollmentFlow = group: ''
    - model: authentik_flows.flow
      state: present
      id: "flow-enroll-${group}"
      identifiers:
        slug: "homelab-enroll-${group}"
      attrs:
        name: "Homelab Enrollment (${group})"
        title: "Welcome! Create your account"
        designation: enrollment
        authentication: require_unauthenticated

    # continue_flow_without_invitation: false is the gate — reaching the flow
    # without a valid ?itoken= dead-ends here instead of creating an account.
    - model: authentik_stages_invitation.invitationstage
      state: present
      id: "stage-invitation-${group}"
      identifiers:
        name: "homelab-invitation-${group}"
      attrs:
        continue_flow_without_invitation: false

    - model: authentik_stages_user_write.userwritestage
      state: present
      id: "stage-user-write-${group}"
      identifiers:
        name: "homelab-user-write-${group}"
      attrs:
        user_creation_mode: always_create
        user_type: internal
        user_path_template: "users/${group}"
        create_users_group: !KeyOf "guest-group-${group}"

    - model: authentik_flows.flowstagebinding
      state: present
      identifiers:
        target: !KeyOf "flow-enroll-${group}"
        stage: !KeyOf "stage-invitation-${group}"
        order: 5
      attrs:
        evaluate_on_plan: true
        re_evaluate_policies: true

    - model: authentik_flows.flowstagebinding
      state: present
      identifiers:
        target: !KeyOf "flow-enroll-${group}"
        stage: !KeyOf "stage-prompt-credentials"
        order: 10

    - model: authentik_flows.flowstagebinding
      state: present
      identifiers:
        target: !KeyOf "flow-enroll-${group}"
        stage: !KeyOf "stage-prompt-details"
        order: 15

    - model: authentik_flows.flowstagebinding
      state: present
      identifiers:
        target: !KeyOf "flow-enroll-${group}"
        stage: !KeyOf "stage-user-write-${group}"
        order: 20

    - model: authentik_flows.flowstagebinding
      state: present
      identifiers:
        target: !KeyOf "flow-enroll-${group}"
        stage: !KeyOf "stage-user-login"
        order: 100
  '';

  mkPromptField = id: fieldKey: label: type: order: ''
    - model: authentik_stages_prompt.prompt
      state: present
      id: "${id}"
      identifiers:
        name: "homelab-field-${fieldKey}"
      attrs:
        field_key: "${fieldKey}"
        label: "${label}"
        type: ${type}
        required: true
        placeholder: "${label}"
        placeholder_expression: false
        order: ${toString order}
  '';

  guestSharedEntries = [
    (mkPromptField "prompt-username" "username" "Username" "username" 0)
    (mkPromptField "prompt-password" "password" "Password" "password" 1)
    (mkPromptField "prompt-password-repeat" "password_repeat" "Password (repeat)" "password" 2)
    (mkPromptField "prompt-name" "name" "Name" "text" 0)
    (mkPromptField "prompt-email" "email" "Email" "email" 1)
    ''
      - model: authentik_stages_prompt.promptstage
        state: present
        id: "stage-prompt-credentials"
        identifiers:
          name: "homelab-prompt-credentials"
        attrs:
          fields:
            - !KeyOf "prompt-username"
            - !KeyOf "prompt-password"
            - !KeyOf "prompt-password-repeat"
    ''
    ''
      - model: authentik_stages_prompt.promptstage
        state: present
        id: "stage-prompt-details"
        identifiers:
          name: "homelab-prompt-details"
        attrs:
          fields:
            - !KeyOf "prompt-name"
            - !KeyOf "prompt-email"
    ''
    ''
      - model: authentik_stages_user_login.userloginstage
        state: present
        id: "stage-user-login"
        identifiers:
          name: "homelab-user-login"
    ''
  ];

  # Google source: links to pre-created accounts by email, never self-enrolls.
  googleEntries = lib.optionals (config.modules.authentik.googleClientId != null) [
    ''
      # Unknown Google users land here instead of creating an account.
      - model: authentik_flows.flow
        state: present
        id: "flow-source-deny"
        identifiers:
          slug: "homelab-source-deny"
        attrs:
          name: "Homelab Source Enrollment Denied"
          title: "No access yet"
          designation: enrollment
          authentication: require_unauthenticated

      - model: authentik_stages_deny.denystage
        state: present
        id: "stage-source-deny"
        identifiers:
          name: "homelab-source-deny"
        attrs:
          deny_message: "This Google account isn't set up for access yet. Ask Gaspard for an invite."

      - model: authentik_flows.flowstagebinding
        state: present
        identifiers:
          target: !KeyOf "flow-source-deny"
          stage: !KeyOf "stage-source-deny"
          order: 0
    ''
    ''
      # consumer_secret comes from GOOGLE_OAUTH_CLIENT_SECRET in the sops-managed
      # authentik_env file. Redirect URI to register with Google:
      #   https://${config.modules.authentik.domain}/source/oauth/callback/google/
      - model: authentik_sources_oauth.oauthsource
        state: present
        id: "source-google"
        identifiers:
          slug: google
        attrs:
          name: Google
          enabled: true
          provider_type: google
          consumer_key: "${config.modules.authentik.googleClientId}"
          consumer_secret: !Env GOOGLE_OAUTH_CLIENT_SECRET
          authentication_flow: !Find [authentik_flows.flow, [slug, default-source-authentication]]
          enrollment_flow: !KeyOf "flow-source-deny"
          user_matching_mode: email_link
    ''
    ''
      # Put the "Continue with Google" button on the normal login page.
      - model: authentik_stages_identification.identificationstage
        state: present
        identifiers:
          name: default-authentication-identification
        attrs:
          sources:
            - !KeyOf "source-google"
    ''
  ];

  # Groups are re-declared here (guest-group-* ids, same name identifiers) because
  # !KeyOf cannot reference entries in another document; all three files
  # reconcile to the same group objects.
  # API token for homelab-invite. The key is supplied out of band so both ends
  # read the same value from sops: AUTHENTIK_API_TOKEN in authentik_env (which
  # the worker has in its environment, hence !Env) and the authentik/api_token
  # secret that the CLI reads. Emitted only when the CLI is enabled.
  inviteTokenEntries = lib.optionals config.modules.authentik.inviteCli [
    ''
      # The token belongs to a service account of its own rather than to a human
      # login: an earlier version pointed at akadmin, and deleting that account
      # broke every subsequent apply of this blueprint.
      - model: authentik_core.user
        state: present
        id: "user-invite"
        identifiers:
          username: homelab-invite
        attrs:
          name: "homelab-invite service account"
          # service_account, not internal_service_account: the latter is
          # reserved for accounts authentik creates itself, such as outposts,
          # and the API rejects it.
          type: service_account
          path: users/service-accounts
          groups:
            - !Find [authentik_core.group, [name, "authentik Admins"]]

      - model: authentik_core.token
        state: present
        identifiers:
          identifier: homelab-invite
        attrs:
          intent: api
          user: !KeyOf "user-invite"
          description: "Used by the homelab-invite CLI"
          expiring: false
          key: !Env AUTHENTIK_API_TOKEN
    ''
  ];

  # LDAP outpost, for clients that cannot do OIDC. Jellyfin is the reason it
  # exists: its SSO plugin was archived in 2026 and never worked on native
  # clients (TV/phone apps) anyway, whereas LDAP does. Note that an LDAP bind
  # needs a password, so accounts onboarded through Google alone cannot use it
  # until they set one — see docs/plans/2026-07-28-service-auth-integration.md.
  ldapEntries = lib.optionals config.modules.authentik.ldapOutpost (
    [
      ''
        - model: authentik_providers_ldap.ldapprovider
          state: present
          id: "provider-ldap"
          identifiers:
            name: "LDAP"
          attrs:
            name: "LDAP"
            base_dn: "${ldapBaseDn}"
            # LDAP reuses the generic provider flow fields as its bind/unbind flows.
            authorization_flow: !Find [authentik_flows.flow, [slug, default-authentication-flow]]
            invalidation_flow: !Find [authentik_flows.flow, [slug, default-invalidation-flow]]
            search_mode: direct
            bind_mode: direct
            mfa_support: false
      ''
      ''
        - model: authentik_core.application
          state: present
          id: "app-ldap"
          identifiers:
            slug: ldap
          attrs:
            name: "LDAP"
            slug: ldap
            provider: !KeyOf "provider-ldap"
      ''
    ]
    # Anyone who may reach an LDAP-backed service has to be able to bind, so
    # this is bound to every group rather than just the invitable ones.
    ++ mkBindings {
      targetId = "app-ldap";
      groupIdPrefix = "guest-group-";
      groups = allGroups;
    }
    ++ [
      ''
        - model: authentik_outposts.outpost
          state: present
          id: "outpost-ldap"
          identifiers:
            name: "LDAP outpost"
          attrs:
            type: ldap
            providers:
              - !KeyOf "provider-ldap"
      ''
    ]
  );

  guestEntries =
    map (mkGroup "guest-group-") allGroups
    ++ guestSharedEntries
    ++ map mkEnrollmentFlow invitableGroups
    ++ googleEntries
    ++ inviteTokenEntries
    ++ ldapEntries;

  mkDocument = name: entries: ''
    ${header}version: 1
    metadata:
      name: ${name}
      labels:
        blueprints.goauthentik.io/instantiate: "true"
    entries:

  ''
  + indent (lib.concatStringsSep "\n" entries);
in
{
  groupsApps = mkDocument "Homelab Groups and Applications" groupsAppsEntries;
  oidc = mkDocument "Homelab OIDC Providers" oidcEntries;
  guestOnboarding = mkDocument "Homelab Guest Onboarding" guestEntries;
}
