{ config
, lib
, pkgs
, personal-website
, ...
}:

let
  cfg = config.modules.website;
  hasOwners = cfg.cms.ownerEmails != [ ] || cfg.cms.ownerEmailsSecret != null;

  # The build pinned by this flake's lock. Without autoUpdate it is what runs;
  # with autoUpdate it only seeds the profile below on first boot.
  website = personal-website.packages.${pkgs.stdenv.hostPlatform.system}.default;

  # One source for the public URL: ORIGIN (SvelteKit's cross-site check) and
  # BETTER_AUTH_URL (which builds the OIDC redirect URI) must not drift apart.
  siteUrl = "https://${config.homelab.domain}";

  # With autoUpdate the site runs from a nix profile that the updater moves
  # forward, so a CMS save goes live without a system rebuild (and without
  # bumping nixpkgs: the site builds against its own flake.lock).
  #
  # Rollback (lasts until the next updater run builds main again, so stop
  # the timer too if main itself is the problem):
  #   nix-env --profile /nix/var/nix/profiles/personal-website --rollback
  #   systemctl restart personal-website
  #   systemctl stop personal-website-update.timer   # until main is fixed
  profile = "/nix/var/nix/profiles/personal-website";
  siteFlake = "github:gaspardetienne97/PersonalWebsite";

  # What the units run: the profile, or the locked build directly.
  app = if cfg.autoUpdate.enable then profile else "${website}";

  # Generations of the profile kept after a switch; each is a full build
  # (~1.5G, mostly node_modules). nh's weekly clean prunes profiles too.
  keepGenerations = 5;

  envFile = cfg.auth.enable || cfg.cms.enable;

  updater = pkgs.writeShellApplication {
    name = "personal-website-update";
    runtimeInputs = [
      config.nix.package
      config.systemd.package
      pkgs.coreutils
      pkgs.jq
      pkgs.util-linux # flock
    ];
    text = ''
      profile=${profile}
      flake=${siteFlake}

      # systemd never runs two instances of this oneshot at once; the lock
      # covers someone running the script by hand alongside the timer.
      exec 9>/run/lock/personal-website-update.lock
      if ! flock -n 9; then
        echo "another update is running; skipping"
        exit 0
      fi

      nix_flags=(
        --extra-experimental-features "nix-command flakes"
        --option accept-flake-config false
      )

      # Resolve main once and build exactly that commit, so the log names
      # what went live. --refresh skips the cached answer for the branch.
      rev=$(nix "''${nix_flags[@]}" flake metadata "$flake" --refresh --json | jq -r .revision)
      if [ -z "$rev" ] || [ "$rev" = null ]; then
        echo "could not resolve $flake to a commit" >&2
        exit 1
      fi

      before=$(readlink -e "$profile" || true)

      # A failed build exits non-zero here (set -e): the profile only moves
      # when the build succeeds, so the running site is left alone.
      after=$(nix "''${nix_flags[@]}" build "$flake/$rev#web" \
        --profile "$profile" --no-link --print-out-paths --print-build-logs)

      if [ "$before" = "$after" ]; then
        echo "up to date at $rev ($after)"
        exit 0
      fi

      echo "switching to $rev: ''${before:-none} -> $after"
      systemctl restart personal-website.service
      nix-env --profile "$profile" --delete-generations +${toString keepGenerations}
      echo "personal-website now runs $rev"
    '';
  };
