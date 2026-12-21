# Nextcloud is how the vault reaches my devices (Remotely Save on the phone,
# the desktop client on the Mac). The vault stays where it is and is mounted
# into my Nextcloud account as local External Storage at /Obsidian.
#
# Nextcloud does not notice files written behind its back, so sba-commit
# and sba-undo touch a request file; a path unit then runs `occ files:scan`
# on the mount. A 15-minute timer catches anything else.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.secondBrain;
  occ = lib.getExe config.services.nextcloud.occ;
  mountPoint = "/Obsidian";
  user = lib.escapeShellArg cfg.nextcloudUser;
  scanRequest = "${config.services.hermes-agent.stateDir}/sba/nextcloud-scan-request";
  findMount = ''${occ} files_external:list --output=json | jq -r '.[] | select(.mount_point == "${mountPoint}") | .mount_id' | head -n1'';
in
{
  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.modules.nextcloud.enable;
        message = "modules.secondBrain syncs the vault through Nextcloud; enable modules.nextcloud.";
      }
    ];

    # No files_external_allow_create_new_local: in Nextcloud 35 it only gates
    # creating local mounts from the web UI/API (StoragesController); occ
    # creates this one regardless.
    users.users.nextcloud.extraGroups = [ "vault" ];
    # php-fpm keeps the groups it started with; restart it once so Nextcloud
    # can read the vault. (occ and nextcloud-cron start fresh every run.)
    systemd.services.phpfpm-nextcloud.restartTriggers = [ "sba-vault-group" ];

    systemd.services.sba-nextcloud-mount = {
      description = "Mount the Obsidian vault into Nextcloud";
      wantedBy = [ "multi-user.target" ];
      after = [ "nextcloud-setup.service" ];
      requires = [ "nextcloud-setup.service" ];
      path = [ pkgs.jq ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = "nextcloud";
      };
      script = ''
        set -o pipefail
        ${occ} app:enable files_external
        id=$(${findMount})
        if [ -z "$id" ]; then
          # Restricted from the start: a mount without applicable users or
          # groups is visible to every Nextcloud user. With --output=json,
          # create prints just the new id.
          id=$(${occ} files_external:create --output=json \
            --applicable-user=${user} \
            ${mountPoint} local null::null -c datadir=${cfg.vaultDir})
        fi
        case "$id" in
          "" | *[!0-9]*) echo "unexpected files_external mount id: $id" >&2; exit 1 ;;
        esac
        # Also repairs a mount created global by an earlier version.
        ${occ} files_external:applicable --add-user=${user} "$id"
        ${occ} files_external:option "$id" filesystem_check_changes 1
        ${occ} files_external:option "$id" enable_sharing false
        # Nextcloud Text re-saves a Markdown file in its own format (blank
        # lines, escaping) once it is open for editing, which can mangle
        # Obsidian frontmatter and [[links]]. Open files read-only; its Edit
        # button still switches a file to editing. Applies to all users.
        ${occ} config:app:set text open_read_only_enabled --value=true --type=boolean
      '';
    };

    systemd.services.sba-nextcloud-scan = {
      description = "Tell Nextcloud about vault changes made on the server";
      after = [ "sba-nextcloud-mount.service" ];
      # A burst of saves (several remember() calls in a row) hit systemd's
      # default of 5 starts in 10 s; that failed the path unit below for good,
      # and changes then waited for the 15-minute timer.
      startLimitIntervalSec = 0;
      serviceConfig = {
        Type = "oneshot";
        User = "nextcloud";
      };
      script = "${occ} files:scan --path=${lib.escapeShellArg "/${cfg.nextcloudUser}/files${mountPoint}"}";
    };

    systemd.paths.sba-nextcloud-scan = {
      wantedBy = [ "multi-user.target" ];
      pathConfig.PathChanged = scanRequest;
      unitConfig.StartLimitIntervalSec = 0;
    };

    systemd.timers.sba-nextcloud-scan = {
      wantedBy = [ "timers.target" ];
      timerConfig.OnCalendar = "*:0/15";
    };
  };
}
