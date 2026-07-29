# Minecraft server, managed by the nix-minecraft flake.
#
# Deliberately NOT registered in homelab.services: Minecraft speaks raw TCP,
# not HTTP, so Caddy, the Cloudflare tunnel and Authentik forward auth cannot
# carry it, and the vanilla client cannot perform an OIDC flow. Access control
# is Minecraft's own: online-mode verifies every player against Microsoft, and
# the whitelist below decides who may join.
#
# A web map (BlueMap/Dynmap) would be plain HTTP and *can* be registered in
# homelab.services behind Authentik, if one is ever added.
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.modules.minecraft;
in
{
  options.modules.minecraft = {
    enable = lib.mkEnableOption "Minecraft server";

    port = lib.mkOption {
      type = lib.types.port;
      default = 25565;
      description = "TCP port the server listens on.";
    };

    openToInternet = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Open the server port on every interface, which combined with a router
        port-forward makes it reachable from the internet. Leave false to keep
        it reachable only over Tailscale and the LAN — friends then join via
        the tailnet address instead of a public one.
      '';
    };

    motd = lib.mkOption {
      type = lib.types.str;
      default = "Gaspard's server";
      description = "Message shown in the client's server list.";
    };

    maxPlayers = lib.mkOption {
      type = lib.types.int;
      default = 10;
      description = "Maximum simultaneous players.";
    };

    jvmOpts = lib.mkOption {
      type = lib.types.str;
      default = "-Xms2048M -Xmx4096M";
      description = "JVM heap settings.";
    };

    whitelist = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      default = { };
      example = {
        someFriend = "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx";
      };
      description = ''
        Players allowed to join, as Minecraft username to UUID. Look a UUID up
        at https://mcuuid.net or with
        `curl https://api.mojang.com/users/profiles/minecraft/<name>`.
        This is the access list — an empty whitelist means nobody can join.
      '';
    };

    operators = lib.mkOption {
      type = lib.types.attrsOf lib.types.anything;
      default = { };
      description = "Players granted operator rights, keyed by username.";
    };
  };

  config = lib.mkIf cfg.enable {
    services.minecraft-servers = {
      enable = true;
      eula = true;
      # Per-server firewall handling below; never blanket-open.
      openFirewall = false;

      servers.main = {
        enable = true;
        autoStart = true;
        package = pkgs.minecraftServers.vanilla-1_21;
        inherit (cfg) jvmOpts whitelist operators;

        serverProperties = {
          server-port = cfg.port;
          motd = cfg.motd;
          max-players = cfg.maxPlayers;
          # Verifies each player against Microsoft's session servers. Turning
          # this off would let anyone join under any name.
          online-mode = true;
          white-list = true;
          enforce-whitelist = true;
          difficulty = "normal";
          gamemode = "survival";
        };
      };
    };

    # Reachable over the tailnet by default, so no port has to be exposed to
    # the internet for friends to play.
    networking.firewall.interfaces."tailscale0".allowedTCPPorts = [ cfg.port ];

    networking.firewall.allowedTCPPorts = lib.mkIf cfg.openToInternet [ cfg.port ];
  };
}
