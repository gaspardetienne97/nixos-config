# Sure (community fork of Maybe Finance): budgets, transactions, net worth,
# bank sync through the owner's own Plaid keys. finance.<domain>.
#
# Containers (pinned): web, worker (Sidekiq), Postgres 18, Redis. Sign-in is
# Authentik through Sure's own OpenID Connect (no forward auth, so the mobile
# app and API keys work); local passwords only for a super-admin break-glass,
# and Caddy refuses the public sign-up page.
#
# Keys and the OIDC client secret are generated here once and kept in
# /var/lib/sure/secrets (backed up); Authentik reads the client secret from
# /run/sure/authentik.env, so nothing goes through sops.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.sure;
  domain = config.homelab.domain;
  host = "${cfg.subdomain}.${domain}";
  stateDir = "/var/lib/sure";
  # The trial's directory (finance-trial.nix, 2026-12-18); moved here once.
  trialDir = "/var/lib/finance-trial";
  port = 3010;
  # Fixed so sba-mcp, whose sandbox denies 10.0.0.0/8, can be allowed this one
  # address (a podman port on 127.0.0.1 is DNATed here, so the sandbox would
  # see this address anyway).
  subnet = "10.89.1.0/24";
  webAddress = "10.89.1.10";
  gateway = "10.89.1.1"; # the host, on the sure0 bridge
  ollamaProxyPort = 11436;
  # hermes-local is made by the Second Brain's fallback (fallback.nix).
  ai = (config.modules.ollama.enable or false) && (config.modules.secondBrain.enable or false);
  # Sure's chat on the owner's ChatGPT plan through LiteLLM (its chatgpt/
  # provider, signed in once with sure-chatgpt-login), hermes-local as fallback.
  chatgpt = ai && cfg.chat == "chatgpt";
  litellmPort = 4010;
  chatgptModel = "gpt-6-luna"; # same as Hermes (hermes.nix)
  chatgptTokenDir = "/var/lib/litellm/chatgpt";
  aiUpstream = if chatgpt then litellmPort else config.services.ollama.port;
  tag = "2026.12.9";

  sureImage = pkgs.dockerTools.pullImage {
    imageName = "ghcr.io/we-promise/sure";
    imageDigest = "sha256:e0b7770bfcbeb6ea02a9508bd53b12ee20822c1c43111c7e73a204210ab99d67";
    hash = "sha256-WPKMVq/BAxZyz7tLD5dPTzP6mAcwcxe8tLiwe8Irwyo=";
    finalImageTag = tag;
    arch = "amd64";
  };
  postgresImage = pkgs.dockerTools.pullImage {
    imageName = "docker.io/library/postgres";
    imageDigest = "sha256:ee424c089b6914364967a22e5a14775073126c4ac9e6b4b2e377d48dfea46f4f";
    hash = "sha256-9LVYUUGPgVU0XCfo3nk9LhtLNDCCK/YXp4Ds47E5JxY=";
    finalImageTag = "18";
    arch = "amd64";
  };
  redisImage = pkgs.dockerTools.pullImage {
    imageName = "docker.io/library/redis";
    imageDigest = "sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe";
    hash = "sha256-ZDwb0Vk6c4oZvRY0lof+nRA+Jfk2LPH1SfPsK3UfjlA=";
    finalImageTag = "7-alpine";
    arch = "amd64";
  };

  env = {
    SELF_HOSTED = "true";
    APP_DOMAIN = host;
    # TLS ends at Cloudflare; without this Rails sees http and rejects the
    # login form's https Origin (CSRF).
    RAILS_ASSUME_SSL = "true";
    RAILS_FORCE_SSL = "false";
    DB_HOST = "sure-db";
    DB_PORT = "5432";
    POSTGRES_USER = "sure";
    POSTGRES_DB = "sure";
    REDIS_URL = "redis://sure-redis:6379/1";
    TZ = config.time.timeZone;
    # Authentik (docs/hosting/oidc.md in Sure's repo).
    OIDC_ISSUER = "https://auth.${domain}/application/o/sure-oidc/";
    OIDC_CLIENT_ID = "sure";
    OIDC_REDIRECT_URI = "https://${host}/auth/openid_connect/callback";
    OIDC_BUTTON_LABEL = "Sign in with Authentik";
    # Sign-in is Authentik's; a super-admin keeps a local password for when
    # Authentik is down. Accounts are made (or linked by email) on first SSO
    # sign-in; Authentik's policy decides who may get that far.
    AUTH_LOCAL_LOGIN_ENABLED = "false";
    AUTH_LOCAL_ADMIN_OVERRIDE_ENABLED = "true";
    AUTH_JIT_MODE = "create_and_link";
  }
  // lib.optionalAttrs ai {
    # The chat assistant (and auto-categorization) on the local Ollama, through
    # a proxy that passes only model listing and chat. Same model as Hermes's
    # fallback (fallback.nix: qwen3.5:4b with a 64K window), so one stays loaded.
    # Slow on the P2000 (minutes for a fresh prompt), hence the long timeouts:
    # (1 + 2 tool rounds) x 600 s + headroom.
    OPENAI_URI_BASE = "http://${gateway}:${toString ollamaProxyPort}/v1";
    OPENAI_REQUEST_TIMEOUT = "600";
    AI_RESPONSE_TIMEOUT = "2100";
    OPENAI_SUPPORTS_PDF_PROCESSING = "false";
  }
  // lib.optionalAttrs (ai && !chatgpt) {
    OPENAI_ACCESS_TOKEN = "ollama-local";
    OPENAI_MODEL = "hermes-local";
    LLM_CONTEXT_WINDOW = "16384";
    ASSISTANT_MAX_TOOL_CALL_ITERATIONS = "2";
  }
  // lib.optionalAttrs chatgpt {
    # LiteLLM's model name; OPENAI_ACCESS_TOKEN (its master key) is in sure.env.
    # The window stays within hermes-local's 64K so the fallback still fits.
    OPENAI_MODEL = "sure-chat";
    LLM_CONTEXT_WINDOW = "32768";
    ASSISTANT_MAX_TOOL_CALL_ITERATIONS = "5";
  };
  volumes = [ "${stateDir}/storage:/rails/storage" ];
  sbaKeyRuby = ''
    key = STDIN.read.strip
    abort "empty key" if key.empty?
    owner = User.where(role: "super_admin").order(:created_at).first
    if owner.nil?
      puts "no super-admin yet: sign in to Sure once, then restart sure-sba-key"
      exit 0
    end
    name = "Second Brain Assistant"
    current = owner.api_keys.active.find_by(name: name)
    if current&.key_matches?(key)
      puts "API key for #{name} already registered"
      exit 0
    end
    current&.revoke!
    owner.api_keys.create!(name: name, key: key, scopes: [ "read_write" ], source: "web")
    puts "API key for #{name} registered"
  '';
  containerUnits = [
    "podman-sure-db"
    "podman-sure-redis"
    "podman-sure-web"
    "podman-sure-worker"
  ];
