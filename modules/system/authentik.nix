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
