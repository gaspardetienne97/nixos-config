{
  config,
  lib,
  pkgs,
  ...
}:

{
  options.modules.rustdesk = {
    enable = lib.mkEnableOption "RustDesk remote desktop client";

    server = {
      enable = lib.mkEnableOption "RustDesk relay/signal server";

      domain = lib.mkOption {
        type = lib.types.str;
        description = "Public hostname or IP used by clients to reach this server";
      };
    };
  };

  config = lib.mkIf config.modules.rustdesk.enable {
    # Client package available system-wide
    environment.systemPackages = [ pkgs.rustdesk ];

    # Ensure desktop file is accessible to GNOME
    environment.pathsToLink = [ "/share/applications" ];

    # Run as a user service so it accepts incoming connections on login
    systemd.user.services.rustdesk = {
      description = "RustDesk remote desktop client";
      after = [ "graphical-session.target" ];
      partOf = [ "graphical-session.target" ];
      wantedBy = [ "graphical-session.target" ];
      serviceConfig = {
        ExecStart = "${pkgs.rustdesk}/bin/rustdesk --service";
        Restart = "on-failure";
        RestartSec = 5;
      };
    };

    # Optional relay/signal server
    services.rustdesk-server = lib.mkIf config.modules.rustdesk.server.enable {
      enable = true;
      openFirewall = true;
      signal.relayHosts = [ config.modules.rustdesk.server.domain ];
      relay.enable = true;
      signal.enable = true;
    };
  };
}
