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
  # Nextcloud Assistant on the owner's ChatGPT plan, through the LLM gateway
  # (llm-gateway.nix). Assistant is not in nixpkgs: the release tarball, pinned.
  assistantApp = pkgs.fetchNextcloudApp {
    appName = "assistant";
    appVersion = "4.3.0"; # Nextcloud 35-36
    url = "https://github.com/nextcloud-releases/assistant/releases/download/v4.3.0/assistant-v4.3.0.tar.gz";
    hash = "sha256-VDVdJSPnDooG9f0/FqEGgASF9BBhrRmQzFp5uiZrbcQ=";
    license = "agpl3Plus";
    unpack = true;
  };
  gateway = config.modules.llmGateway;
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
    # Nextcloud Assistant (summaries, writing help, chat) on the owner's
    # ChatGPT plan; whatever a user sends it goes to OpenAI.
    assistant.enable = lib.mkEnableOption "Nextcloud Assistant through the LLM gateway";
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
      }
      // lib.optionalAttrs cfg.assistant.enable {
        assistant = assistantApp;
        inherit (config.services.nextcloud.package.packages.apps) integration_openai;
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

    assertions = [
      {
        assertion = !cfg.assistant.enable || gateway.enable;
        message = "modules.nextcloud.assistant needs modules.llmGateway.";
      }
    ];

    # The OpenAI connector's admin settings, pointed at the gateway (rewritten
    # on every start). Only text: no images, speech or transcription, which
    # the gateway does not serve. Its HTTP client allows loopback for any
    # non-OpenAI URL, so allow_local_remote_servers stays off.
    systemd.services.nextcloud-assistant-config = lib.mkIf cfg.assistant.enable {
      description = "Point Nextcloud's OpenAI connector at the LLM gateway";
      wantedBy = [ "multi-user.target" ];
      after = [
        "nextcloud-setup.service"
        "llm-gateway-key.service"
      ];
      requires = [
        "nextcloud-setup.service"
        "llm-gateway-key.service"
      ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = "nextcloud";
        LoadCredential = [ "key:${gateway.keyFile}" ];
      };
      script = ''
        set_() { ${occ} config:app:set integration_openai "$@" >/dev/null; }
        set_ url --value='http://127.0.0.1:${toString gateway.port}/v1'
        set_ api_key --lazy --sensitive --value="$(cat "$CREDENTIALS_DIRECTORY/key")"
        set_ service_name --lazy --value='ChatGPT (homelab)'
        set_ default_completion_model_id --lazy --value=chatgpt
        set_ request_timeout --lazy --value=600
        for k in t2i_provider_enabled stt_provider_enabled tts_provider_enabled multimodal_image_enabled; do
          set_ "$k" --value=0
        done
        echo "integration_openai points at the LLM gateway"
      '';
    };

    # Runs Assistant tasks as they come instead of on the 5-minute cron.
    systemd.services.nextcloud-ai-worker = lib.mkIf cfg.assistant.enable {
      description = "Nextcloud AI task worker";
      wantedBy = [ "multi-user.target" ];
      after = [ "nextcloud-assistant-config.service" ];
      requires = [ "nextcloud-setup.service" ];
      serviceConfig = {
        User = "nextcloud";
        ExecStart = "${occ} background-job:worker -t 60 'OC\\\\TaskProcessing\\\\SynchronousBackgroundJob'";
        Restart = "always";
        RestartSec = 5;
      };
    };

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
      monitoring = {
        units = [ "phpfpm-nextcloud" "redis-nextcloud" ] ++ lib.optional cfg.assistant.enable "nextcloud-ai-worker";
        probe.path = "/status.php";
      };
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
