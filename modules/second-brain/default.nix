# Second-brain agent v2: Hermes on Telegram (and later the web dashboard)
# writing a git-versioned Obsidian vault that Nextcloud syncs to my devices.
# Design: docs/plans/2026-12-06-second-brain-agent-design.md
# Phase 2 (vault-mcp): docs/plans/2026-12-14-shared-knowledge-base-design.md
{ lib, ... }:
{
  imports = [
    ./vault.nix
    ./hermes.nix
    ./nextcloud-vault.nix
    ./stt.nix
    ./mcp.nix
    ./fallback.nix
    ./phone.nix
  ];

  options.modules.secondBrain = {
    enable = lib.mkEnableOption "the Second Brain Assistant (sba)";

    vaultDir = lib.mkOption {
      type = lib.types.strMatching "/[^ ]*[^/]";
      default = "/vault/datastorage/obsidian";
      description = "Obsidian vault on the server (restic-backed).";
    };

    nextcloudUser = lib.mkOption {
      type = lib.types.str;
      description = "Nextcloud user who sees the vault as /Obsidian.";
    };

    privateFolders = lib.mkOption {
      type = lib.types.listOf (lib.types.strMatching "[^/.][^ ]*( [^ ]+)*");
      default = [ ];
      example = [
        "20-Areas/Finance"
        "20-Areas/Health"
      ];
      description = "Vault folders never visible to work clients, whatever a note's access says.";
    };

    mcp = {
      enable = lib.mkEnableOption "sba-mcp, the vault for every agent (Phase 2)";
      calendarId = lib.mkOption {
        type = lib.types.nullOr (lib.types.strMatching "[a-zA-Z0-9_-]+");
        default = null;
        description = "Nextcloud event calendar ID to read through Hermes's local socket.";
      };
      officeAccounts = lib.mkOption {
        type = lib.types.listOf (lib.types.strMatching "(google|outlook|yahoo|outlook-[a-z0-9]+(-[a-z0-9]+)*)");
        default = [ ];
        description = "Hermes-only Google, Outlook, and Yahoo accounts.";
      };
      ollamaSocket = lib.mkOption {
        type = lib.types.str;
        default = "/run/sba/embed.sock";
        readOnly = true;
        description = "Unix-socket proxy to Ollama (the sandboxes deny TCP to loopback).";
      };
      hermesSocket = lib.mkOption {
        type = lib.types.str;
        default = "/run/sba/mcp/hermes.sock";
        readOnly = true;
        description = "sba-mcp's local socket: personal scope, no token, group hermes.";
      };
    };
  };
}
