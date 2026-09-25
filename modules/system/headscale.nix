# Headscale — self-hosted Tailscale control server.
#
# Replaces the hosted Tailscale coordination service, which limits the free
# tier to a handful of users. Friends authenticate with their existing
# Authentik account (OIDC), so the same invite that gets them into Jellyfin
# gets them onto the tailnet, and removing them from a group removes both.
#
# Registered in homelab.services as auth = "oidc": Tailscale clients cannot
# satisfy Caddy forward auth, and headscale runs its own OIDC flow, so the
# registry gives it a vhost and an Authentik application without a forward-auth
# gate. Peer traffic does not pass through here — clients connect directly or
# via DERP relays, so no game ports need exposing.
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.modules.headscale;
  authentikDomain = config.modules.authentik.domain;
in
{
  options.modules.headscale = {
    enable = lib.mkEnableOption "Headscale coordination server";

    subdomain = lib.mkOption {
      type = lib.types.str;
      default = "vpn";
      description = "Subdomain clients point their login server at.";
    };

    port = lib.mkOption {
      type = lib.types.port;
      default = 8083;
      description = "Local port headscale listens on, behind Caddy.";
    };

    baseDomain = lib.mkOption {
      type = lib.types.str;
      default = "ts.gaspardetienne.com";
      description = ''
        MagicDNS suffix for tailnet hostnames, giving names such as
        nixos.ts.gaspardetienne.com. Must differ from the server URL's domain
        and does not need to resolve publicly.
      '';
    };

    groups = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [
        "homelab-admin"
        "family"
        "friends"
      ];
      description = "Authentik groups allowed to enrol devices.";
    };
  };

  config = lib.mkIf cfg.enable {
    services.headscale = {
      enable = true;
      address = "127.0.0.1";
      inherit (cfg) port;

      settings = {
        server_url = "https://${cfg.subdomain}.${config.homelab.domain}";

        # Caddy terminates TLS and Cloudflare fronts it; headscale itself only
        # needs to trust the forwarded headers.
        noise.private_key_path = "/var/lib/headscale/noise_private.key";

        prefixes = {
          v4 = "100.64.0.0/10";
          v6 = "fd7a:115c:a1e0::/48";
        };

        dns = {
          base_domain = cfg.baseDomain;
          magic_dns = true;
          override_local_dns = false;
          nameservers.global = [
            "1.1.1.1"
            "9.9.9.9"
          ];
        };

        # Relaying falls back to Tailscale's public DERP servers, so friends
        # behind CGNAT still connect without opening anything here.
        derp.urls = [ "https://controlplane.tailscale.com/derpmap/default" ];

        # Friends sign in with the Authentik account they already have. The
        # client id and secret are fixed by the blueprint rather than generated,
        # so both ends read the same value from sops.
        oidc = {
          # Slug convention matches authentik-blueprints.nix: <service>-oidc.
          # Without the suffix this 404s and headscale exits at startup with
          # "creating OIDC provider from issuer config: 404 Not Found".
          issuer = "https://${authentikDomain}/application/o/headscale-oidc/";
          client_id = "headscale";
          client_secret_path = config.sops.secrets."headscale/oidc_client_secret".path;
          scope = [
            "openid"
            "profile"
            "email"
            "groups"
          ];
          allowed_groups = cfg.groups;
        };
      };
    };

    sops.secrets."headscale/oidc_client_secret" = {
      owner = "headscale";
      group = "headscale";
      mode = "0400";
    };

    homelab.services.headscale = {
      displayName = "Headscale";
      inherit (cfg) subdomain port;
      # Not "forward": a Tailscale client cannot complete an Authentik forward
      # auth redirect. headscale runs the OIDC flow itself and enforces
      # allowed_groups.
      auth = "oidc";
      inherit (cfg) groups;
      icon = "tailscale.png";
      homepage = {
        category = "System & Monitoring";
        description = "Tailnet coordination server";
      };
    };
  };
}