in
{
  options.modules.website = {
    enable = lib.mkEnableOption "personal website service";

    auth.enable = lib.mkEnableOption ''
      sign-in via Authentik (Better Auth).

      Keep this off until all three secrets exist, because sops-nix validates
      secrets at build time: turning it on first fails the build with
      "the key 'personal-website' cannot be found".

        1. personal-website/better_auth_secret  (sops secrets file)
        2. personal-website/oidc_client_secret  (sops secrets file)
        3. PERSONAL_WEBSITE_OIDC_SECRET         (authentik's environmentFile)

      2 and 3 must be the same value: the blueprint pins the client secret
      rather than letting authentik generate one, so both ends have to agree.
      This flag also gates the authentik provider, application and policy
      binding (see authentik-blueprints.nix)
    '';

    autoUpdate.enable = lib.mkEnableOption ''
      following the site's GitHub main without a system rebuild.

      A timer builds ${siteFlake}#web every 15 minutes into the profile
      ${profile} and restarts the site when the build changed. A failed
      build changes nothing. The site then runs from that profile, seeded with
      this flake's locked build on first boot; with this off it runs the
      locked build directly, as before.

      Rollback: `nix-env --profile ${profile} --rollback`, then
      `systemctl restart personal-website`. The next run builds main again,
      so stop personal-website-update.timer until main is fixed
    '';

    cms = {
      enable = lib.mkEnableOption ''
        the site's CMS at /admin, which commits content to GitHub.

        Keep this off until personal-website/cms_github_token is in the sops
        secrets file (a fine-grained GitHub token: this repo only, Contents
        read and write), for the same reason as auth.enable. Needs auth.enable:
        /admin is only for signed-in owners. Steps in handoff/homelab-cms.md in
        the website repo
      '';

      ownerEmails = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
        example = [ "me@example.com" ];
        description = ''
          Emails, as Authentik reports them, of the people allowed into /admin
          (CMS_OWNER_EMAILS). Empty leaves /admin off. Owners must also be in
          ownerGroup, since whoever enrolls through an invitation types their
          own email.
        '';
      };

      ownerEmailsSecret = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        example = "personal/email";
        description = ''
          A sops key holding owner emails (comma-separated), added to
          ownerEmails at runtime, so the address never lands in this public
          repository or the Nix store.
        '';
      };

      ownerGroup = lib.mkOption {
        type = lib.types.str;
        default = "homelab-admin";
        description = ''
          The Authentik group owners must also be in (CMS_OWNER_GROUP), read
          from the "groups" claim of the ID token Authentik issues at sign-in,
          so a change takes effect at the owner's next sign-in. Keep it a group
          no invitation or enrollment flow assigns. Empty leaves /admin off.
        '';
      };
    };

    scores = {
      enable = lib.mkEnableOption ''
        Woodshed's MuseScore scores on this server: a scores folder the site
        reads (MUSIC_SCORES_DIR) and the download job, which the site's
        package ships as bin/woodshed-fetch-scores.

        The job drives Orca's browser, so it is a systemd user service of
        `user`, whose desktop session runs Orca; MuseScore's Cloudflare check
        stops a headless browser here. Signing in to MuseScore in the job's
        Orca browser profile is a person's job, once; the job stops with a
        log line when the session is signed out. Run it by hand with
        `systemctl --user start woodshed-fetch-scores` and read
        `journalctl --user -u woodshed-fetch-scores`
      '';

      nightly = lib.mkEnableOption ''
        the nightly timer for the download job. Keep it off while another
        machine still runs the download: both would spend the same
        MuseScore account's daily limit
      '';

      dir = lib.mkOption {
        type = lib.types.path;
        default = "/var/lib/woodshed-scores";
        description = ''
          Where scores and manifest.json live. Owned by `user`, group
          personal-website (setgid), so the job writes and the site reads.
          Copyrighted: never in git or the Nix store.
        '';
      };

      user = lib.mkOption {
        type = lib.types.str;
        default = "gaspard";
        description = "The user whose desktop session runs Orca; the job runs as them.";
      };

      orcaCli = lib.mkOption {
        type = lib.types.str;
        default = "orca-ide";
        description = "Orca's CLI. Here `orca` is GNOME's screen reader.";
      };

      orcaProfile = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = ''
          The Orca browser profile id the job opens its tab in, holding only
          its MuseScore session (`orca-ide tab profile list`). Null uses
          Orca's default profile.
        '';
      };

      schedule = lib.mkOption {
        type = lib.types.str;
        default = "*-*-* 22:15:00";
        description = "systemd OnCalendar for the nightly run.";
      };

      nightlyCap = lib.mkOption {
        type = lib.types.ints.between 1 20;
        default = 20;
        description = ''
          Scores per night (MAX). 20 is MuseScore's stated daily limit, but
          it also locks the account for a few nights at irregular points;
          lower this if that keeps happening.
        '';
      };
    };
  };

  config = lib.mkIf config.modules.website.enable {
    assertions = [
      {
        assertion = cfg.cms.enable -> cfg.auth.enable;
        message = "modules.website.cms.enable needs modules.website.auth.enable: /admin is only for signed-in owners.";
      }
    ];

    warnings =
      lib.optional (cfg.cms.enable && !hasOwners)
        "modules.website.cms is on but has no owners (cms.ownerEmails, cms.ownerEmailsSecret), so /admin stays off."
      ++ lib.optional (cfg.cms.enable && cfg.cms.ownerGroup == "")
        "modules.website.cms is on but cms.ownerGroup is empty, so /admin stays off.";

    # Create a systemd service to run your SvelteKit app
    systemd.services.personal-website = {
      description = "Personal Website (Node.js + SvelteKit)";
      after = [ "network.target" "postgresql.service" ];
      wants = [ "postgresql.service" ];
      wantedBy = [ "multi-user.target" ];

      environment = {
        # SvelteKit adapter-node configuration
        PORT = "3000";
        HOST = "0.0.0.0";
        ORIGIN = siteUrl;

        # Application configuration
        NODE_ENV = "production";
        # Unix socket path avoids TCP auth rules and is simpler for local-only access
        DATABASE_URL = "postgresql:///personal-website?host=/run/postgresql";

        # Additional runtime environment variables
        BODY_SIZE_LIMIT = "5242880"; # 5MB limit
        XFF_DEPTH = "1"; # Trust first proxy for X-Forwarded-For
      }
      // lib.optionalAttrs cfg.scores.enable {
        # Read-only for the site: it reads through the folder's group.
        MUSIC_SCORES_DIR = cfg.scores.dir;
      }
      // lib.optionalAttrs cfg.auth.enable {

        # Sign-in: Better Auth with Authentik as the OIDC provider. The
        # client secret and BETTER_AUTH_SECRET arrive via EnvironmentFile
        # below, so they stay out of the store and out of `systemctl show`.
        #
        # BETTER_AUTH_URL builds the redirect URI, which must match the
        # provider's strict URI in authentik-blueprints.nix exactly.
        BETTER_AUTH_URL = siteUrl;
        # Slug suffix matches authentik-blueprints.nix: <service>-oidc. The
        # site appends .well-known/openid-configuration, so this must be
        # reachable from this host, not only from a browser.
        AUTHENTIK_ISSUER = "https://${config.modules.authentik.domain}/application/o/personal-website-oidc/";
        AUTHENTIK_CLIENT_ID = "personal-website";
      }
      // lib.optionalAttrs (cfg.cms.enable && cfg.cms.ownerEmails != [ ] && cfg.cms.ownerEmailsSecret == null) {
        CMS_OWNER_EMAILS = lib.concatStringsSep "," cfg.cms.ownerEmails;
      }
      // lib.optionalAttrs (cfg.cms.enable && hasOwners) {
        # Not a secret; the GitHub token (and owner emails from sops) come
        # through EnvironmentFile.
        CMS_OWNER_GROUP = cfg.cms.ownerGroup;
      };
      serviceConfig = {
        Type = "simple";
        User = "personal-website";
        Group = "personal-website";
        WorkingDirectory = "${app}/lib";

        # Run the SvelteKit app with Node.js
        ExecStart = "${app}/bin/personal-website";

        # Graceful shutdown
        KillSignal = "SIGTERM";
        TimeoutStopSec = 30;

        # Restart configuration
        Restart = "always";
        RestartSec = 10;

        # Security hardening
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        ReadWritePaths = [ "/var/lib/personal-website" ];

        # Resource limits
        MemoryMax = "512M";
        TasksMax = 50;
      }
      // lib.optionalAttrs envFile {
        EnvironmentFile = config.sops.templates."personal-website.env".path;
      };
    };

    # First boot with autoUpdate: point the profile at the locked build, which
    # is already in this system's closure, so the site starts offline and
    # before the updater has run. Skipped once the profile exists.
    systemd.services.personal-website-profile = lib.mkIf cfg.autoUpdate.enable {
      description = "Seed the personal website's profile with the locked build";
      wantedBy = [ "multi-user.target" ];
      requiredBy = [ "personal-website.service" ]
        ++ lib.optional cfg.auth.enable "personal-website-migrate.service";
      before = [
        "personal-website.service"
        "personal-website-migrate.service"
        "personal-website-update.service"
      ];
      unitConfig.ConditionPathExists = "!${profile}";
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${config.nix.package}/bin/nix-env --profile ${profile} --set ${website}";
      };
    };

    # Runs as root: it writes the profile and restarts the site. The build
    # itself goes through nix-daemon, sandboxed like any other.
    systemd.services.personal-website-update = lib.mkIf cfg.autoUpdate.enable {
      description = "Build the personal website from GitHub main and switch to it";
      wants = [ "network-online.target" ];
      after = [ "network-online.target" "nix-daemon.socket" ];
      # A rebuild must not kill a build halfway; the next timer run is soon.
      restartIfChanged = false;
      environment = {
        HOME = "/root";
        NIX_REMOTE = "daemon";
      };
      serviceConfig = {
        Type = "oneshot";
        ExecStart = lib.getExe updater;
      };
    };

    systemd.timers.personal-website-update = lib.mkIf cfg.autoUpdate.enable {
      description = "Follow the personal website's GitHub main";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:0/15";
        Persistent = true;
        RandomizedDelaySec = "2min";
      };
    };

    # Create user for the service
    users.users.personal-website = {
      isSystemUser = true;
      group = "personal-website";
      home = "/var/lib/personal-website";
      createHome = true;
      description = "Personal Website service user";
    };

    users.groups.personal-website = {
      members = [ "personal-website" ];
    };


    # Set up PostgreSQL database — connection via Unix socket, no TCP auth rules needed
    services.postgresql = {
      enable = true;
      ensureDatabases = [ "personal-website" ];
      ensureUsers = [{
        name = "personal-website";
        ensureDBOwnership = true;
      }];
    };


    # Sign-in secrets. Both are referenced by the rendered env file below
    # rather than systemd `environment`, which would put them in the store.
    #
    # oidc_client_secret is the same value authentik reads as
    # PERSONAL_WEBSITE_OIDC_SECRET from its own environmentFile: the blueprint
    # pins client_id/client_secret instead of generating them, so both ends
    # must agree. See the personal-website entry in authentik-blueprints.nix.
    #
    # cms_github_token is the fine-grained token the CMS commits with: only
    # the PersonalWebsite repo, Contents read/write, with an expiry.
    sops.secrets = lib.mkMerge [
      (lib.mkIf (cfg.cms.enable && cfg.cms.ownerEmailsSecret != null) {
        ${cfg.cms.ownerEmailsSecret} = { };
      })
      (lib.mkIf cfg.auth.enable {
        "personal-website/better_auth_secret" = {
          owner = "personal-website";
          group = "personal-website";
          mode = "0400";
        };
        "personal-website/oidc_client_secret" = {
          owner = "personal-website";
          group = "personal-website";
          mode = "0400";
        };
      })
      (lib.mkIf cfg.cms.enable {
        "personal-website/cms_github_token" = {
          owner = "personal-website";
          group = "personal-website";
          mode = "0400";
        };
      })
    ];

    # systemd reads EnvironmentFile as root before entering the sandbox, so
    # this needs no owner of its own. restartUnits picks up a rotated secret;
    # note that changing BETTER_AUTH_SECRET signs every session out.
    sops.templates."personal-website.env" = lib.mkIf envFile {
      content = lib.optionalString cfg.auth.enable ''
        BETTER_AUTH_SECRET=${config.sops.placeholder."personal-website/better_auth_secret"}
        AUTHENTIK_CLIENT_SECRET=${config.sops.placeholder."personal-website/oidc_client_secret"}
      '' + lib.optionalString cfg.cms.enable ''
        CMS_GITHUB_TOKEN=${config.sops.placeholder."personal-website/cms_github_token"}
      '' + lib.optionalString (cfg.cms.enable && cfg.cms.ownerEmailsSecret != null) ''
        CMS_OWNER_EMAILS=${lib.concatStringsSep "," (cfg.cms.ownerEmails ++ [ config.sops.placeholder.${cfg.cms.ownerEmailsSecret} ])}
      '';
      mode = "0400";
      restartUnits = [ "personal-website.service" ];
    };

    # Authentik's half of the same credential. The blueprint pins
    # client_secret to !Env PERSONAL_WEBSITE_OIDC_SECRET, so the authentik
    # units need the value in their environment.
    #
    # Rendered as a second EnvironmentFile rather than appended to the
    # authentik_env blob: the site's credential then lives with the site's
    # other secrets, rotating it is one edit, and nothing has to decrypt and
    # rewrite an existing secret. EnvironmentFile is a list on these units, so
    # this adds to authentik_env rather than replacing it.
    sops.templates."authentik-personal-website.env" = lib.mkIf cfg.auth.enable {
      content = ''
        PERSONAL_WEBSITE_OIDC_SECRET=${config.sops.placeholder."personal-website/oidc_client_secret"}
      '';
      mode = "0400";
      restartUnits = [
        "authentik.service"
        "authentik-worker.service"
      ];
    };

    # All three, matching the set authentik_env is given to: the worker and
    # the migrate unit apply blueprints, and the server reads provider config.
    systemd.services.authentik.serviceConfig.EnvironmentFile =
      lib.mkIf cfg.auth.enable [ config.sops.templates."authentik-personal-website.env".path ];
    systemd.services.authentik-worker.serviceConfig.EnvironmentFile =
      lib.mkIf cfg.auth.enable [ config.sops.templates."authentik-personal-website.env".path ];
    systemd.services.authentik-migrate.serviceConfig.EnvironmentFile =
      lib.mkIf cfg.auth.enable [ config.sops.templates."authentik-personal-website.env".path ];

    # Create Better Auth's tables (auth_user, auth_account, auth_session,
    # auth_verification). Nothing else does: the schema lives in the app's
    # TypeScript and the repo has no generated migrations, so the deploy
    # pushes it with drizzle-kit. Without this, the site serves fine but
    # sign-in dies on `relation "auth_verification" does not exist` and
    # Cloudflare shows a 502 for the POST to /login.
    #
    # Guarded to create-only: it pushes only when the tables are absent, so a
    # first deploy or a fresh database is set up automatically while an
    # existing one is never altered. `push --force` auto-approves destructive
    # statements, which must not run unattended against live data -- a schema
    # CHANGE stays a deliberate `pnpm db:push`.
    #
    # Runs the schema of the build the site runs (`app`), so with autoUpdate
    # it reads the profile, not the locked build.
    #
    # Not requiredBy personal-website.service: the app already degrades to
    # signed-out when the database is unusable, so a failed migration should
    # not take the whole site down. It surfaces in `systemctl --failed`.
    systemd.services.personal-website-migrate = lib.mkIf cfg.auth.enable {
      description = "Create the personal website's auth tables if absent";
      after = [ "postgresql.service" ];
      requires = [ "postgresql.service" ];
      before = [ "personal-website.service" ];
      wantedBy = [ "multi-user.target" ];
      path = [ pkgs.nodejs ];
      environment.DATABASE_URL = "postgresql:///personal-website?host=/run/postgresql";
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = "personal-website";
        Group = "personal-website";
        WorkingDirectory = "${app}/lib";
        ExecStart = "${pkgs.writeShellScript "personal-website-migrate" ''
          set -euo pipefail
          existing=$(${config.services.postgresql.package}/bin/psql "$DATABASE_URL" -tAc \
            "select 1 from information_schema.tables where table_schema = 'public' and table_name = 'auth_verification'")
          if [ "$existing" = "1" ]; then
            echo "auth tables already present; leaving the schema alone"
            exit 0
          fi
          # A bundled build (no node_modules) ships the schema as SQL, written
          # by `drizzle-kit export` at build time; older builds ship drizzle-kit.
          if [ -f ${app}/lib/schema.sql ]; then
            echo "auth tables absent; applying the build's schema.sql"
            exec ${config.services.postgresql.package}/bin/psql "$DATABASE_URL" \
              -v ON_ERROR_STOP=1 --single-transaction -f ${app}/lib/schema.sql
          fi
          echo "auth tables absent; pushing the drizzle schema"
          exec ${app}/lib/node_modules/.bin/drizzle-kit push --force
        ''}";
      };
    };

    # Woodshed's scores folder: the job's user writes, the site reads through
    # the group. setgid so new files and folders keep the group. tmpfiles only
    # sets the top folder; the job's umask (022) leaves its files readable.
    systemd.tmpfiles.rules = lib.mkIf cfg.scores.enable [
      "d ${cfg.scores.dir} 2750 ${cfg.scores.user} personal-website -"
    ];

    # A user unit, because Orca runs in the user's desktop session; ConditionUser
    # keeps it off for everyone else. Runs the job the site's package ships, so
    # with autoUpdate it is the revision the site runs.
    systemd.user.services.woodshed-fetch-scores = lib.mkIf cfg.scores.enable {
      description = "Download Woodshed's MuseScore scores through Orca";
      unitConfig.ConditionUser = cfg.scores.user;
      environment = {
        MUSIC_SCORES_DIR = cfg.scores.dir;
        MAX = toString cfg.scores.nightlyCap;
        ORCA_CLI = cfg.scores.orcaCli;
        # orca-ide is a per-user package; user units don't get the login PATH.
        PATH = lib.mkForce "/etc/profiles/per-user/${cfg.scores.user}/bin:/run/current-system/sw/bin";
      }
      // lib.optionalAttrs (cfg.scores.orcaProfile != null) {
        ORCA_PROFILE = cfg.scores.orcaProfile;
      };
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${app}/bin/woodshed-fetch-scores";
        # A night's 20 scores with their pauses take a few minutes; a hung
        # Orca call must not hold the unit forever.
        TimeoutStartSec = "1h";
      };
    };

    systemd.user.timers.woodshed-fetch-scores = lib.mkIf (cfg.scores.enable && cfg.scores.nightly) {
      description = "Nightly Woodshed score download";
      unitConfig.ConditionUser = cfg.scores.user;
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = cfg.scores.schedule;
        # A night missed while the server was off runs at the next boot.
        Persistent = true;
      };
    };
  };
}
