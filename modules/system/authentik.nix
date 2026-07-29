# Authentik SSO Integration Module
#
# This module provides identity and access management using the authentik-nix flake.
# It configures Authentik with PostgreSQL and Redis backends.
#
# Features:
# - SSO authentication for homelab services
# - PostgreSQL database backend
# - Redis cache backend
# - Email configuration
# - Security hardening

{
  config,
  lib,
  pkgs,
  ...
}:

let
  # Blueprint YAML generated from the homelab.services registry.
  blueprints = import ./authentik-blueprints.nix { inherit lib config; };

  # authentik-nix sets settings.blueprints_dir (mkDefault) to the STORE PATH
  # "${staticWorkdirDeps}/blueprints", and Authentik scans ONLY that directory.
  # Symlinking files into /var/lib/authentik/blueprints/ via tmpfiles was never
  # scanned and never worked. Instead we override blueprints_dir with a merged
  # tree containing the bundled defaults PLUS our generated files under
  # custom/. Blueprint instances are keyed by path relative to blueprints_dir,
  # so "custom/groups-apps.yaml" / "custom/oidc.yaml" stay stable across
  # rebuilds even though the store path changes.
  #
  # The tree must contain REAL FILES, never symlinks into other store paths:
  # BlueprintInstance.retrieve_file() resolves each instance path with
  # Path.resolve() (dereferencing symlinks) and rejects it unless the RESOLVED
  # path still starts with blueprints_dir, and clear_failed_blueprints then
  # deletes any instance whose retrieval fails. A symlinkJoin tree therefore
  # gets all its instances (bundled defaults included) deleted seconds after
  # discovery creates them — hence cp -rL below.
  mergedBlueprints = pkgs.runCommand "authentik-blueprints-merged" { } ''
    mkdir -p $out
    cp -rL ${config.services.authentik.authentikComponents.staticWorkdirDeps}/blueprints/. $out/
    chmod -R u+w $out
    mkdir -p $out/custom
    cp ${pkgs.writeText "groups-apps.yaml" blueprints.groupsApps} $out/custom/groups-apps.yaml
    cp ${pkgs.writeText "oidc.yaml" blueprints.oidc} $out/custom/oidc.yaml
    cp ${
      pkgs.writeText "guest-onboarding.yaml" blueprints.guestOnboarding
    } $out/custom/guest-onboarding.yaml
  '';

  # Onboarding helper. Invitations and users are runtime data, not config, so
  # they are created through the API rather than declared in a blueprint.
  inviteCli = pkgs.writeShellApplication {
    name = "homelab-invite";
    runtimeInputs = with pkgs; [
      curl
      jq
      coreutils
    ];
    text = ''
      set -euo pipefail

      AUTHENTIK="https://${config.modules.authentik.domain}"
      TOKEN_FILE="''${AUTHENTIK_TOKEN_FILE:-${
        config.sops.secrets."authentik/api_token".path or "/run/secrets/authentik/api_token"
      }}"

      usage() {
        cat <<'EOF'
      homelab-invite — onboard someone onto the homelab

        homelab-invite link <group> [days]
            Mint an invitation link. They open it, pick a username and
            password, and land in <group>. Default validity: 7 days.

        homelab-invite google <email> <username> <group>
            Pre-create an account so that address can use "Continue with
            Google" straight away. No password is ever set.

        homelab-invite list
            Show outstanding invitations.

      Groups: family, friends (admin accounts are made by hand on purpose).
      EOF
      }

      api() {
        local method="$1" path="$2"
        shift 2
        curl -fsSL -X "$method" "$AUTHENTIK/api/v3$path" \
          -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
          -H "Content-Type: application/json" "$@"
      }

      cmd_link() {
        local group="$1" days="''${2:-7}" flow_pk expires token
        flow_pk=$(api GET "/flows/instances/homelab-enroll-$group/" | jq -r .pk)
        expires=$(date -u -d "+$days days" +%Y-%m-%dT%H:%M:%SZ)
        token=$(api POST /stages/invitation/invitations/ -d "$(jq -n \
          --arg name "invite-$group-$(date +%s)" \
          --arg flow "$flow_pk" \
          --arg expires "$expires" \
          '{name: $name, flow: $flow, expires: $expires, single_use: true, fixed_data: {}}' \
        )" | jq -r .pk)
        echo "Invitation for '$group', valid $days days:"
        echo "  $AUTHENTIK/if/flow/homelab-enroll-$group/?itoken=$token"
      }

      cmd_google() {
        local email="$1" username="$2" group="$3" group_pk user_pk
        group_pk=$(api GET "/core/groups/?name=$group" | jq -r '.results[0].pk')
        if [ "$group_pk" = "null" ]; then
          echo "No such group: $group" >&2
          exit 1
        fi
        user_pk=$(api POST /core/users/ -d "$(jq -n \
          --arg username "$username" --arg email "$email" \
          --arg group_pk "$group_pk" --arg group "$group" \
          '{username: $username, name: $username, email: $email, type: "internal",
            groups: [$group_pk], path: ("users/" + $group)}' \
        )" | jq -r .pk)
        echo "Created $username <$email> in '$group' (pk $user_pk)."
        echo "Tell them to open $AUTHENTIK and choose \"Continue with Google\"."
      }

      case "''${1:-}" in
        link)   [ $# -ge 2 ] || { usage; exit 1; }; cmd_link "$2" "''${3:-7}" ;;
        google) [ $# -eq 4 ] || { usage; exit 1; }; cmd_google "$2" "$3" "$4" ;;
        list)   api GET /stages/invitation/invitations/ \
                  | jq -r '.results[] | "\(.name)\t expires \(.expires)\t \(.pk)"' ;;
        *)      usage; exit 1 ;;
      esac
    '';
  };
