# Phase 1: the Obsidian vault on the server.
#
# Ownership: gaspard:vault, setgid, with default ACLs so every file anyone
# creates stays group-read/write. Members of `vault`: gaspard, syncthing,
# hermes. Group membership is not what limits Hermes: its unit sees the vault
# read-only and only 00-Inbox writable (hermes.nix).
{ config, lib, ... }:
let
  cfg = config.modules.knowledgeAgent;
  owner = config.defaultConfigurationOptions.username;
  folders = [
    "00-Inbox"
    "10-Projects"
    "20-Areas"
    "30-Resources"
    "40-Archive"
    "Sources"
    "_dashboards"
  ];
in
{
  options.modules.knowledgeAgent.vault = {
    enable = lib.mkEnableOption "the Obsidian vault on the server";
  };

  config = lib.mkIf (cfg.enable && cfg.vault.enable) {
    users.groups.vault = { };
    users.users.${owner}.extraGroups = [ "vault" ];

    systemd.tmpfiles.rules = [
      "d ${cfg.vaultDir} 2770 ${owner} vault - -"
      # Recursive, re-applied at boot: default ACL for new entries, access ACL
      # for existing ones (Syncthing and editors may create files 0644).
      "A+ ${cfg.vaultDir} - - - - default:group:vault:rwX,group:vault:rwX"
    ]
    ++ map (d: "d ${cfg.vaultDir}/${d} 2770 ${owner} vault - -") folders;
  };
}
