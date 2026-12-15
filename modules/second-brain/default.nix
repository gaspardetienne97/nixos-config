# Second-brain agent v2: Hermes on Telegram (and later the web dashboard)
# writing a git-versioned Obsidian vault that Nextcloud syncs to my devices.
# Design: docs/plans/2026-12-06-second-brain-agent-design.md
{ lib, ... }:
{
  imports = [
    ./vault.nix
    ./hermes.nix
    ./nextcloud-vault.nix
    ./stt.nix
  ];

  options.modules.secondBrain = {
    enable = lib.mkEnableOption "the second-brain agent";

    vaultDir = lib.mkOption {
      type = lib.types.strMatching "/[^ ]*[^/]";
      default = "/vault/datastorage/obsidian";
      description = "Obsidian vault on the server (restic-backed).";
    };

    nextcloudUser = lib.mkOption {
      type = lib.types.str;
      description = "Nextcloud user who sees the vault as /Obsidian.";
    };
  };
}
