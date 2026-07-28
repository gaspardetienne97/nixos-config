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
  domain = config.homelab.domain;
  services = config.homelab.services;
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
    jellyfin = {
      appName = "Jellyfin";
      redirectUris = [ "${url services.jellyfin}/sso/OID/redirect/Authentik" ];
    };
  };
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
  oidcGroups = groupUnion oidcServices;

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
      # ── Legacy cleanup (proxy-era objects) ──────────────────────────────────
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
      # Nextcloud module is disabled; app no longer registered in homelab.services.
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
      # Nextcloud proxy provider: module disabled.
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
  '';

  mkOauth2Provider =
    name: redirectUris:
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
          authorization_flow: !Find [authentik_flows.flow, [slug, default-provider-authorization-implicit-consent]]
          invalidation_flow: !Find [authentik_flows.flow, [slug, default-provider-invalidation-flow]]
          # Without a signing key authentik signs id_tokens with HS256 and serves
          # an empty JWKS; Immich (oauth4webapi) rejects that with "unexpected JWT
          # alg header parameter". A signing key switches id_tokens to RS256.
          signing_key: !Find [authentik_crypto.certificatekeypair, [name, "authentik Self-signed Certificate"]]
          sub_mode: hashed_user_id
          include_claims_in_id_token: true
          property_mappings:
            - !Find [authentik_providers_oauth2.scopemapping, [managed, "goauthentik.io/providers/oauth2/scope-email"]]
            - !Find [authentik_providers_oauth2.scopemapping, [managed, "goauthentik.io/providers/oauth2/scope-openid"]]
            - !Find [authentik_providers_oauth2.scopemapping, [managed, "goauthentik.io/providers/oauth2/scope-profile"]]
            - !KeyOf scope-groups
          # redirect_uris is deliberately the last attr: its list items are
          # appended below this template, so nothing may follow the splice.
          redirect_uris:
    ''
    + lib.concatMapStrings (u: "      - matching_mode: strict\n        url: \"${u}\"\n") redirectUris;

  mkOidcApp = key: appName: ''
    - model: authentik_core.application
      state: present
      id: "app-${key}-oidc"
      identifiers:
        slug: "${key}-oidc"
      attrs:
        name: "${appName}"
        slug: "${key}-oidc"
        meta_launch_url: "${url services.${key}}"
        open_in_new_tab: true
        provider: !KeyOf "provider-${key}-oidc"
  '';

  oidcEntries =
    [ scopeMappingEntry ]
    ++ lib.mapAttrsToList (key: p: mkOauth2Provider key p.redirectUris) oidcProviders
    ++ lib.mapAttrsToList (key: p: mkOidcApp key p.appName) oidcProviders
    ++ map (mkGroup "oidc-group-") oidcGroups
    ++ lib.concatMap (
      key:
      mkBindings {
        targetId = "app-${key}-oidc";
        groupIdPrefix = "oidc-group-";
        groups = oidcServices.${key}.groups;
      }
    ) checkedOidcKeys;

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
}
