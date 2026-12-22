# Enhanced Fail2ban Security Module
# Provides comprehensive intrusion prevention by blocking suspicious IPs
# Features:
# - SSH brute force protection
# - Caddy server log monitoring
# - Multiple service monitoring
# - Custom filters and actions
# - Integration with system security hardening
# - Advanced logging and notification

{ config, lib, pkgs, ... }:

{
  options.modules.fail2ban = {
    enable = lib.mkEnableOption "Enhanced Fail2ban intrusion prevention";
    
    notificationEmail = lib.mkOption {
      type = lib.types.str;
      default = "";
      description = "Email address for security notifications";
    };
    
    # Bans reported on Telegram (modules.telegramAlerts' homelab-notify).
    enableTelegramNotifications = lib.mkOption {
      type = lib.types.bool;
      default = config.modules.telegramAlerts.enable or false;
      description = "Send a Telegram message for every ban.";
    };

    # Off: nothing on this host relays mail, and the jail config cannot read
    # the address from sops. Bans work either way.
    enableEmailNotifications = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Enable email notifications for security events";
    };
  };

  config = lib.mkIf config.modules.fail2ban.enable {
    # The "telegram" action used by the jails below: one message per ban.
    environment.etc."fail2ban/action.d/telegram.conf" =
      lib.mkIf config.modules.fail2ban.enableTelegramNotifications {
        text = ''
          [Definition]
          actionstart =
          actionstop =
          actioncheck =
          actionban = ${config.modules.telegramAlerts.package}/bin/homelab-notify "fail2ban <name>: banned <ip> after <failures> failures"
          actionunban =

          [Init]
          name = default
        '';
      };

    
    # Install required packages
    environment.systemPackages = with pkgs; [
      fail2ban
      mailutils
    ];
    
    services.fail2ban = {
      enable = true;
      
      # Global fail2ban configuration
      daemonSettings = {
        DEFAULT = {
          # Logging
          logtarget = "/var/log/fail2ban.log";
          loglevel = "INFO";
          syslogsocket = "auto";
          
          # Database
          dbfile = "/var/lib/fail2ban/fail2ban.sqlite3";
          dbpurgeage = "1d";
          
          # Communication
          socket = "/var/lib/fail2ban/fail2ban.sock";
          pidfile = "/var/lib/fail2ban/fail2ban.pid";
        };
      };
      
      # Enhanced jail configurations
      jails = {
        # SSH protection
        sshd = {
          settings = {
            enabled = true;
            port = "ssh";
            filter = "sshd";
            logpath = "/var/log/auth.log";
            maxretry = 3;
            findtime = 600;
            bantime = 3600;
            ignoreip = "127.0.0.1/8 ::1 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12";
            action = "iptables-multiport[name=SSH, port=\"ssh\", protocol=tcp]" + 
                     (lib.optionalString config.modules.fail2ban.enableEmailNotifications " sendmail-whois[name=SSH, dest=${config.modules.fail2ban.notificationEmail}]") +
                     (lib.optionalString config.modules.fail2ban.enableTelegramNotifications " telegram[name=SSH]");
          };
        };
        
        # Caddy/HTTP protection
        caddy-auth = {
          settings = {
            enabled = true;
            port = "http,https";
            filter = "caddy-auth";
            logpath = "/var/log/caddy/access.log";
            maxretry = 5;
            findtime = 3600;
            bantime = 86400;
            ignoreip = "127.0.0.1/8 ::1 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12";
            action = "iptables-multiport[name=caddy-auth, port=\"http,https\", protocol=tcp]" +
                     (lib.optionalString config.modules.fail2ban.enableEmailNotifications " sendmail-whois[name=caddy-auth, dest=${config.modules.fail2ban.notificationEmail}]") +
                     (lib.optionalString config.modules.fail2ban.enableTelegramNotifications " telegram[name=caddy-auth]");
          };
        };
        
        # Caddy 4xx errors
        caddy-4xx = {
          settings = {
            enabled = true;
            port = "http,https";
            filter = "caddy-4xx";
            logpath = "/var/log/caddy/access.log";
            maxretry = 10;
            findtime = 600;
            bantime = 3600;
            ignoreip = "127.0.0.1/8 ::1 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12";
            action = "iptables-multiport[name=caddy-4xx, port=\"http,https\", protocol=tcp]";
          };
        };
        
        # Nextcloud protection
        nextcloud = {
          settings = {
            enabled = true;
            port = "http,https";
            filter = "nextcloud";
            logpath = "/var/log/caddy/access.log";
            maxretry = 3;
            findtime = 600;
            bantime = 3600;
            ignoreip = "127.0.0.1/8 ::1 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12";
            action = "iptables-multiport[name=nextcloud, port=\"http,https\", protocol=tcp]" +
                     (lib.optionalString config.modules.fail2ban.enableEmailNotifications " sendmail-whois[name=nextcloud, dest=${config.modules.fail2ban.notificationEmail}]") +
                     (lib.optionalString config.modules.fail2ban.enableTelegramNotifications " telegram[name=nextcloud]");
          };
        };
        
        # Authentik protection
        authentik = {
          settings = {
            enabled = true;
            port = "http,https";
            filter = "authentik";
            logpath = "/var/log/caddy/access.log";
            maxretry = 5;
            findtime = 1800;
            bantime = 7200;
            ignoreip = "127.0.0.1/8 ::1 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12";
            action = "iptables-multiport[name=authentik, port=\"http,https\", protocol=tcp]" +
                     (lib.optionalString config.modules.fail2ban.enableEmailNotifications " sendmail-whois[name=authentik, dest=${config.modules.fail2ban.notificationEmail}]") +
                     (lib.optionalString config.modules.fail2ban.enableTelegramNotifications " telegram[name=authentik]");
          };
        };
        
        # Generic DoS protection
        http-dos = {
          settings = {
            enabled = true;
            port = "http,https";
            filter = "http-dos";
            logpath = "/var/log/caddy/access.log";
            maxretry = 50;
            findtime = 60;
            bantime = 600;
            ignoreip = "127.0.0.1/8 ::1 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12";
            action = "iptables-multiport[name=http-dos, port=\"http,https\", protocol=tcp]";
          };
        };
        
        # Kernel log monitoring
        kernel = {
          settings = {
            enabled = true;
            filter = "kernel";
            logpath = "/var/log/kern.log";
            maxretry = 1;
            findtime = 86400;
            bantime = 86400;
            action = "iptables-allports[name=kernel]" +
                     (lib.optionalString config.modules.fail2ban.enableEmailNotifications " sendmail-whois[name=kernel, dest=${config.modules.fail2ban.notificationEmail}]") +
                     (lib.optionalString config.modules.fail2ban.enableTelegramNotifications " telegram[name=kernel]");
          };
        };
        
        # System log monitoring
        pam-generic = {
          settings = {
            enabled = true;
            filter = "pam-generic";
            logpath = "/var/log/auth.log";
            maxretry = 3;
            findtime = 600;
            bantime = 3600;
            action = "iptables-allports[name=pam-generic]" +
                     (lib.optionalString config.modules.fail2ban.enableEmailNotifications " sendmail-whois[name=pam-generic, dest=${config.modules.fail2ban.notificationEmail}]") +
                     (lib.optionalString config.modules.fail2ban.enableTelegramNotifications " telegram[name=pam-generic]");
          };
        };
      };
    };
    
    # Custom filters
    environment.etc = {
      "fail2ban/filter.d/caddy-auth.conf".text = ''
        [Definition]
        failregex = ^<HOST> - .* "(GET|POST|HEAD).*" 401 .*$
                   ^<HOST> - .* "(GET|POST|HEAD).*" 403 .*$
        ignoreregex =
      '';
      
      "fail2ban/filter.d/caddy-4xx.conf".text = ''
        [Definition]
        failregex = ^<HOST> - .* "(GET|POST|HEAD).*" 4\d\d .*$
        ignoreregex = ^<HOST> - .* "(GET|POST|HEAD).*(\.css|\.js|\.png|\.jpg|\.jpeg|\.gif|\.ico|\.svg|\.woff|\.woff2|\.ttf|\.eot)" 404 .*$
      '';
      
      "fail2ban/filter.d/nextcloud.conf".text = ''
        [Definition]
        failregex = ^<HOST> - .* "(GET|POST|PUT|DELETE).*/index\.php.*" 401 .*$
                   ^<HOST> - .* "(GET|POST|PUT|DELETE).*/remote\.php.*" 401 .*$
                   ^<HOST> - .* "(GET|POST|PUT|DELETE).*/login.*" 401 .*$
        ignoreregex =
      '';
      
      "fail2ban/filter.d/authentik.conf".text = ''
        [Definition]
        failregex = ^<HOST> - .* "(GET|POST).*/auth/.*" 401 .*$
                   ^<HOST> - .* "(GET|POST).*/if/flow/.*" 401 .*$
                   ^<HOST> - .* "(GET|POST).*/api/v3/.*" 401 .*$
        ignoreregex =
      '';
      
      "fail2ban/filter.d/http-dos.conf".text = ''
        [Definition]
        failregex = ^<HOST> - .* "(GET|POST|HEAD).*" \d\d\d .*$
        ignoreregex =
      '';
      
      "fail2ban/filter.d/kernel.conf".text = ''
        [Definition]
        failregex = .* attack.* <HOST>.*
                   .* invalid.* <HOST>.*
                   .* exploit.* <HOST>.*
        ignoreregex =
      '';
    };
    
    # Systemd service enhancements
    systemd.services.fail2ban = {
      serviceConfig = {
        # Security hardening
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        NoNewPrivileges = true;
        
        # Resource limits
        LimitNOFILE = 65536;
        
        # Restart policy
        Restart = "on-failure";
        RestartSec = "5s";
        
        # Permissions
        StateDirectory = "fail2ban";
        StateDirectoryMode = lib.mkDefault "0755";
        LogsDirectory = "fail2ban";
        LogsDirectoryMode = lib.mkDefault "0755";
      };
      
      # Auto restart on configuration changes
      restartTriggers = [
        config.environment.etc."fail2ban/filter.d/caddy-auth.conf".source
        config.environment.etc."fail2ban/filter.d/caddy-4xx.conf".source
        config.environment.etc."fail2ban/filter.d/nextcloud.conf".source
        config.environment.etc."fail2ban/filter.d/authentik.conf".source
        config.environment.etc."fail2ban/filter.d/http-dos.conf".source
        config.environment.etc."fail2ban/filter.d/kernel.conf".source
      ];
    };
    
    # Log rotation for fail2ban logs
    services.logrotate.settings.fail2ban = {
      files = "/var/log/fail2ban.log";
      frequency = "daily";
      rotate = 30;
      compress = true;
      delaycompress = true;
      missingok = true;
      notifempty = true;
      create = "640 root root";
      postrotate = "systemctl reload fail2ban";
    };
    
    # Monitoring script for fail2ban status
    environment.etc."fail2ban/scripts/status.sh" = {
      text = ''
        #!/bin/bash
        # Fail2ban status monitoring script
        
        echo "=== Fail2ban Status Report ==="
        echo "Generated: $(date)"
        echo
        
        echo "=== Service Status ==="
        systemctl is-active fail2ban
        echo
        
        echo "=== Active Jails ==="
        fail2ban-client status
        echo
        
        echo "=== Currently Banned IPs ==="
        for jail in $(fail2ban-client status | grep "Jail list" | cut -d: -f2 | tr ',' '\n' | tr -d ' '); do
          echo "Jail: $jail"
          fail2ban-client status "$jail" | grep "Banned IP list"
          echo
        done
        
        echo "=== Recent Bans (last 24 hours) ==="
        journalctl -u fail2ban --since "24 hours ago" | grep "Ban"
        echo
        
        echo "=== Database Statistics ==="
        sqlite3 /var/lib/fail2ban/fail2ban.sqlite3 "SELECT jail, COUNT(*) as bans FROM bans WHERE timeofban > unixepoch('now', '-7 days') GROUP BY jail ORDER BY bans DESC;"
      '';
      mode = "0755";
    };
    
    # Create a systemd timer for regular status reports
    systemd.services.fail2ban-status = {
      description = "Fail2ban Status Report";
      path = [ config.services.fail2ban.package pkgs.sqlite ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.bash}/bin/bash /etc/fail2ban/scripts/status.sh";
        User = "root";
      };
    };
    
    systemd.timers.fail2ban-status = {
      description = "Run Fail2ban Status Report";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "daily";
        Persistent = true;
        RandomizedDelaySec = "1h";
      };
    };
  };
}