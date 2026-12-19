# Two-week side-by-side trial of three finance apps; one is kept, the other
# two (and this module) are deleted afterwards. See
# docs/plans/2026-12-18-finance-trial.md.
#
#   finance-firefly.<domain>         Firefly III (NixOS module, SQLite)
#   finance-firefly-import.<domain>  its Data Importer (CSV, SimpleFIN)
#   finance-actual.<domain>          Actual Budget (NixOS module)
#   finance-sure.<domain>            Sure (containers: web, worker, Postgres, Redis)
#
# All four sit behind Authentik forward auth, homelab-admin only. Trial data
# is not in restic: the bank CSV exports it is loaded from are the source.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.financeTrial;
  domain = config.homelab.domain;
  stateDir = "/var/lib/finance-trial";
  ports = {
    firefly = 8086;
    fireflyImporter = 8087;
    actual = 5006;
    sure = 3010;
  };
  url = sub: "https://${sub}.${domain}";

  sureImage = pkgs.dockerTools.pullImage {
    imageName = "ghcr.io/we-promise/sure";
    # The "stable" tag on 2026-12-18 = release v2026.12.9.
    imageDigest = "sha256:e0b7770bfcbeb6ea02a9508bd53b12ee20822c1c43111c7e73a204210ab99d67";
    hash = "sha256-WPKMVq/BAxZyz7tLD5dPTzP6mAcwcxe8tLiwe8Irwyo=";
    finalImageTag = "2026.12.9";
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

  sureEnv = {
    SELF_HOSTED = "true";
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
  };
  sureVolumes = [ "${stateDir}/sure/storage:/rails/storage" ];
in
{
  options.modules.financeTrial.enable = lib.mkEnableOption "the Firefly III / Actual Budget / Sure trial";

  config = lib.mkIf cfg.enable (lib.mkMerge [ {
    assertions = [
      {
        assertion = !(config.modules.firefly.enable or false);
        message = "modules.firefly and modules.financeTrial both configure services.firefly-iii.";
      }
      {
        assertion = pkgs.stdenv.hostPlatform.system == "x86_64-linux";
        message = "The Sure container image hashes are pinned for x86_64-linux.";
      }
    ];

    homelab.services = {
      finance-firefly = {
        displayName = "Firefly III (trial)";
        subdomain = "finance-firefly";
        port = ports.firefly;
        icon = "firefly-iii.png";
        homepage = {
          category = "Cloud & Productivity";
          description = "Finance trial: bookkeeping";
        };
      };
      finance-firefly-import = {
        displayName = "Firefly importer (trial)";
        subdomain = "finance-firefly-import";
        port = ports.fireflyImporter;
        icon = "firefly-iii.png";
      };
      finance-actual = {
        displayName = "Actual Budget (trial)";
        subdomain = "finance-actual";
        port = ports.actual;
        icon = "actual-budget.png";
        websockets = true;
        homepage = {
          category = "Cloud & Productivity";
          description = "Finance trial: envelope budget";
        };
      };
      finance-sure = {
        displayName = "Sure (trial)";
        subdomain = "finance-sure";
        port = ports.sure;
        icon = "sure.png";
        websockets = true;
        preserveHost = true;
        homepage = {
          category = "Cloud & Productivity";
          description = "Finance trial: net worth and bank sync";
        };
      };
    };

    systemd.tmpfiles.rules = [
      "d ${stateDir} 0750 root root - -"
      "d ${stateDir}/secrets 0700 root root - -"
      "d ${stateDir}/tmp 0700 root root 1d -"
      "d ${stateDir}/sure 0750 root root - -"
      # Rails runs as uid 1000 (rails) in the image.
      "d ${stateDir}/sure/storage 0750 1000 1000 - -"
      # The official postgres image's postgres user, uid/gid 999.
      "d ${stateDir}/sure/postgres 0700 999 999 - -"
    ];

    # Random keys and passwords, made once and kept outside the store.
    systemd.services.finance-trial-prepare = {
      description = "Prepare the finance trial's keys and Sure's network";
      requires = [ "systemd-tmpfiles-setup.service" ];
      after = [ "systemd-tmpfiles-setup.service" ];
      before = [ "firefly-iii-setup.service" ];
      requiredBy = [ "firefly-iii-setup.service" ];
      path = [
        pkgs.coreutils
        pkgs.openssl
        pkgs.podman
      ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        RuntimeDirectory = "finance-trial";
        RuntimeDirectoryMode = "0700";
        UMask = "0077";
      };
      script = ''
        s=${stateDir}/secrets
        make() { [ -s "$s/$1" ] || { "''${@:2}" > "$s/$1.tmp" && mv "$s/$1.tmp" "$s/$1"; }; }
        make sure-db-password openssl rand -hex 32
        make sure-secret-key-base openssl rand -hex 64
        firefly_key() { printf 'base64:%s' "$(openssl rand -base64 32)"; }
        make firefly-app-key firefly_key
        install -m 0400 -o firefly-iii -g root "$s/firefly-app-key" /run/finance-trial/firefly-app-key
        chmod 0711 /run/finance-trial
        printf 'POSTGRES_PASSWORD=%s\nSECRET_KEY_BASE=%s\n' \
          "$(cat $s/sure-db-password)" "$(cat $s/sure-secret-key-base)" > /run/finance-trial/sure.env
        podman network exists sure || podman network create --interface-name sure0 sure
      '';
    };

    # --- Firefly III ---------------------------------------------------------
    services.firefly-iii = {
      enable = true;
      enableNginx = true;
      virtualHost = "finance-firefly.${domain}";
      settings = {
        APP_URL = url "finance-firefly";
        APP_KEY_FILE = "/run/finance-trial/firefly-app-key";
        DB_CONNECTION = "sqlite";
        TZ = config.time.timeZone;
        TRUSTED_PROXIES = "**";
        # Authentik is the login: the user is the email Caddy copies from the
        # forward-auth answer. Only reachable through Caddy (loopback nginx).
        AUTHENTICATION_GUARD = "remote_user_guard";
        AUTHENTICATION_GUARD_HEADER = "HTTP_X_AUTHENTIK_EMAIL";
      };
    };
    services.firefly-iii-data-importer = {
      enable = true;
      enableNginx = true;
      virtualHost = "finance-firefly-import.${domain}";
      settings = {
        APP_URL = url "finance-firefly-import";
        FIREFLY_III_URL = "http://127.0.0.1:${toString ports.firefly}";
        VANITY_URL = url "finance-firefly";
        TZ = config.time.timeZone;
        TRUSTED_PROXIES = "**";
      };
    };
    # Both vhosts on loopback only; Caddy owns 80/443.
    services.nginx.virtualHosts."finance-firefly.${domain}".listen = [
      {
        addr = "127.0.0.1";
        port = ports.firefly;
      }
    ];
    services.nginx.virtualHosts."finance-firefly-import.${domain}".listen = [
      {
        addr = "127.0.0.1";
        port = ports.fireflyImporter;
      }
    ];

    # --- Actual Budget -------------------------------------------------------
    services.actual = {
      enable = true;
      settings = {
        hostname = "127.0.0.1";
        port = ports.actual;
      };
    };

    # --- Sure ----------------------------------------------------------------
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
            inherit (sureEnv) POSTGRES_USER POSTGRES_DB;
          };
          environmentFiles = [ "/run/finance-trial/sure.env" ];
          # PostgreSQL 18 images keep their data under /var/lib/postgresql/18.
          volumes = [ "${stateDir}/sure/postgres:/var/lib/postgresql" ];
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
          image = "ghcr.io/we-promise/sure:2026.12.9";
          imageFile = sureImage;
          pull = "never";
          dependsOn = [
            "sure-db"
            "sure-redis"
          ];
          networks = [ "sure" ];
          ports = [ "127.0.0.1:${toString ports.sure}:3000" ];
          environment = sureEnv;
          environmentFiles = [ "/run/finance-trial/sure.env" ];
          volumes = sureVolumes;
        };
        sure-worker = {
          image = "ghcr.io/we-promise/sure:2026.12.9";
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
          environment = sureEnv;
          environmentFiles = [ "/run/finance-trial/sure.env" ];
          volumes = sureVolumes;
        };
      };
    };
  } {
    systemd.services = lib.genAttrs [ "podman-sure-db" "podman-sure-redis" "podman-sure-web" "podman-sure-worker" ] (_: {
      requires = [ "finance-trial-prepare.service" ];
      after = [ "finance-trial-prepare.service" ];
      # podman load unpacks the image in TMPDIR; /var/tmp is a 1 GB tmpfs
      # and Sure's image is larger.
      environment.TMPDIR = "${stateDir}/tmp";
      serviceConfig.TimeoutStartSec = lib.mkForce "10min";
    });
  } ]);
}
