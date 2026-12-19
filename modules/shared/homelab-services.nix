# Single source of truth for exposed homelab services.
# Service modules register entries; caddy/cloudflared/homepage/authentik
# consume the merged set. See docs/plans/2026-07-26-declarative-auth-design.md
{ lib, config, ... }:
{
  imports = [ ./config.nix ];

  options.homelab = {
    domain = lib.mkOption {
      type = lib.types.str;
      default = config.defaultConfigurationOptions.websiteHostName;
      description = "Base domain for all exposed services.";
    };

    services = lib.mkOption {
      default = { };
      description = "Exposed services; each entry generates Caddy vhost, tunnel ingress, Authentik objects, homepage tile.";
      type = lib.types.attrsOf (lib.types.submodule ({ name, ... }: {
        options = {
          displayName = lib.mkOption {
            type = lib.types.str;
            default = name;
            description = "Human-readable name (Authentik app tile, homepage).";
          };
          subdomain = lib.mkOption {
            type = lib.types.strMatching "[a-z0-9-]+";
            description = "Subdomain under homelab.domain.";
          };
          port = lib.mkOption {
            type = lib.types.port;
            description = "Local port Caddy proxies to.";
          };
          auth = lib.mkOption {
            type = lib.types.enum [ "forward" "oidc" "public" ];
            default = "forward";
            description = "forward = Caddy forward_auth via Authentik embedded outpost; oidc = service does native OIDC (no forward auth, still gets Authentik app + policies); public = no auth, no Authentik objects.";
          };
          groups = lib.mkOption {
            type = lib.types.listOf lib.types.str;
            default = [ "homelab-admin" ];
            description = "Authentik groups granted access (policy bindings).";
          };
          nativeAuthPaths = lib.mkOption {
            type = lib.types.listOf (lib.types.strMatching "/[A-Za-z0-9_/*.-]*");
            default = [ ];
            description = "Paths authenticated by the application instead of browser forward auth. The upstream must enforce authentication on these paths.";
          };
          icon = lib.mkOption {
            type = lib.types.nullOr lib.types.str;
            default = null;
            description = "Dashboard Icons PNG filename or absolute URL, shared by Homepage and Authentik application tiles.";
          };
          websockets = lib.mkOption {
            type = lib.types.bool;
            default = false;
            # The hand-set header_up Upgrade/Connection lines reached upstreams as
            # literal "{>Connection}" and broke every upgrade (2026-12-19); Caddy
            # proxies WebSockets on its own.
            description = "Marks a service that uses WebSockets. Informational: Caddy proxies upgrades by itself.";
          };
          preserveHost = lib.mkOption {
            type = lib.types.bool;
            default = false;
            description = "Pass the original Host header upstream (Jellyfin needs this for correct redirect URIs) instead of the proxy_headers snippet default.";
          };
          extraCaddyConfig = lib.mkOption {
            type = lib.types.lines;
            default = "";
            description = "Extra Caddyfile lines inside this service's handle block.";
          };
          homepage = lib.mkOption {
            default = null;
            description = "Homepage tile; null = no tile.";
            type = lib.types.nullOr (lib.types.submodule {
              options = {
                category = lib.mkOption {
                  type = lib.types.enum [
                    "Media & Entertainment"
                    "Cloud & Productivity"
                    "Media Management"
                    "System & Monitoring"
                  ];
                  description = "Homepage category the tile is grouped under.";
                };
                description = lib.mkOption {
                  type = lib.types.str;
                  default = "";
                  description = "Short blurb shown on the homepage tile.";
                };
                widget = lib.mkOption {
                  type = lib.types.nullOr (lib.types.attrsOf lib.types.anything);
                  default = null;
                  description = "Verbatim gethomepage widget attrset (API keys via {{HOMEPAGE_VAR_*}}).";
                };
              };
            });
          };
        };
      }));
    };
  };
}
