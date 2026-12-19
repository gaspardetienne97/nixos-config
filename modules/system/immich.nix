{ lib, config, pkgs, ... }:
{
  options.modules.immich = {
    enable = lib.mkEnableOption "immich service";
  };

  config = lib.mkIf config.modules.immich.enable {

    # Register in the homelab service registry
    homelab.services.immich = {
      monitoring = {
        units = [ "immich-server" "immich-machine-learning" "redis-immich" ];
        probe.path = "/api/server/ping";
        probe.host = "[::1]"; # Immich listens on IPv6 loopback only
      };
      displayName = "Immich";
      subdomain = "photos";
      port = 2283;
      auth = "oidc";
      groups = [ "homelab-admin" "family" ];
      icon = "immich.png";
      homepage = {
        category = "Media & Entertainment";
        description = "Photo management & backup";
        widget = {
          type = "immich";
          url = "http://localhost:2283";
          key = "{{HOMEPAGE_VAR_IMMICH_API_KEY}}";
        };
      };
    };

    users.users.immich.extraGroups = [ "video" "render" ];

    services.immich = {
      enable = true;
      # package = pkgs.immich;
      port = 2283;

      #openFirewall = true;

      redis = {
        enable = true;
        host = "127.0.0.1";
        port = 6363;
      };
    };
  };
}
