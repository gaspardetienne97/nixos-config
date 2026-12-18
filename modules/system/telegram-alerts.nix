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
          path = [ config.systemd.package ];
          script = ''
            sleep 60
            if systemctl is-active --quiet "$1"; then
              echo "$1 is running again; no alert"
              exit 0
            fi
            ${notify}/bin/homelab-notify "$1 failed. Logs: journalctl -u $1"
          '';
          serviceConfig.Type = "oneshot";
        };
      };
  };
}
