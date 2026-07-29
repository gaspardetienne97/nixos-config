{
  config,
  lib,
  pkgs,
  ...
}:

{
  options.modules.tailscale = {
    enable = lib.mkEnableOption "Tailscale VPN";
  };

  config = lib.mkIf config.modules.tailscale.enable {
    services.tailscale = {
      enable = true;
      useRoutingFeatures = "server";
    };

    environment.systemPackages = [ pkgs.tailscale ];

    networking.firewall = {
      trustedInterfaces = [ "tailscale0" ];
      allowedUDPPorts = [ config.services.tailscale.port ];
    };
  };
}
