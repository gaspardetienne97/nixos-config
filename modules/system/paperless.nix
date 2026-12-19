# Paperless-ngx: the owner's documents, OCR'd (English, French, Spanish) and
# tagged by Paperless's built-in AI on the local Ollama. Design and plan:
# docs/plans/2026-12-18-documents-design.md, docs/plans/2026-12-18-documents.md
#
# Ways in: the consumption directory is mounted into the owner's Nextcloud at
# /Paperless (phone scans, the one-off import of old PDFs); the mail accounts
# set up in Paperless's UI (folder `Documents`); Astrid on Telegram through
# sba-mcp's docs_file. Sign-in through Authentik (django-allauth OIDC).
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.paperless;
  pcfg = config.services.paperless;
  domain = config.homelab.domain;
  host = "docs.${domain}";
  port = 28981;
  consumeDir = "/var/lib/paperless-consume";
  inboxGroup = "paperless-inbox";
  issuer = "https://auth.${domain}/application/o/paperless-oidc/";
  occ = lib.getExe config.services.nextcloud.occ;
  ncUser = lib.escapeShellArg cfg.ownerUsername;
  mountPoint = "/Paperless";
  findMount = ''${occ} files_external:list --output=json | jq -r '.[] | select(.mount_point == "${mountPoint}") | .mount_id' | head -n1'';
  languages = [ "eng" "fra" "spa" ];
  gatewayKey = lib.mkIf (cfg.ai == "chatgpt") {
    requires = [ "llm-gateway-key.service" ];
    after = [ "llm-gateway-key.service" ];
    serviceConfig.EnvironmentFile = [ "/run/llm-gateway/paperless.env" ];
  };
