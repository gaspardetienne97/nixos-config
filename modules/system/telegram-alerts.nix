# Homelab alerts on Telegram, through the Second Brain Assistant's bot, into
# my chat with it. Replaces email alerts: nothing on this host relays mail.
# The bot token and chat ID are their own sops keys (alerts/*), root-only.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.telegramAlerts;
  token = config.sops.secrets."alerts/telegram_bot_token".path;
  chat = config.sops.secrets."alerts/telegram_chat_id".path;

  # homelab-notify <message>: root only (reads the secrets). The token goes
  # to curl on stdin, never on a command line.
  notify = pkgs.writeShellApplication {
    name = "homelab-notify";
    runtimeInputs = [
      pkgs.curl
      pkgs.coreutils
    ];
    text = ''
      msg="$*"
      if [ -z "$msg" ]; then
        echo "usage: homelab-notify <message>" >&2
        exit 2
      fi
      printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$(cat ${token})" |
        curl -fsS --max-time 20 -o /dev/null -K - \
          --data-urlencode "chat_id=$(cat ${chat})" \
          --data-urlencode "text=🖥️ homelab: $msg" \
          --data-urlencode "disable_web_page_preview=true"
    '';
  };
in
{
  options.modules.telegramAlerts = {
    enable = lib.mkEnableOption "homelab alerts on Telegram";
    package = lib.mkOption {
      type = lib.types.package;
      readOnly = true;
      default = notify;
      description = "The homelab-notify command.";
    };
    watchUnits = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "restic-backups-homelab-local" ];
      description = "Services whose failure sends a Telegram message (OnFailure).";
    };
  };

  config = lib.mkIf cfg.enable {
    sops.secrets."alerts/telegram_bot_token" = { };
    sops.secrets."alerts/telegram_chat_id" = { };

    environment.systemPackages = [ notify ];

    systemd.services =
      lib.genAttrs cfg.watchUnits (_: {
        unitConfig.OnFailure = [ "notify-failure@%n.service" ];
      })
      // {
        # One instance per failed unit: "notify-failure@<unit>.service".
        "notify-failure@" = {
          description = "Telegram alert: %i failed";
          # A service that is running again a minute later was restarted (a
          # deploy stops Hermes with exit 1, then starts it): no alert. A
          # failed oneshot, or a crash loop that gave up, is still down.
          scriptArgs = "%i";
          path = [
            config.systemd.package
            pkgs.findutils
          ];
          # One message per problem, then a reminder every 6 hours while it goes
          # on: a crash loop comes here every minute. It is a new problem if the
          # unit ran for 5 minutes before failing, or last failed over 15 ago.
          script = ''
            unit=$1
            failed=$STATE_DIRECTORY/$unit.failed # touched at every failure
            alerted=$STATE_DIRECTORY/$unit.alerted # touched when a message went out
            recent() { [ -n "$(find "$1" -mmin "-$2" 2>/dev/null)" ]; }

            # Microseconds since boot; 0 for a oneshot, which is never "active".
            up=$(systemctl show -P ActiveEnterTimestampMonotonic "$unit")
            down=$(systemctl show -P ActiveExitTimestampMonotonic "$unit")
            if [ $((down - up)) -ge 300000000 ] || ! recent "$failed" 15; then
              rm -f "$alerted"
            fi
            touch "$failed"

            sleep 60
            if systemctl is-active --quiet "$unit"; then
              echo "$unit is running again; no alert"
              exit 0
            fi
            if recent "$alerted" 360; then
              echo "$unit is still failing; already reported"
              exit 0
            fi
            what=failed
            if [ -e "$alerted" ]; then what="is still failing"; fi
            ${notify}/bin/homelab-notify "$unit $what. Logs: journalctl -u $unit"
            touch "$alerted"
          '';
          serviceConfig.StateDirectory = "notify-failure";
          serviceConfig.Type = "oneshot";
        };
      };
  };
}
