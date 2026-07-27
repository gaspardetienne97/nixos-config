{
  config,
  lib,
  pkgs,
  ...
}:

{
  config = {

    # Add ssh-to-age for SOPS key conversion
    environment.systemPackages = with pkgs; [
      ssh-to-age
    ];

    # Secrets management with sops-nix
    # This will add secrets.yml to the nix store
    # You can avoid this by adding a string to the full path instead, i.e.
    # sops.defaultSopsFile = "/root/.sops/secrets/secrets.yaml";
    sops.defaultSopsFile = ../../secrets/secrets.yaml;
    sops.defaultSopsFormat = "yaml";
    # This will automatically import SSH keys as age keys
    sops.age.sshKeyPaths = [ "/etc/ssh/ssh_host_ed25519_key" ];
    # This is using an age key that is expected to already be in the filesystem
    sops.age.keyFile = "/home/gaspard/.config/sops/age/keys.txt";
    # This will generate a new key if the key specified above does not exist
    sops.age.generateKey = true;

    sops.secrets = {
      "nextcloud/admin_pass" = lib.mkIf config.modules.nextcloud.enable {
        owner = "nextcloud";
        group = "nextcloud";
      };
      "cloudflare/api_token" = lib.mkIf config.modules.caddy.enable {
        owner = "caddy";
        group = "caddy";
      };
      "cloudflare/creds.json" = lib.mkIf config.modules.cloudflared.enable {
        owner = "cloudflared";
        group = "cloudflared";
      };

      firefly_key_file = lib.mkIf config.modules.firefly.enable {
        owner = "firefly-iii";
      };
      "nixarr_wg_conf" = lib.mkIf config.modules.nixarr.enable {
        owner = "root";
        group = "root";
      };
      # "digitalcore_api_key" — uncomment after adding the key to secrets.yaml
      # "digitalcore_api_key" = lib.mkIf config.modules.nixarr.enable {
      #   owner = "prowlarr";
      #   group = "prowlarr";
      # };

      # Monitoring secrets
      "grafana/admin_password" = lib.mkIf config.modules.monitoring.enable {
        owner = "grafana";
        group = "grafana";
      };
      "grafana/secret_key" = lib.mkIf config.modules.monitoring.enable {
        owner = "grafana";
        group = "grafana";
      };
      "grafana/oauth_client_id" = lib.mkIf config.modules.monitoring.enable {
        owner = "grafana";
        group = "grafana";
      };
      "grafana/oauth_client_secret" = lib.mkIf config.modules.monitoring.enable {
        owner = "grafana";
        group = "grafana";
      };

      # Authentik secrets (environment file with SECRET_KEY and trusted proxy config)
      "authentik_env" = lib.mkIf config.modules.authentik.enable { };

      # Backup secrets
      "backup/restic_password" = lib.mkIf config.modules.backup.enable {
        owner = "backup-verify";
        group = "backup-verify";
        mode = "0400";
      };

    };
  };
}
