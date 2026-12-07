# The vault directory and its shared group. Members of `vault`: me, hermes,
# nextcloud. Default ACLs keep every new file group-read/write whoever
# creates it (Nextcloud's PHP, the agent, me).
{ config, lib, ... }:
let
  cfg = config.modules.secondBrain;
  owner = config.defaultConfigurationOptions.username;
in
{
  config = lib.mkIf cfg.enable {
    users.groups.vault = { };
    users.users.${owner}.extraGroups = [ "vault" ];

    systemd.tmpfiles.rules = [
      "d ${cfg.vaultDir} 2770 ${owner} vault - -"
      "A+ ${cfg.vaultDir} - - - - default:group:vault:rwX,group:vault:rwX"
      "d ${cfg.vaultDir}/Sources 2770 ${owner} vault - -"
      "d ${cfg.vaultDir}/_meta 2770 ${owner} vault - -"
    ]
    # Mounted read-only into the agent's unit (hermes.nix), so they must
    # exist before it starts. `-` leaves existing modes and owners alone.
    ++ map (d: "d ${cfg.vaultDir}/${d} - - - -") [
      ".obsidian"
      "Templates"
      "40-Archive"
    ];
  };
}
