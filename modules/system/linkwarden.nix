# Linkwarden at links.<domain>: bookmarks, each kept as a screenshot, PDF,
# single-file HTML and readable text.
#
# Sign-in is Authentik through Linkwarden's own OpenID Connect (no forward
# auth, so the API, browser extension and phone app work); no local passwords
# or sign-up. The NextAuth key and OIDC client secret are generated here once,
# in /var/lib/linkwarden-secrets (backed up), so nothing goes through sops.
#
# linkwarden-owner creates the owner's account and the Second Brain
# Assistant's API token before anyone signs in; the first Authentik sign-in
# is linked to that account by its verified email.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.linkwarden;
  lw = config.services.linkwarden;
  domain = config.homelab.domain;
  host = "links.${domain}";
  port = 8786;
  secretsDir = "/var/lib/linkwarden-secrets";
  assistant = config.modules.secondBrain.enable && config.modules.secondBrain.mcp.enable;
  tokenName = "Second Brain Assistant";
  psql = "${config.services.postgresql.package}/bin/psql";
  chain = "linkwarden-lo";
  iptables = "${pkgs.iptables}/bin/iptables";

  # The same token the app's own "Access Tokens" page would make (postToken.ts):
  # an encrypted JWT whose jti is recorded in AccessToken. next-auth picks the
  # jti itself, so it is read back. Prints "<jti> <token>".
  mintToken = pkgs.writeText "linkwarden-mint-token.js" ''
    const { encode, decode } = require("${lw.package}/share/linkwarden/node_modules/next-auth/jwt");
    const secret = process.env.NEXTAUTH_SECRET;
    const days = 73000;
    const now = Math.floor(Date.now() / 1000);
    encode({
      token: { id: Number(process.argv[2]), iat: now, exp: now + days * 86400 },
      maxAge: days * 86400,
      secret,
    }).then(async (token) => console.log((await decode({ token, secret })).jti, token));
  '';
