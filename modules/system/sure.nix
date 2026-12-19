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
            printf 'POSTGRES_PASSWORD=%s\nSECRET_KEY_BASE=%s\nOIDC_CLIENT_SECRET=%s\n' \
              "$(cat $s/db-password)" "$(cat $s/secret-key-base)" "$(cat $s/oidc-secret)" > /run/sure/sure.env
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
          path = [ pkgs.podman ];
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
    ];

    networking.firewall.interfaces.sure0 = {
      allowedUDPPorts = [ 53 ];
      allowedTCPPorts = [ 53 ];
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
          environmentFiles = [ "/run/sure/sure.env" ];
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
