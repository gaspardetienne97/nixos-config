# Nextcloud: files, calendar, tasks, contacts, notes.
#
# Exposed through the homelab.services registry at cloud.<domain> with
# auth = "oidc": Nextcloud runs the login itself via the user_oidc app against
# Authentik (provider generated in authentik-blueprints.nix, fixed client id,
# secret shared through sops like headscale). No forward auth, because
# CalDAV/CardDAV clients (DAVx5, Tasks.org) and the Nextcloud apps cannot follow
# an Authentik browser redirect; they use Login Flow v2 or app passwords.
#
# Nextcloud's own nginx listens on 127.0.0.1 only; Caddy fronts it (Caddy owns
# 80/443). Fresh install on 2026-09-27 (the unused 2024 attempt was deleted).
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.nextcloud;
  host = "${cfg.subdomain}.${config.homelab.domain}";
  authentikHost = "auth.${config.homelab.domain}";
  occ = lib.getExe config.services.nextcloud.occ;
in
{
  options.modules.nextcloud = {
    enable = lib.mkEnableOption "Nextcloud server";
    subdomain = lib.mkOption {
      type = lib.types.str;
      default = "cloud";
    };
    port = lib.mkOption {
      type = lib.types.port;
      default = 8095;
      description = "Loopback port of Nextcloud's nginx, proxied by Caddy.";
    };
    groups = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "homelab-admin" ];
      description = "Authentik groups allowed to sign in.";
    };
  };

  config = lib.mkIf cfg.enable {
    services.nextcloud = {
      enable = true;
      package = pkgs.nextcloud35;
      hostName = host;
      # TLS ends at Cloudflare; this makes Nextcloud generate https:// URLs.
      https = true;
      datadir = "/vault/datastorage/nextcloud-data";
      database.createLocally = true;
      configureRedis = true;
      maxUploadSize = "16G";

      # Apps come from nixpkgs, pinned with the system; no app store.
      appstoreEnable = false;
      extraAppsEnable = true;
      extraApps = {
        inherit (config.services.nextcloud.package.packages.apps)
          calendar
          contacts
          deck
          notes
          tasks
          user_oidc
          ;
      };

      config = {
        dbtype = "pgsql";
      };

      settings = {
        trusted_proxies = [
          "127.0.0.1"
          "::1"
        ];
        overwriteprotocol = "https";
        "overwrite.cli.url" = "https://${host}";
        default_phone_region = "US";
        # Heavy background jobs at 06:00-10:00 UTC (night in New York).
        maintenance_window_start = 6;
        log_type = "file";
      };

      phpOptions."opcache.interned_strings_buffer" = "16";
    };

    # Nextcloud's module creates this vhost; keep it off 80/443 (Caddy's).
    services.nginx.virtualHosts.${host}.listen = [
      {
        addr = "127.0.0.1";
        inherit (cfg) port;
      }
    ];

    # Declare the Authentik login provider (idempotent upsert on every start).
    systemd.services.nextcloud-oidc-provider = {
      description = "Configure Nextcloud's Authentik (user_oidc) provider";
      wantedBy = [ "multi-user.target" ];
      after = [ "nextcloud-setup.service" ];
      requires = [ "nextcloud-setup.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = "nextcloud";
        LoadCredential = [ "client-secret:${config.sops.secrets."nextcloud/oidc_client_secret".path}" ];
      };
      script = ''
        ${occ} user_oidc:provider Authentik \
          --clientid=nextcloud \
          --clientsecret-file="$CREDENTIALS_DIRECTORY/client-secret" \
          --discoveryuri=https://${authentikHost}/application/o/nextcloud-oidc/.well-known/openid-configuration \
          --scope="openid email profile" \
          --unique-uid=0 \
          --mapping-uid=preferred_username \
          --mapping-display-name=name \
          --mapping-email=email
      '';
    };

    sops.secrets = {
      # The break-glass admin ("root"); day-to-day login is via Authentik.
      # nixpkgs dropped services.nextcloud.config.adminuser/adminpassFile on
      # the 2026-11 bump, so this is no longer wired into the module -- the
      # account already exists in the database, and a new one would be made
      # with `nextcloud-occ user:add`. Kept so the password stays recoverable.
      "nextcloud/admin_pass" = {
        owner = "nextcloud";
        mode = "0400";
      };
      "nextcloud/oidc_client_secret" = {
        owner = "nextcloud";
        mode = "0400";
        restartUnits = [ "nextcloud-oidc-provider.service" ];
      };
    };

    homelab.services.nextcloud = {
      displayName = "Nextcloud";
      inherit (cfg) subdomain port groups;
      auth = "oidc";
      # Nextcloud builds its URLs and checks trusted_domains from Host.
      preserveHost = true;
      icon = "nextcloud.png";
      homepage = {
        category = "Cloud & Productivity";
        description = "Files, calendar and tasks";
      };
    };
  };
}