in
{
  options.modules.paperless = {
    enable = lib.mkEnableOption "Paperless-ngx (documents, OCR, local AI tagging)";
    ownerUsername = lib.mkOption {
      type = lib.types.str;
      description = ''
        The owner's Authentik username (preferred_username): made superuser in
        Paperless after their first sign-in, and the Nextcloud user the
        /Paperless folder is mounted for.
      '';
    };
    # Which model tags documents: the local Ollama, or the owner's ChatGPT
    # plan through the LLM gateway (llm-gateway.nix; falls back to Ollama).
    # With "chatgpt" each document's text goes to OpenAI; the search index
    # (embeddings) stays local either way.
    ai = lib.mkOption {
      type = lib.types.enum [ "ollama" "chatgpt" ];
      default = "ollama";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.modules.ollama.enable or false;
        message = "modules.paperless tags documents with the local Ollama (modules.ollama).";
      }
      {
        assertion = config.modules.nextcloud.enable or false;
        message = "modules.paperless takes phone scans through Nextcloud (modules.nextcloud).";
      }
      {
        assertion = cfg.ai != "chatgpt" || (config.modules.llmGateway.enable or false);
        message = "modules.paperless.ai = \"chatgpt\" needs modules.llmGateway.";
      }
    ];

    sops.secrets = {
      # Break-glass admin (`admin`); the owner normally signs in through Authentik.
      "paperless/admin_password".owner = pcfg.user;
      # The OIDC client secret, for both ends: Paperless (paperless.env) and
      # Authentik (authentik-paperless.env; the blueprint pins !Env).
      "paperless/oidc_secret" = { };
      # The Second Brain Assistant's API token (the `sba` user); also read by sba-mcp.
      "sba/paperless_token" = { };
    };

    # allauth's provider list carries the client secret, so it goes in the
    # environment file, not the (world-readable) store. Confidential client
    # with PKCE as well.
    sops.templates."paperless.env" = {
      owner = pcfg.user;
      # Single quotes: paperless-manage *sources* this file in bash, which
      # would strip the JSON's double quotes (and the error then printed the
      # whole value, secret included). systemd keeps the inner quotes too.
      content = ''
        PAPERLESS_SOCIALACCOUNT_PROVIDERS='${
          builtins.toJSON {
            openid_connect = {
              OAUTH_PKCE_ENABLED = true;
              APPS = [
                {
                  provider_id = "authentik";
                  name = "Authentik";
                  client_id = "paperless";
                  secret = config.sops.placeholder."paperless/oidc_secret";
                  settings.server_url = "${issuer}.well-known/openid-configuration";
                }
              ];
            };
          }
        }'
      '';
    };

    # Authentik's half, as a second EnvironmentFile on its units (like the
    # personal website's): authentik_env is never decrypted and rewritten.
    sops.templates."authentik-paperless.env" = {
      content = ''
        PAPERLESS_OIDC_SECRET=${config.sops.placeholder."paperless/oidc_secret"}
      '';
      mode = "0400";
      restartUnits = [
        "authentik.service"
        "authentik-worker.service"
      ];
    };
    # All three, as for authentik_env: the worker and migrate apply blueprints,
    # the server reads provider config.
    systemd.services.authentik.serviceConfig.EnvironmentFile = [ config.sops.templates."authentik-paperless.env".path ];
    systemd.services.authentik-worker.serviceConfig.EnvironmentFile = [ config.sops.templates."authentik-paperless.env".path ];
    systemd.services.authentik-migrate.serviceConfig.EnvironmentFile = [ config.sops.templates."authentik-paperless.env".path ];

    services.paperless = {
      enable = true;
      inherit port;
      address = "127.0.0.1";
      domain = host;
      consumptionDir = consumeDir;
      passwordFile = config.sops.secrets."paperless/admin_password".path;
      environmentFile = config.sops.templates."paperless.env".path;
      database.createLocally = true;
      configureTika = true;
      # null = nixpkgs' all-languages Tesseract (in the binary cache); a
      # custom list rebuilds it and fetches traineddata from GitHub.
      tesseractLanguages = null;
      settings = {
        PAPERLESS_OCR_LANGUAGE = lib.concatStringsSep "+" languages;
        PAPERLESS_CONSUMER_RECURSIVE = true;
        PAPERLESS_TRUSTED_PROXIES = "127.0.0.1";
        # sba-mcp calls the API on loopback, Host 127.0.0.1:28981.
        PAPERLESS_ALLOWED_HOSTS = "${host},127.0.0.1,localhost";
        PAPERLESS_USE_X_FORWARD_HOST = true;
        PAPERLESS_USE_X_FORWARD_PORT = true;

        # Authentik. Regular login stays possible for the break-glass admin.
        PAPERLESS_APPS = "allauth.socialaccount.providers.openid_connect";
        PAPERLESS_SOCIAL_AUTO_SIGNUP = true;
        PAPERLESS_ACCOUNT_ALLOW_SIGNUPS = false;
        PAPERLESS_REDIRECT_LOGIN_TO_SSO = true;

        # Built-in AI on the local Ollama: qwen3.5:4b (also Hermes's fallback;
        # Ollama serves one request at a time) and the vault's embedder.
        PAPERLESS_AI_ENABLED = true;
        PAPERLESS_AI_LLM_ALLOW_INTERNAL_ENDPOINTS = true;
        PAPERLESS_AI_LLM_EMBEDDING_BACKEND = "ollama";
        PAPERLESS_AI_LLM_EMBEDDING_ENDPOINT = "http://127.0.0.1:${toString config.services.ollama.port}";
        PAPERLESS_AI_LLM_EMBEDDING_MODEL = "nomic-embed-text";
        # The P2000 reads a 16K prompt in well over the default 120 s (and
        # the gateway may fall back to it).
        PAPERLESS_AI_LLM_REQUEST_TIMEOUT = 600;
      }
      // (
        if cfg.ai == "chatgpt" then
          {
            # The gateway's key comes from /run/llm-gateway/paperless.env.
            # Context stays within hermes-local's 64K for the fallback.
            PAPERLESS_AI_LLM_BACKEND = "openai-like";
            PAPERLESS_AI_LLM_ENDPOINT = "http://127.0.0.1:${toString config.modules.llmGateway.port}/v1";
            PAPERLESS_AI_LLM_MODEL = "chatgpt";
            PAPERLESS_AI_LLM_CONTEXT_SIZE = 32768;
          }
        else
          {
            PAPERLESS_AI_LLM_BACKEND = "ollama";
            PAPERLESS_AI_LLM_ENDPOINT = "http://127.0.0.1:${toString config.services.ollama.port}";
            PAPERLESS_AI_LLM_MODEL = "qwen3.5:4b";
            PAPERLESS_AI_LLM_CONTEXT_SIZE = 16384;
          }
      );
    };
    # The gateway's key for the ChatGPT tagger (PAPERLESS_AI_LLM_API_KEY).
    modules.llmGateway.envFiles = lib.mkIf (cfg.ai == "chatgpt") { paperless = "PAPERLESS_AI_LLM_API_KEY"; };
    systemd.services.paperless-consumer = gatewayKey;
    systemd.services.paperless-scheduler = gatewayKey;
    systemd.services.paperless-task-queue = gatewayKey;
    systemd.services.paperless-web = gatewayKey;

    # Gotenberg's default 3000 is the personal website's.
    services.gotenberg.port = 3091;
    # Paperless's converters (internal): monitored, not routed.
    homelab.services.gotenberg = {
      expose = false;
      port = config.services.gotenberg.port;
      monitoring = {
        units = [ "gotenberg" ];
        probe.path = "/health";
      };
    };
    homelab.services.tika = {
      expose = false;
      port = config.services.tika.port;
      monitoring.units = [ "tika" ];
    };

    services.ollama.loadModels = [
      "qwen3.5:4b"
      "nomic-embed-text"
    ];

    # The consumption directory doubles as the owner's Nextcloud /Paperless
    # folder: Nextcloud (group paperless-inbox) writes, Paperless (owner)
    # consumes and deletes. Files Nextcloud writes are 0644, which Paperless's
    # PrivateUsers sandbox reads as "other".
    users.groups.${inboxGroup}.members = [ "nextcloud" ];
    systemd.tmpfiles.settings."10-paperless".${consumeDir}.d = lib.mkForce {
      user = pcfg.user;
      group = inboxGroup;
      mode = "2770";
    };
    # php-fpm keeps the groups it started with.
    systemd.services.phpfpm-nextcloud.restartTriggers = [ inboxGroup ];

    systemd.services.paperless-nextcloud-mount = {
      description = "Mount Paperless's intake folder into Nextcloud at ${mountPoint}";
      wantedBy = [ "multi-user.target" ];
      after = [ "nextcloud-setup.service" "systemd-tmpfiles-setup.service" ];
      requires = [ "nextcloud-setup.service" ];
      path = [ pkgs.jq ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = "nextcloud";
      };
      script = ''
        set -o pipefail
        ${occ} app:enable files_external
        id=$(${findMount})
        if [ -z "$id" ]; then
          # Restricted from the start: a mount without applicable users is
          # visible to every Nextcloud user.
          id=$(${occ} files_external:create --output=json \
            --applicable-user=${ncUser} \
            ${mountPoint} local null::null -c datadir=${consumeDir})
        fi
        case "$id" in
          "" | *[!0-9]*) echo "unexpected files_external mount id: $id" >&2; exit 1 ;;
        esac
        ${occ} files_external:applicable --add-user=${ncUser} "$id"
        # Paperless removes what it consumed; Nextcloud must look, not trust its cache.
        ${occ} files_external:option "$id" filesystem_check_changes 1
        ${occ} files_external:option "$id" enable_sharing false
      '';
    };

    # The sba user, its token, the shared tag, the workflows and the owner's
    # superuser flag (see paperless-setup.py). Every deploy, after the web app
    # has migrated the database; rerun by hand after the owner's first sign-in.
    systemd.services.paperless-setup = {
      description = "Paperless: the assistant's user and token, tags and workflows";
      wantedBy = [ "multi-user.target" ];
      after = [ "paperless-web.service" ];
      requires = [ "paperless-web.service" ];
      restartTriggers = [ ./paperless-setup.py ];
      environment.PAPERLESS_OWNER = cfg.ownerUsername;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        LoadCredential = [ "token:${config.sops.secrets."sba/paperless_token".path}" ];
      };
      script = ''
        SBA_PAPERLESS_TOKEN=$(cat "$CREDENTIALS_DIRECTORY/token")
        export SBA_PAPERLESS_TOKEN
        ${lib.getExe pcfg.manage} shell -c "$(cat ${./paperless-setup.py})"
      '';
    };

    homelab.services.paperless = {
      monitoring = {
        units = [ "paperless-web" "paperless-consumer" "paperless-scheduler" "paperless-task-queue" "redis-paperless" ];
        probe.path = "/api/";
      };
      displayName = "Paperless";
      subdomain = "docs";
      inherit port;
      auth = "oidc";
      groups = [ "homelab-admin" ];
      websockets = true; # /ws/status: live consumption progress
      icon = "paperless-ngx.png";
      homepage = {
        category = "Cloud & Productivity";
        description = "Documents: scans, mail, OCR and search";
      };
    };

    services.restic.backups =
      let
        media = {
          # The database is in the PostgreSQL dumps; this is the originals,
          # archived PDFs, thumbnails and the search index.
          paths = [ pcfg.dataDir ];
        };
      in
      lib.mkIf (config.modules.backup.enable or false) {
        homelab-local = lib.mkIf config.modules.backup.enableLocalBackup media;
        homelab-remote = lib.mkIf config.modules.backup.enableRemoteBackup media;
      };

    modules.telegramAlerts.watchUnits = [
      "paperless-web"
      "paperless-consumer"
      "paperless-task-queue"
      "paperless-scheduler"
      "paperless-setup"
    ];
  };
}
