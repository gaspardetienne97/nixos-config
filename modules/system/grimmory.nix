{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.grimmory;
  stateDir = "${config.modules.nixarr.dataDir}/.state/grimmory";
  booksDir = "${config.modules.nixarr.mediaDir}/books";
  bookdropDir = "${config.modules.nixarr.dataDir}/bookdrop";
  syncConfig = pkgs.writeText "grimmory-libraries.json" (builtins.toJSON cfg.settingsSync.libraries);

  # Exactly the strings Grimmory v3.5.0 accepts (UserProvisioningService,
  # OidcGroupMappingService); anything else would be silently ignored there.
  permissions = [
    "permissionUpload" "permissionDownload" "permissionEditMetadata" "permissionManageLibrary"
    "permissionEmailBook" "permissionDeleteBook" "permissionAccessOpds" "permissionSyncKoreader"
    "permissionSyncKobo" "permissionManageMetadataConfig" "permissionAccessBookdrop"
    "permissionAccessLibraryStats" "permissionAccessUserStats" "permissionAccessTaskManager"
    "permissionManageGlobalPreferences" "permissionManageIcons" "permissionManageFonts"
    "permissionMoveOrganizeFiles" "permissionBulkAutoFetchMetadata" "permissionBulkCustomFetchMetadata"
    "permissionBulkEditMetadata" "permissionBulkLockUnlockMetadata" "permissionBulkRegenerateCover"
    "permissionBulkResetBookloreReadProgress" "permissionBulkResetBookReadStatus"
    "permissionBulkResetKoReaderReadProgress"
  ];
  permissionList = lib.types.listOf (lib.types.enum permissions);
  readerPermissions = [
    "permissionDownload"
    "permissionEmailBook"
    "permissionAccessOpds"
    "permissionSyncKoreader"
    "permissionSyncKobo"
  ];
  oidcConfig = pkgs.writeText "grimmory-oidc.json" (
    builtins.toJSON {
      enabled = true;
      provider = {
        providerName = "Authentik";
        # Public client (PKCE), provider generated in authentik-blueprints.nix.
        clientId = "grimmory";
        issuerUri = "https://auth.${config.homelab.domain}/application/o/grimmory-oidc/";
        scopes = "openid profile email groups offline_access";
        claimMapping = {
          username = "preferred_username";
          name = "name";
          email = "email";
          groups = "groups";
        };
      };
      autoProvision = {
        enable = true;
        # An existing local account with the same username is linked, not duplicated.
        linkLocalAccounts = true;
        inherit (cfg.oidc.newUsers) permissions libraries;
      };
      # Replace: a user's rights follow their Authentik groups at every login.
      groupSyncMode = "ON_LOGIN";
      inherit (cfg.oidc) forceOnly;
      groupMappings = cfg.oidc.groupMappings;
    }
  );
  grimmoryImage = pkgs.dockerTools.pullImage {
    imageName = "ghcr.io/grimmory-tools/grimmory";
    imageDigest = "sha256:bf6fe21c6e247597f7869664a440b5a34242e2d2940575cae39c17bfaa66dc0b";
    hash = "sha256-CZQSMUTffMfbpCyczenMSkthewMNwDdRiAVvLlHLZus=";
    finalImageTag = "v3.5.0";
    arch = "amd64";
  };
  databaseImage = pkgs.dockerTools.pullImage {
    imageName = "docker.io/library/mariadb";
    imageDigest = "sha256:bc474f00629f0123c10f9e1bca193a45d18af15a274cf0656acda64f1086c3b6";
    hash = "sha256-NnPVR3Eg/B8p+v4A3NjwzF4cQ/1d/Xty4LYHaeuYdsM=";
    finalImageTag = "11.4.8";
    arch = "amd64";
  };
in
{
  options.modules.grimmory.enable = lib.mkEnableOption "Grimmory ebook and audiobook library with Kindle delivery";
  options.modules.grimmory.settingsSync = {
    enable = lib.mkEnableOption "Grimmory library reconciliation through its API";
    credentialsFile = lib.mkOption {
      type = lib.types.str;
      default = "/run/secrets/grimmory/admin_credentials";
      description = "Runtime JSON file containing an existing administrator's username and password; use SOPS.";
    };
    libraries = lib.mkOption {
      type = lib.types.listOf (pkgs.formats.json { }).type;
      default = [
        {
          name = "Books";
          paths = [ { path = "/books"; } ];
          watch = true;
          organizationMode = "BOOK_PER_FOLDER";
          allowedFormats = [
            "EPUB"
            "PDF"
            "CBX"
            "MOBI"
            "AZW3"
            "FB2"
            "AUDIOBOOK"
          ];
        }
      ];
      description = "Managed libraries. Existing paths and organization modes must match; undeclared libraries are preserved.";
    };
  };
  options.modules.grimmory.oidc = {
    enable = lib.mkEnableOption "Authentik login (native OIDC), applied by settingsSync through Grimmory's API";
    forceOnly = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Hide the local login (admins keep /login?local=true).";
    };
    newUsers = {
      permissions = lib.mkOption {
        type = permissionList;
        default = readerPermissions;
        description = "Permissions of accounts created on first login (before group mapping applies).";
      };
      libraries = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ "Books" ];
      };
    };
    groupMappings = lib.mkOption {
      description = "Authentik group -> Grimmory rights; exactly this set (undeclared mappings are removed).";
      type = lib.types.listOf (
        lib.types.submodule {
          options = {
            group = lib.mkOption { type = lib.types.str; };
            admin = lib.mkOption {
              type = lib.types.bool;
              default = false;
            };
            permissions = lib.mkOption {
              type = permissionList;
              default = [ ];
            };
            libraries = lib.mkOption {
              type = lib.types.listOf lib.types.str;
              default = [ "Books" ];
            };
          };
        }
      );
      default = [
        {
          group = "homelab-admin";
          admin = true;
        }
        {
          group = "family";
          permissions = readerPermissions;
        }
      ];
    };
  };

  config = lib.mkIf cfg.enable {
    sops.secrets."grimmory/admin_credentials" = lib.mkIf cfg.settingsSync.enable {
      mode = "0400";
      restartUnits = [ "grimmory-settings-sync.service" ];
    };
    systemd.services.grimmory-settings-sync = lib.mkIf cfg.settingsSync.enable {
      description = "Reconcile Grimmory libraries (and OIDC login) through its local API";
      wantedBy = [ "multi-user.target" ];
      requires = [ "podman-grimmory.service" ];
      after = [ "podman-grimmory.service" ];
      # On a switch that adds the Authentik provider, this can run before the
      # authentik worker has applied the blueprint; the OIDC test then fails
      # and the login stays off. Retry a few times instead of giving up.
      startLimitIntervalSec = 900;
      startLimitBurst = 5;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        DynamicUser = true;
        LoadCredential = [ "admin.json:${cfg.settingsSync.credentialsFile}" ];
        ExecStart = "${pkgs.python3}/bin/python3 ${./grimmory-sync.py} --config ${syncConfig}${lib.optionalString cfg.oidc.enable " --oidc ${oidcConfig}"} --credentials %d/admin.json";
        TimeoutStartSec = "5min";
        Restart = "on-failure";
        RestartSec = "60s";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        RestrictAddressFamilies = [ "AF_INET" ];
      };
    };
    assertions = [
      {
        assertion = cfg.oidc.enable -> cfg.settingsSync.enable;
        message = "modules.grimmory.oidc is applied by settingsSync (it needs the admin credentials).";
      }
      {
        assertion = config.modules.nixarr.enable;
        message = "Grimmory uses the nixarr media group and shared library directories.";
      }
      {
        assertion = pkgs.stdenv.hostPlatform.system == "x86_64-linux";
        message = "The Grimmory container image hashes are pinned for x86_64-linux.";
      }
    ];

    homelab.services.grimmory = {
      monitoring.units = [ "podman-grimmory" "podman-grimmory-db" ];
      displayName = "Grimmory";
      # No Grimmory entry in Dashboard Icons yet; use its BookLore predecessor.
      icon = "booklore.png";
      subdomain = "books";
      port = 6060;
      # Native OIDC (Settings > OIDC in Grimmory; public client "grimmory",
      # PKCE) instead of forward auth: one login, and Grimmory's own API
      # clients (Kobo sync, KOReader, OPDS) authenticate themselves.
      auth = "oidc";
      groups = [
        "homelab-admin"
        "family"
      ];
      websockets = true;
      preserveHost = true;
      homepage = {
        category = "Media & Entertainment";
        description = "Ebooks, audiobooks and Send to Kindle";
      };
    };

    users.users.grimmory = {
      isSystemUser = true;
      group = "media";
    };
    systemd.tmpfiles.rules = [
      "d ${stateDir} 0750 root media - -"
      "d ${stateDir}/data 0700 grimmory media - -"
      "d ${stateDir}/secrets 0700 root root - -"
      # MariaDB's datadir (/var/lib/mysql in the container), owned by the
      # image's mysql user, uid/gid 999 (no userns remap; on the host 999 is
      # avahi, which cannot traverse the 0750 root:media parent). A `d` rule
      # re-applies owner and mode on every tmpfiles run: root:root here took the
      # directory away from the running mysqld at each switch, and tables it had
      # not opened yet (oidc_group_mapping) then looked missing.
      "d ${stateDir}/database 0700 999 999 - -"
      "d ${bookdropDir} 2775 root media - -"
      "d ${booksDir} 2775 root media - -"
    ];

    services.shelfmark.environment = lib.mkIf config.nixarr.shelfmark.enable {
      # Both formats share a title folder for Grimmory's Book Per Folder mode.
      INGEST_DIR = booksDir;
      DESTINATION_AUDIOBOOK = booksDir;
      BOOKS_OUTPUT_MODE = "folder";
      FILE_ORGANIZATION = "organize";
      TEMPLATE_ORGANIZE = "{Author}/{Title}/{Title}";
      FILE_ORGANIZATION_AUDIOBOOK = "organize";
      TEMPLATE_AUDIOBOOK_ORGANIZE = "{Author}/{Title}/{Title}{ - PartNumber}";
      AUDIOBOOK_LIBRARY_URL = "https://books.${config.homelab.domain}";
      CALIBRE_WEB_URL = "https://books.${config.homelab.domain}";
    };

    # Aardvark DNS listens on this bridge for container-name resolution.
    networking.firewall.interfaces.grimmory0 = {
      allowedUDPPorts = [ 53 ];
      allowedTCPPorts = [ 53 ];
    };

    # Persist random database credentials outside the store. Rebuilds reuse them;
    # only the root-readable environment files under /run are regenerated.
    systemd.services.grimmory-prepare = {
      description = "Prepare Grimmory network and database credentials";
      requires = [ "systemd-tmpfiles-setup.service" ];
      after = [ "systemd-tmpfiles-setup.service" ];
      path = [
        pkgs.coreutils
        pkgs.openssl
        pkgs.podman
      ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        RuntimeDirectory = "grimmory-credentials";
        RuntimeDirectoryMode = "0700";
        UMask = "0077";
      };
      script = ''
        podman network exists grimmory || podman network create --interface-name grimmory0 grimmory
        for name in database-password root-password; do
          secret="${stateDir}/secrets/$name"
          if [ ! -s "$secret" ]; then
            if [ -d "${stateDir}/database/mysql" ]; then
              echo "Missing Grimmory database credentials; restore them from backup." >&2
              exit 1
            fi
            openssl rand -hex 32 > "$secret.tmp"
            mv "$secret.tmp" "$secret"
          fi
        done
        {
          printf 'DATABASE_PASSWORD=%s\n' "$(cat ${stateDir}/secrets/database-password)"
          printf 'USER_ID=%s\n' "$(id -u grimmory)"
          printf 'GROUP_ID=%s\n' "$(id -g grimmory)"
        } > /run/grimmory-credentials/app.env.tmp
        mv /run/grimmory-credentials/app.env.tmp /run/grimmory-credentials/app.env
        {
          printf 'MARIADB_PASSWORD=%s\n' "$(cat ${stateDir}/secrets/database-password)"
          printf 'MARIADB_ROOT_PASSWORD=%s\n' "$(cat ${stateDir}/secrets/root-password)"
        } > /run/grimmory-credentials/database.env.tmp
        mv /run/grimmory-credentials/database.env.tmp /run/grimmory-credentials/database.env
      '';
    };

    virtualisation.oci-containers = {
      backend = "podman";
      containers = {
        grimmory-db = {
          image = "docker.io/library/mariadb:11.4.8";
          imageFile = databaseImage;
          pull = "never";
          networks = [ "grimmory" ];
          environment = {
            MARIADB_DATABASE = "grimmory";
            MARIADB_USER = "grimmory";
            TZ = config.time.timeZone;
          };
          environmentFiles = [ "/run/grimmory-credentials/database.env" ];
          volumes = [ "${stateDir}/database:/var/lib/mysql" ];
          podman.sdnotify = "healthy";
          extraOptions = [
            "--health-cmd=healthcheck.sh --connect --innodb_initialized"
            "--health-interval=10s"
            "--health-start-period=60s"
            "--health-retries=12"
          ];
        };
        grimmory = {
          image = "ghcr.io/grimmory-tools/grimmory:v3.5.0";
          imageFile = grimmoryImage;
          pull = "never";
          dependsOn = [ "grimmory-db" ];
          networks = [ "grimmory" ];
          ports = [ "127.0.0.1:6060:6060" ];
          environment = {
            DATABASE_URL = "jdbc:mariadb://grimmory-db:3306/grimmory";
            DATABASE_USERNAME = "grimmory";
            TZ = config.time.timeZone;
            API_DOCS_ENABLED = "false";
            ALLOWED_ORIGINS = "https://books.${config.homelab.domain}";
          };
          environmentFiles = [ "/run/grimmory-credentials/app.env" ];
          volumes = [
            "${stateDir}/data:/app/data"
            "${booksDir}:/books"
            "${bookdropDir}:/bookdrop"
          ];
          podman.sdnotify = "healthy";
        };
      };
    };

    systemd.services.podman-grimmory-db = {
      requires = [ "grimmory-prepare.service" ];
      after = [ "grimmory-prepare.service" ];
      serviceConfig.TimeoutStartSec = lib.mkForce "10min";
    };
    systemd.services.podman-grimmory = {
      requires = [ "grimmory-prepare.service" ];
      after = [ "grimmory-prepare.service" ];
      serviceConfig.TimeoutStartSec = lib.mkForce "10min";
    };
  };
}