in

{
  options.modules.authentik = {
    enable = lib.mkEnableOption "Authentik SSO service";

    domain = lib.mkOption {
      type = lib.types.str;
      default = "auth.gaspardetienne.com";
      description = "Authentik domain";
    };

    adminEmail = lib.mkOption {
      type = lib.types.str;
      default = "gaspardetienne97@users.noreply.github.com";
      description = "Administrator email address";
    };

    inviteCli = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Install the homelab-invite CLI and provision the API token it uses.
        Requires AUTHENTIK_API_TOKEN in the sops-managed authentik_env file and
        the same value as the authentik/api_token secret.
      '';
    };

    signingCertificate = lib.mkOption {
      type = lib.types.str;
      default = "authentik Self-signed Certificate";
      description = ''
        Name of the certificate authentik signs OIDC id_tokens with.

        The built-in self-signed certificate is only created when a certificate
        of that name does not exist — authentik never checks its expiry and
        never renews it. Once it lapses, strict clients reject every id_token
        (Jellyfin's .NET stack validates certificate lifetime; Immich's does
        not, so the failure looks service-specific). Point this at a
        long-lived certificate generated under System > Certificates to avoid
        a silent annual outage.
      '';
    };

    ldapOutpost = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Run an LDAP outpost, so clients that cannot do OIDC can still
        authenticate against Authentik. Jellyfin is the reason it exists — its
        SSO plugin is archived and never supported native TV/phone clients.
        Note that an LDAP bind needs a password, so accounts onboarded through
        Google alone cannot use it until they set one.
      '';
    };

    googleClientId = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "1234567890-abc.apps.googleusercontent.com";
      description = ''
        OAuth client ID from Google Cloud Console. When null the Google login
        source is not created at all. The matching client secret must be set as
        GOOGLE_OAUTH_CLIENT_SECRET in the sops-managed authentik_env file, and
        the client's authorised redirect URI must be
        https://<domain>/source/oauth/callback/google/
      '';
    };
  };

  config = lib.mkIf config.modules.authentik.enable {

    environment.systemPackages = lib.optional config.modules.authentik.inviteCli inviteCli;

    # Declared here rather than in modules/shared/secrets.nix so the CLI and the
    # blueprint that provisions its token stay in one place. Same value as
    # AUTHENTIK_API_TOKEN inside authentik_env, but readable by the admin user.
    sops.secrets = lib.mkIf config.modules.authentik.inviteCli {
      "authentik/api_token" = {
        owner = config.defaultConfigurationOptions.username;
        mode = "0400";
      };
    };

    # LDAP outpost. Its API token is minted by authentik when the blueprint
    # creates the outpost, keyed on a UUID we cannot predict, so rather than
    # hardcoding it we fetch it once per start with the admin token and hand it
    # to the outpost through a runtime environment file.
    services.authentik-ldap = lib.mkIf config.modules.authentik.ldapOutpost {
      enable = true;
      environmentFile = "/run/authentik-ldap-token/env";
    };

    systemd.services.authentik-ldap-token = lib.mkIf config.modules.authentik.ldapOutpost {
      description = "Fetch the LDAP outpost's API token from authentik";
      after = [ "authentik.service" ];
      requires = [ "authentik.service" ];
      before = [ "authentik-ldap.service" ];
      wantedBy = [ "authentik-ldap.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        RuntimeDirectory = "authentik-ldap-token";
        RuntimeDirectoryMode = "0700";
        UMask = "0077";
      };
      path = with pkgs; [
        curl
        jq
      ];
      script = ''
        set -euo pipefail
        token=$(cat ${config.sops.secrets."authentik/api_token".path})
        api() { curl -fsSL -H "Authorization: Bearer $token" "http://localhost:9000/api/v3$1"; }

        # Wait for authentik to answer and for the blueprint to have created the
        # outpost; on a fresh boot the worker may still be applying blueprints.
        for _ in $(seq 1 60); do
          pk=$(api "/outposts/instances/?name=LDAP%20outpost" | jq -r '.results[0].pk // empty') && [ -n "$pk" ] && break
          sleep 5
        done
        if [ -z "''${pk:-}" ]; then
          echo "LDAP outpost not found in authentik after 5 minutes" >&2
          exit 1
        fi

        key=$(api "/core/tokens/ak-outpost-$pk-api/view_key/" | jq -r .key)
        umask 077
        cat > /run/authentik-ldap-token/env <<EOF
        AUTHENTIK_HOST=http://localhost:9000
        AUTHENTIK_INSECURE=true
        AUTHENTIK_TOKEN=$key
        EOF
      '';
    };

    # authentik-nix handles user/group creation automatically - do not define them here

    # Main Authentik service configuration using authentik-nix
    services.authentik = {
      enable = true;
      # This file must contain at minimum:
      #   AUTHENTIK_SECRET_KEY=<64-char random hex>
      #   AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS=0.0.0.0/0
      # The trusted proxy CIDRs fix is critical for Cloudflare Tunnel - without it
      # Authentik sees 127.0.0.1 as client IP and builds broken redirect URLs.
      environmentFile = config.sops.secrets.authentik_env.path;

      settings = {
        # Merged bundled + custom blueprints (see mergedBlueprints above).
        # Plain assignment overrides the module's mkDefault store path.
        blueprints_dir = "${mergedBlueprints}";

        # Email configuration
        email = {
          host = "localhost";
          port = 587;
          username = "mail@gaspardetienne.com";
          use_tls = true;
          use_ssl = false;
          from = "mail@gaspardetienne.com";
          timeout = 30;
        };

        # Security and privacy settings
        disable_startup_analytics = true;
        disable_update_check = true;
        avatars = "initials";
        log_level = "info";

        # Required for Cloudflare Tunnel: trust proxy headers so Authentik
        # knows the real external URL when constructing redirects
        # This is also set via AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS in environmentFile
        # (settings here may be overridden by env vars)
      };
    };

    # Authentik runs on port 9000 (HTTP) and 9443 (HTTPS) by default via authentik-nix
    # The embedded outpost handles forward auth at /outpost.goauthentik.io/auth/caddy

    # Service integration documentation
    environment.etc."authentik/integration-guide.md" = {
      mode = "0644";
      text = ''
        # Authentik Service Integration Guide

        This guide provides instructions for integrating services with Authentik SSO.

        ## Getting Started

        1. **Access Authentik Admin:**
           - URL: `https://${config.modules.authentik.domain}/if/admin/`
           - Use the admin credentials from your secrets file

        2. **Create OAuth/OIDC Applications:**
           - Go to Applications → Applications
           - Create new application for each service
           - Configure OAuth2/OIDC provider settings

        ## Common Integration Patterns

        ### OAuth2/OIDC Configuration
        - **Authorization URL:** `https://${config.modules.authentik.domain}/application/o/authorize/`
        - **Token URL:** `https://${config.modules.authentik.domain}/application/o/token/`
        - **User Info URL:** `https://${config.modules.authentik.domain}/application/o/userinfo/`
        - **JWKS URL:** `https://${config.modules.authentik.domain}/application/o/[app-slug]/jwks/`

        ### User Management
        - Create users in Directory → Users
        - Assign users to appropriate groups
        - Configure group-based access policies

        ## Troubleshooting

        ### Logs
        - Authentik logs: `journalctl -u authentik -f`
        - Worker logs: `journalctl -u authentik-worker -f`

        ### Common Issues
        - Verify redirect URIs match exactly
        - Check SSL certificate configuration
        - Ensure proper group assignments
      '';
    };

    # Authentik runs on 9000 (HTTP) and 9443 (HTTPS) - accessed only via Caddy proxy
    # No direct firewall exposure needed
  };
}
