# Phase 1: sync the vault to my laptop and phone over the tailnet only.
#
# Reachability comes from the firewall, not the listen address: 22000 is not
# in allowedTCPPorts, and tailscale0 is a trusted interface (tailscale.nix),
# so only tailnet peers can connect. Discovery, relays and NAT traversal are
# off, so nothing is announced to or relayed through the internet.
{
  config,
  lib,
  ...
}:
let
  cfg = config.modules.knowledgeAgent;
  scfg = cfg.syncthing;
in
{
  options.modules.knowledgeAgent.syncthing = {
    enable = lib.mkEnableOption "Syncthing for the vault, tailnet only";

    devices = lib.mkOption {
      default = { };
      description = "Devices the vault is shared with. Device IDs are public identifiers, not secrets.";
      type = lib.types.attrsOf (
        lib.types.submodule {
          options = {
            id = lib.mkOption {
              type = lib.types.str;
              description = "Syncthing device ID.";
            };
            address = lib.mkOption {
              type = lib.types.str;
              example = "tcp://laptop.tailnet.example:22000";
              description = "Tailnet address (MagicDNS name or 100.x IP); no dynamic discovery is used.";
            };
          };
        }
      );
    };
  };

  config = lib.mkIf (cfg.enable && cfg.syncthing.enable) {
    assertions = [
      {
        assertion = cfg.vault.enable;
        message = "modules.knowledgeAgent.syncthing needs modules.knowledgeAgent.vault.";
      }
      {
        assertion = config.modules.tailscale.enable;
        message = "modules.knowledgeAgent.syncthing is tailnet-only and needs modules.tailscale.";
      }
    ];

    services.syncthing = {
      enable = true;
      # Default `syncthing` user, state in /var/lib/syncthing.
      openDefaultPorts = false;
      guiAddress = "127.0.0.1:8384";
      guiPasswordFile = config.sops.secrets."knowledge-agent/syncthing_gui_password".path;
      # Nix is the source of truth: GUI-added devices/folders are reverted.
      overrideDevices = true;
      overrideFolders = true;

      settings = {
        options = {
          listenAddresses = [ "tcp://0.0.0.0:22000" ];
          globalAnnounceEnabled = false;
          localAnnounceEnabled = false;
          relaysEnabled = false;
          natEnabled = false;
          urAccepted = -1;
          crashReportingEnabled = false;
        };

        devices = lib.mapAttrs (_: d: {
          inherit (d) id;
          addresses = [ d.address ];
        }) scfg.devices;

        folders.${cfg.vaultName} = {
          id = "obsidian-vault";
          label = "Obsidian";
          path = cfg.vaultDir;
          devices = lib.attrNames scfg.devices;
          # Permission bits from phones/laptops are meaningless here; the
          # vault's ACLs decide (vault.nix).
          ignorePerms = true;
          # Per-device UI state and OS litter; applied through the REST API.
          ignorePatterns = [
            ".obsidian/workspace.json"
            ".obsidian/workspace-mobile.json"
            "(?d).DS_Store"
            "(?d)Thumbs.db"
            # write-note's temp files, which exist for milliseconds.
            "(?d).ka-tmp-*"
          ];
          # Deletions or overwrites from any device stay recoverable for 30 days.
          versioning = {
            type = "trashcan";
            params.cleanoutDays = "30";
          };
        };
      };
    };

    users.users.${config.services.syncthing.user}.extraGroups = [ "vault" ];

    # The upstream unit has no filesystem confinement; it only needs its own
    # state and the vault.
    systemd.services.syncthing.serviceConfig = {
      ProtectSystem = "strict";
      ProtectHome = true;
      ReadWritePaths = [
        config.services.syncthing.dataDir
        cfg.vaultDir
      ];
      UMask = "0007";
    };

    sops.secrets."knowledge-agent/syncthing_gui_password" = {
      owner = config.services.syncthing.user;
      mode = "0400";
      restartUnits = [ "syncthing-init.service" ];
    };
  };
}