in
{
  options.modules.linkwarden = {
    enable = lib.mkEnableOption "Linkwarden (bookmarks with archived copies)";
    ownerUsername = lib.mkOption {
      type = lib.types.strMatching "[a-z0-9_-]{3,50}";
      description = "Username of the owner's account, made before their first sign-in.";
    };
    ownerEmailSecret = lib.mkOption {
      type = lib.types.str;
      example = "personal/email";
      description = "sops key holding the owner's Authentik email, which links their sign-in to the account.";
    };
    tokenFile = lib.mkOption {
      type = lib.types.path;
      readOnly = true;
      default = "/var/lib/sba-tokens/linkwarden";
      description = "The assistant's API token (read by sba-mcp through LoadCredential).";
    };
  };

  config = lib.mkIf cfg.enable {
    homelab.services.linkwarden = {
      displayName = "Linkwarden";
      subdomain = "links";
      inherit port;
      auth = "oidc";
      groups = [ "homelab-admin" ];
      icon = "linkwarden.png";
      homepage = {
        category = "Cloud & Productivity";
        description = "Saved links and articles, archived";
      };
      monitoring = {
        units = [
          "linkwarden"
          "linkwarden-worker"
          "linkwarden-owner"
        ];
        probe = {
          host = "127.0.0.1";
          path = "/api/v1/logins";
        };
      };
    };

    services.linkwarden = {
      enable = true;
      host = "127.0.0.1";
      inherit port;
      environmentFile = "${secretsDir}/linkwarden.env";
      environment = {
        NEXTAUTH_URL = "https://${host}/api/v1/auth";
        BASE_URL = "https://${host}";
        NEXT_PUBLIC_CREDENTIALS_ENABLED = "false";
        NEXT_PUBLIC_AUTHENTIK_ENABLED = "true";
        AUTHENTIK_CUSTOM_NAME = "Authentik";
        AUTHENTIK_ISSUER = "https://auth.${domain}/application/o/linkwarden-oidc";
        AUTHENTIK_CLIENT_ID = "linkwarden";
        # Chromium's profile and downloads: /tmp is a small tmpfs here.
        TMPDIR = lw.cacheLocation;
      };
    };

    sops.secrets.${cfg.ownerEmailSecret} = { };

    systemd.tmpfiles.rules = lib.optionals assistant [
      "d ${dirOf cfg.tokenFile} 0711 root root -"
      "f ${cfg.tokenFile} 0600 ${lw.user} ${lw.group} -"
    ];

    systemd.services = lib.mkMerge [
      {
        linkwarden-secrets = {
          description = "Generate Linkwarden's keys";
          wantedBy = [ "multi-user.target" ];
          before = [
            "linkwarden.service"
            "linkwarden-worker.service"
            "authentik.service"
            "authentik-worker.service"
            "authentik-migrate.service"
          ];
          path = [ pkgs.openssl ];
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            UMask = "0077";
            StateDirectory = "linkwarden-secrets";
            StateDirectoryMode = "0700";
          };
          script = ''
            cd ${secretsDir}
            for name in nextauth-secret oidc-secret; do
              if [ ! -s $name ]; then
                openssl rand -hex 32 > $name.tmp
                mv $name.tmp $name
              fi
            done
            printf 'NEXTAUTH_SECRET=%s\nAUTHENTIK_CLIENT_SECRET=%s\n' \
              "$(cat nextauth-secret)" "$(cat oidc-secret)" > linkwarden.env
            printf 'LINKWARDEN_OIDC_SECRET=%s\n' "$(cat oidc-secret)" > authentik.env
          '';
        };

        # The shared PostgreSQL setup can finish on a live switch before it knows
        # about Linkwarden (as for Tandoor), so make sure of the database here.
        linkwarden-database = {
          description = "Initialize Linkwarden's PostgreSQL database and role";
          requires = [ "postgresql.target" ];
          after = [ "postgresql.target" ];
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            User = "postgres";
            Group = "postgres";
          };
          script = ''
            ${psql} -X -v ON_ERROR_STOP=1 -h /run/postgresql \
              -p ${toString config.services.postgresql.settings.port} -d postgres <<'SQL'
            SELECT 'CREATE ROLE ${lw.database.user} LOGIN'
              WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${lw.database.user}') \gexec
            SELECT 'CREATE DATABASE ${lw.database.name} OWNER ${lw.database.user}'
              WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '${lw.database.name}') \gexec
            SQL
          '';
        };

        linkwarden-owner = {
          description = "Create the owner's Linkwarden account and the assistant's API token";
          wantedBy = [ "multi-user.target" ];
          requires = [ "linkwarden.service" ];
          after = [ "linkwarden.service" ];
          path = [
            pkgs.curl
            pkgs.nodejs
          ];
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            User = lw.user;
            Group = lw.group;
            UMask = "0077";
            EnvironmentFile = lw.environmentFile;
            LoadCredential = "email:${config.sops.secrets.${cfg.ownerEmailSecret}.path}";
            TimeoutStartSec = "5min";
            NoNewPrivileges = true;
            PrivateTmp = true;
            ProtectSystem = "strict";
            ProtectHome = true;
            ReadWritePaths = lib.optional assistant (dirOf cfg.tokenFile);
          };
          script = ''
            api=http://127.0.0.1:${toString port}/api/v1
            # It answers once the database migrations are done.
            until curl -sf -o /dev/null --max-time 5 $api/logins; do sleep 2; done
            sql() {
              ${psql} -X -q -tA -v ON_ERROR_STOP=1 -h ${lw.database.host} \
                -p ${toString config.services.postgresql.settings.port} -d ${lw.database.name} "$@"
            }

            # As Linkwarden's own sign-up leaves it (dashboard included), plus no
            # duplicate links. An account that exists is left alone.
            email=$(tr -d '[:space:]' < "$CREDENTIALS_DIRECTORY/email")
            sql -v email="$email" -v username=${cfg.ownerUsername} <<'SQL'
            WITH owner AS (
              INSERT INTO "User" ("uuid", "name", "username", "email", "emailVerified", "preventDuplicateLinks", "updatedAt")
              SELECT gen_random_uuid(), :'username', :'username', :'email', now(), true, now()
              WHERE NOT EXISTS (SELECT FROM "User" WHERE "username" = :'username' OR "email" = :'email')
              RETURNING "id"
            )
            INSERT INTO "DashboardSection" ("userId", "type", "order")
            SELECT owner."id", s.type::"DashboardSectionType", s.ord
            FROM owner, (VALUES ('STATS', 0), ('RECENT_LINKS', 1), ('PINNED_LINKS', 2)) AS s(type, ord);
            SQL
          ''
          + lib.optionalString assistant ''
            token_works() {
              [ -s ${cfg.tokenFile} ] && printf 'Authorization: Bearer %s\n' "$(cat ${cfg.tokenFile})" |
                curl -sf -o /dev/null --max-time 15 -H @- $api/collections
            }
            if ! token_works; then
              id=$(sql -v email="$email" <<<'SELECT "id" FROM "User" WHERE "email" = :'"'email'"';')
              [ -n "$id" ] || { echo "no account has the owner's email" >&2; exit 1; }
              minted=$(node ${mintToken} "$id")
              jti=''${minted%% *} token=''${minted#* }
              sql -v id="$id" -v jti="$jti" -v name=${lib.escapeShellArg tokenName} <<'SQL'
            UPDATE "AccessToken" SET "revoked" = true WHERE "userId" = :id AND "name" = :'name';
            INSERT INTO "AccessToken" ("name", "userId", "token", "expires", "updatedAt")
            VALUES (:'name', :id, :'jti', now() + interval '73000 days', now());
            SQL
              # In place: sba-mcp-linkwarden-token.path sees it and restarts sba-mcp.
              printf '%s\n' "$token" > ${cfg.tokenFile}
              token_works || { echo "Linkwarden refused the new token" >&2; exit 1; }
            fi
          '';
        };
      }

      # Authentik's half of the client secret (the blueprint pins !Env
      # LINKWARDEN_OIDC_SECRET). Optional (`-`): Linkwarden must never be able
      # to keep Authentik, everyone's sign-in, from starting.
      (lib.genAttrs [ "authentik" "authentik-worker" "authentik-migrate" ] (_: {
        wants = [ "linkwarden-secrets.service" ];
        after = [ "linkwarden-secrets.service" ];
        serviceConfig.EnvironmentFile = [ "-${secretsDir}/authentik.env" ];
      }))

      # Both open pages from the internet: keep them off the LAN and the
      # tailnet (its DNS aside). Loopback is narrowed by the firewall below.
      (lib.genAttrs [ "linkwarden" "linkwarden-worker" ] (_: {
        requires = [ "linkwarden-secrets.service" "linkwarden-database.service" ];
        after = [ "linkwarden-secrets.service" "linkwarden-database.service" ];
        # Give up (one alert) instead of restarting every 3 s for ever.
        startLimitIntervalSec = 600;
        startLimitBurst = 5;
        serviceConfig = {
          ProtectSystem = "strict";
          IPAddressAllow = [
            "127.0.0.1/32"
            "100.100.100.100/32"
            "fd7a:115c:a1e0::53/128"
          ];
          IPAddressDeny = [
            "127.0.0.0/8"
            "::1/128"
            "10.0.0.0/8"
            "172.16.0.0/12"
            "192.168.0.0/16"
            "169.254.0.0/16"
            "100.64.0.0/10"
            "fc00::/7"
            "fe80::/10"
          ];
        };
      }))
    ];

    # On loopback, Linkwarden's user reaches only itself: its port, and the
    # ephemeral ports of its own helpers (Prisma's query engine, the worker's
    # SSRF proxy). A saved page's scripts cannot reach the other services.
    networking.firewall.extraCommands = ''
      ${iptables} -N ${chain} 2>/dev/null || true
      ${iptables} -F ${chain}
      ${iptables} -A ${chain} -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
      ${iptables} -A ${chain} -p tcp -d 127.0.0.1 --dport ${toString port} -j ACCEPT
      ${iptables} -A ${chain} -p tcp -d 127.0.0.1 --dport 32768:60999 -j ACCEPT
      ${iptables} -A ${chain} -j REJECT
      ${iptables} -C OUTPUT -o lo -m owner --uid-owner ${lw.user} -j ${chain} 2>/dev/null \
        || ${iptables} -I OUTPUT -o lo -m owner --uid-owner ${lw.user} -j ${chain}
    '';
    networking.firewall.extraStopCommands = ''
      ${iptables} -D OUTPUT -o lo -m owner --uid-owner ${lw.user} -j ${chain} 2>/dev/null || true
      ${iptables} -F ${chain} 2>/dev/null || true
      ${iptables} -X ${chain} 2>/dev/null || true
    '';

    # The database is in the PostgreSQL dumps; these are the archived copies and keys.
    services.restic.backups =
      let
        data.paths = [
          lw.storageLocation
          secretsDir
        ];
      in
      lib.mkIf (config.modules.backup.enable or false) {
        homelab-local = lib.mkIf config.modules.backup.enableLocalBackup data;
        homelab-remote = lib.mkIf config.modules.backup.enableRemoteBackup data;
      };
  };
}