in
{
  options.modules.sure = {
    enable = lib.mkEnableOption "Sure personal finance (finance.<domain>)";
    subdomain = lib.mkOption {
      type = lib.types.str;
      default = "finance";
    };
    # Nightly upkeep (sure-cleanup.rb): each bank sync leaves Sure's transfer
    # auto-matches pending, and pending pairs still count as income and
    # spending. Confirms the right ones, rejects wrong pairings, matches the
    # rest, and files paychecks and rent cheques. "dry-run" only reports.
    upkeep = lib.mkOption {
      type = lib.types.enum [ "off" "dry-run" "apply" ];
      default = "apply";
    };
    # Which model Sure's chat (and AI rules) use: the local Ollama model, or
    # the owner's ChatGPT plan through LiteLLM with Ollama as its fallback.
    chat = lib.mkOption {
      type = lib.types.enum [ "ollama" "chatgpt" ];
      default = "ollama";
    };
    apiAddress = lib.mkOption {
      type = lib.types.str;
      readOnly = true;
      default = "${webAddress}:3000";
      description = "The web container's own address, for local API clients (sba-mcp).";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = pkgs.stdenv.hostPlatform.system == "x86_64-linux";
        message = "The Sure container image hashes are pinned for x86_64-linux.";
      }
    ];

    homelab.services.sure = {
      displayName = "Sure";
      inherit (cfg) subdomain;
      inherit port;
      auth = "oidc";
      groups = [ "homelab-admin" ];
      icon = "sure.png";
      websockets = true;
      preserveHost = true;
      # Accounts come from Authentik; the open sign-up form would let anyone
      # with the URL make one. Sure sends a fresh install (no users) there, so
      # it goes to the sign-in page instead. (redir runs before reverse_proxy
      # in Caddy's directive order, so its place in the block does not matter.)
      extraCaddyConfig = ''
        @sure_signup path /registration /registration/*
        redir @sure_signup /sessions/new 303
        # Sure's MCP endpoint takes the server token, which can also write and
        # delete; only sba-mcp uses it, on the container's own address.
        @sure_mcp path /mcp /mcp/*
        respond @sure_mcp 404
      '';
      homepage = {
        category = "Cloud & Productivity";
        description = "Budgets, spending and net worth";
      };
    };

    systemd.tmpfiles.rules = [
      "d ${stateDir} 0750 root root - -"
      "d ${stateDir}/secrets 0700 root root - -"
      "d ${stateDir}/dumps 0700 root root - -"
      # podman load unpacks images in TMPDIR; /var/tmp is a 1 GB tmpfs and
      # Sure's image is larger.
      "d ${stateDir}/tmp 0700 root root 1d -"
      # Rails runs as uid 1000 in the image; the postgres image as 999.
      "d ${stateDir}/storage 0750 1000 1000 - -"
      "d ${stateDir}/postgres 0700 999 999 - -"
    ];

    # Authentik's half of the client secret (the blueprint pins !Env SURE_OIDC_SECRET).
    systemd.services = lib.mkMerge [
      # LiteLLM reads its master key from /run/sure/litellm.env.
      (lib.mkIf chatgpt {
        litellm = {
          wants = [ "sure-prepare.service" ];
          after = [ "sure-prepare.service" ];
        };
      })
      (lib.genAttrs [ "authentik" "authentik-worker" "authentik-migrate" ] (_: {
        wants = [ "sure-prepare.service" ];
        after = [ "sure-prepare.service" ];
        serviceConfig.EnvironmentFile = [ "/run/sure/authentik.env" ];
      }))
      (lib.genAttrs containerUnits (_: {
        requires = [ "sure-prepare.service" ];
        after = [ "sure-prepare.service" ];
        environment.TMPDIR = "${stateDir}/tmp";
        serviceConfig.TimeoutStartSec = lib.mkForce "10min";
      }))
      {
        sure-prepare = {
          description = "Prepare Sure's keys, OIDC secret and network";
          requires = [ "systemd-tmpfiles-setup.service" ];
          after = [ "systemd-tmpfiles-setup.service" ];
          before = [ "authentik.service" "authentik-worker.service" "authentik-migrate.service" ];
          wantedBy = [ "multi-user.target" ];
          path = [
            pkgs.coreutils
            pkgs.openssl
            pkgs.podman
          ];
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            RuntimeDirectory = "sure";
            RuntimeDirectoryMode = "0700";
            RuntimeDirectoryPreserve = true;
            UMask = "0077";
          };
          script = ''
            s=${stateDir}/secrets
            # One-time move from the trial (same database and keys).
            if [ -d ${trialDir}/sure/postgres ] && [ -z "$(ls -A ${stateDir}/postgres)" ]; then
              echo "moving the trial's data from ${trialDir}"
              cp -a ${trialDir}/sure/postgres/. ${stateDir}/postgres/
              cp -a ${trialDir}/sure/storage/. ${stateDir}/storage/
              for k in sure-db-password sure-secret-key-base; do
                [ -s ${trialDir}/secrets/$k ] && cp -a ${trialDir}/secrets/$k "$s/''${k#sure-}"
              done
            fi
            make() { [ -s "$s/$1" ] || { openssl rand -hex "$2" > "$s/$1.tmp" && mv "$s/$1.tmp" "$s/$1"; }; }
            make db-password 32
            make secret-key-base 64
            make oidc-secret 48
            # The Second Brain Assistant's API key (sba-mcp's LoadCredential), made
            # here so it always exists; sure-sba-key registers it in Sure.
            make sba-api-key 32
            # Sure's /mcp server token (sba-mcp's read-only pass-through); its user
            # is MCP_USER_EMAIL in mcp-user.env, filled in by sure-sba-key from
            # the database so no address goes in the repository.
            make mcp-token 32
            [ -e $s/mcp-user.env ] || : > $s/mcp-user.env
            printf 'POSTGRES_PASSWORD=%s\nSECRET_KEY_BASE=%s\nOIDC_CLIENT_SECRET=%s\nMCP_API_TOKEN=%s\n' \
              "$(cat $s/db-password)" "$(cat $s/secret-key-base)" "$(cat $s/oidc-secret)" "$(cat $s/mcp-token)" > /run/sure/sure.env
          ''
          + lib.optionalString chatgpt ''
            # LiteLLM's master key: Sure's OpenAI token, so only Sure can use the plan.
            make litellm-key 32
            printf 'OPENAI_ACCESS_TOKEN=sk-%s\n' "$(cat $s/litellm-key)" >> /run/sure/sure.env
            printf 'LITELLM_MASTER_KEY=sk-%s\n' "$(cat $s/litellm-key)" > /run/sure/litellm.env
          ''
          + ''
            printf 'SURE_OIDC_SECRET=%s\n' "$(cat $s/oidc-secret)" > /run/sure/authentik.env
            podman network exists sure || podman network create --interface-name sure0 --subnet ${subnet} sure
          '';
        };
        # Registers sba-api-key as a read_write API key of the owner (the
        # super-admin, i.e. the first account), named for the assistant. Rerun on
        # each deploy; a key with that name and another value is revoked.
        sure-sba-key = {
          description = "Register the Second Brain Assistant's Sure API key";
          wantedBy = [ "multi-user.target" ];
          requires = [ "podman-sure-web.service" ];
          after = [ "podman-sure-web.service" ];
          path = [
            pkgs.podman
            pkgs.systemd
            pkgs.gnused
          ];
          startLimitIntervalSec = 900;
          startLimitBurst = 5;
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            Restart = "on-failure";
            RestartSec = "60s";
          };
          # The key goes in on stdin, never on a command line. First, once:
          # Sure asks for its encryption backfill (until it completes,
          # plaintext in encrypted columns is still accepted).
          script = ''
            if [ ! -e ${stateDir}/.encryption-backfill-done ]; then
              podman exec -e DRY_RUN=false sure-web bin/rails security:backfill_encryption
              touch ${stateDir}/.encryption-backfill-done
            fi
            podman exec -i sure-web bin/rails runner ${lib.escapeShellArg sbaKeyRuby} < ${stateDir}/secrets/sba-api-key
            # The /mcp token acts as the owner; Sure finds the user by email. Captured,
            # never logged. Changing it needs a restart of the web container, which
            # also restarts this unit (Requires=); it is scheduled a few seconds out
            # so this run finishes first instead of being killed mid-way. The rerun
            # then finds nothing to change.
            email=$(podman exec sure-web bin/rails runner \
              'u = User.where(role: "super_admin").order(:created_at).first; puts "OWNER=#{u&.email}"' 2>/dev/null \
              | sed -n 's/^OWNER=//p')
            if [ -n "$email" ]; then
              want="MCP_USER_EMAIL=$email"
              if [ "$(cat ${stateDir}/secrets/mcp-user.env)" != "$want" ]; then
                printf '%s\n' "$want" > ${stateDir}/secrets/mcp-user.env
                echo "Sure's MCP user set; restarting the web container"
                systemd-run --on-active=10s --unit=sure-web-restart-mcp systemctl restart podman-sure-web.service
              fi
            fi
          '';
        };
        sure-upkeep = lib.mkIf (cfg.upkeep != "off") {
          description = "Confirm Sure's transfers and file paychecks/rent (${cfg.upkeep})";
          requires = [ "podman-sure-web.service" ];
          after = [ "podman-sure-web.service" "sure-sba-key.service" ];
          path = [ pkgs.podman ];
          serviceConfig.Type = "oneshot";
          script = ''
            podman exec -i ${lib.optionalString (cfg.upkeep == "apply") "-e APPLY=1 "}sure-web \
              bin/rails runner 'eval($stdin.read)' < ${./sure-cleanup.rb}
          '';
        };
        # A consistent dump for restic; the live Postgres directory is excluded.
        sure-db-dump = {
          description = "Dump Sure's database for the backup";
          requires = [ "podman-sure-db.service" ];
          after = [ "podman-sure-db.service" ];
          path = [ pkgs.podman pkgs.coreutils ];
          serviceConfig = {
            Type = "oneshot";
            UMask = "0077";
          };
          script = ''
            podman exec sure-db pg_dump -U sure --clean --if-exists sure > ${stateDir}/dumps/sure.sql.tmp
            mv ${stateDir}/dumps/sure.sql.tmp ${stateDir}/dumps/sure.sql
          '';
        };
      }
      (lib.genAttrs [ "restic-backups-homelab-local" "restic-backups-homelab-remote" ] (_: {
        wants = [ "sure-db-dump.service" ];
        after = [ "sure-db-dump.service" ];
      }))
    ];

    # After the banks' overnight postings and Sure's own syncs.
    systemd.timers.sure-upkeep = lib.mkIf (cfg.upkeep != "off") {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*-*-* 06:30";
        Persistent = true;
        RandomizedDelaySec = "10min";
      };
    };

    services.restic.backups =
      let
        b = {
          paths = [ stateDir ];
          exclude = [
            "${stateDir}/postgres"
            "${stateDir}/tmp"
          ];
        };
      in
      lib.mkIf (config.modules.backup.enable or false) {
        homelab-local = lib.mkIf config.modules.backup.enableLocalBackup b;
        homelab-remote = lib.mkIf config.modules.backup.enableRemoteBackup b;
      };

    modules.telegramAlerts.watchUnits = containerUnits ++ [
      "sure-prepare"
      "sure-db-dump"
      "sure-sba-key"
      "sure-upkeep"
    ]
    ++ lib.optional chatgpt "litellm";

    networking.firewall.interfaces.sure0 = {
      allowedUDPPorts = [ 53 ];
      allowedTCPPorts = [ 53 ] ++ lib.optional ai ollamaProxyPort;
    };

    # LiteLLM between Sure and the owner's ChatGPT plan (loopback only; Sure
    # reaches it through the Caddy listener below). Its master key is Sure's
    # token. "sure-chat" is ChatGPT and falls back to hermes-local when the
    # plan fails (signed out, rate limit, outage). The sign-in lives in
    # chatgptTokenDir: made by sure-chatgpt-login, renewed by LiteLLM (refresh
    # tokens are single-use, so it must stay writable and unshared).
    services.litellm = lib.mkIf chatgpt {
      enable = true;
      host = "127.0.0.1";
      port = litellmPort;
      environmentFile = "/run/sure/litellm.env";
      environment.CHATGPT_TOKEN_DIR = chatgptTokenDir;
      settings = {
        model_list = [
          {
            model_name = "sure-chat";
            model_info.mode = "responses";
            litellm_params.model = "chatgpt/${chatgptModel}";
          }
          {
            model_name = "hermes-local";
            litellm_params = {
              model = "openai/hermes-local";
              api_base = "http://127.0.0.1:${toString config.services.ollama.port}/v1";
              api_key = "ollama-local";
              timeout = 600;
            };
          }
        ];
        router_settings = {
          fallbacks = [ { sure-chat = [ "hermes-local" ]; } ];
          num_retries = 1;
        };
        litellm_settings = {
          drop_params = true;
          request_timeout = 600;
        };
        general_settings.master_key = "os.environ/LITELLM_MASTER_KEY";
      };
    };
    # Run once as root (and again if LiteLLM logs "re-login required"): a
    # device-code sign-in to ChatGPT as LiteLLM's own user, then a restart.
    environment.systemPackages = lib.optional chatgpt (
      pkgs.writeShellScriptBin "sure-chatgpt-login" ''
        set -eu
        ${pkgs.systemd}/bin/systemd-run --pty --wait --collect --quiet \
          -p DynamicUser=yes -p User=litellm -p StateDirectory=litellm -p UMask=0077 \
          -E CHATGPT_TOKEN_DIR=${chatgptTokenDir} \
          ${pkgs.python3.withPackages (ps: [ ps.litellm ps.mcp ])}/bin/python -c \
          'from litellm.llms.chatgpt.authenticator import Authenticator; Authenticator().get_access_token(); print("Signed in.")'
        ${pkgs.systemd}/bin/systemctl restart litellm.service
        echo "LiteLLM restarted with the new sign-in."
      ''
    );

    # Ollama for Sure's containers: only model listing and chat (no pull,
    # create, delete), and only from the sure0 subnet. It listens on every
    # address (sure0 may not exist yet when Caddy starts); the firewall opens
    # it on sure0 alone and remote_ip refuses anyone else (loopback, tailnet).
    services.caddy.virtualHosts."http://:${toString ollamaProxyPort}" = lib.mkIf ai {
      logFormat = "output discard";
      extraConfig = ''
        # The subnet check sits in each matcher: Caddy runs handle blocks
        # before respond, so a separate "refuse outsiders" respond would never fire.
        @read {
          remote_ip ${subnet}
          method GET
          path /v1/models /v1/models/*
        }
        @chat {
          remote_ip ${subnet}
          method POST
          path /v1/chat/completions
        }
        handle @read {
          reverse_proxy 127.0.0.1:${toString aiUpstream}
        }
        handle @chat {
          reverse_proxy 127.0.0.1:${toString aiUpstream} {
            flush_interval -1
          }
        }
        respond 403
      '';
    };

    virtualisation.oci-containers = {
      backend = "podman";
      containers = {
        sure-db = {
          image = "docker.io/library/postgres:18";
          imageFile = postgresImage;
          pull = "never";
          networks = [ "sure" ];
          environment = {
            inherit (env) POSTGRES_USER POSTGRES_DB;
          };
          environmentFiles = [ "/run/sure/sure.env" ];
          # PostgreSQL 18 images keep their data under /var/lib/postgresql/18.
          volumes = [ "${stateDir}/postgres:/var/lib/postgresql" ];
          podman.sdnotify = "healthy";
          extraOptions = [
            "--health-cmd=pg_isready -U sure -d sure"
            "--health-interval=10s"
            "--health-start-period=30s"
            "--health-retries=12"
          ];
        };
        sure-redis = {
          image = "docker.io/library/redis:7-alpine";
          imageFile = redisImage;
          pull = "never";
          networks = [ "sure" ];
          podman.sdnotify = "healthy";
          extraOptions = [
            "--health-cmd=redis-cli ping"
            "--health-interval=10s"
            "--health-retries=12"
          ];
        };
        sure-web = {
          image = "ghcr.io/we-promise/sure:${tag}";
          imageFile = sureImage;
          pull = "never";
          dependsOn = [
            "sure-db"
            "sure-redis"
          ];
          networks = [ "sure" ];
          ports = [ "127.0.0.1:${toString port}:3000" ];
          extraOptions = [ "--ip=${webAddress}" ];
          environment = env;
          environmentFiles = [
            "/run/sure/sure.env"
            "${stateDir}/secrets/mcp-user.env"
          ];
          inherit volumes;
        };
        sure-worker = {
          image = "ghcr.io/we-promise/sure:${tag}";
          imageFile = sureImage;
          pull = "never";
          dependsOn = [
            "sure-db"
            "sure-redis"
          ];
          networks = [ "sure" ];
          cmd = [
            "bundle"
            "exec"
            "sidekiq"
          ];
          environment = env;
          environmentFiles = [ "/run/sure/sure.env" ];
          inherit volumes;
        };
      };
    };
  };
}
