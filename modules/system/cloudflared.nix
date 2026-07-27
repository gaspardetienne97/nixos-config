# Cloudflared Module
# Manages Cloudflare Tunnel for secure service exposure
# Features:
# - Automatic tunnel configuration
# - TLS certificate management
# - Local service proxying
# - Custom domain routing
{
  config,
  lib,
  pkgs,
  ...
}:

{
  options.modules.cloudflared = {
    enable = lib.mkEnableOption "Cloudflare Tunnel service";
  };

  config = lib.mkIf config.modules.cloudflared.enable {
    environment.systemPackages = [ pkgs.cloudflared ];
    users.users.cloudflared = {
      group = "cloudflared";
      isSystemUser = true;
    };
    users.groups.cloudflared = { };
    services.cloudflared = {
      #user = config.defaultConfigurationOptions.username;
      enable = true;
      tunnels = {
        "b80518d1-9def-4a06-bd24-e2ec0a18b12d" = {
          credentialsFile = config.sops.secrets."cloudflare/creds.json".path;
          originRequest = { };
          # All services routed through Caddy tunnel port; per-service hosts
          # are generated from the homelab.services registry.
          ingress =
            let
              domain = config.homelab.domain;
            in
            {
              "${domain}" = {
                service = "http://localhost:8090";
              };
              "www.${domain}" = {
                service = "http://localhost:8090";
              };
              "sso.${domain}" = {
                service = "http://localhost:8090";
              };
              # Authelia (dormant) - removed in a later cleanup task
              "auth.${domain}" = {
                service = "http://localhost:8090";
              };
            }
            // lib.mapAttrs' (
              _: svc:
              lib.nameValuePair "${svc.subdomain}.${domain}" {
                service = "http://localhost:8090";
              }
            ) config.homelab.services;
          default = "http_status:404";
        };
      };
    };
  };
}
