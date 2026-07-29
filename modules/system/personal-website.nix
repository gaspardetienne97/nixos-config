{ config
, lib
, pkgs
, personal-website
, ...
}:

let
  # Get the built website from your flake
  website = personal-website.packages.${pkgs.stdenv.hostPlatform.system}.default;
in
{
  options.modules.website = {
    enable = lib.mkEnableOption "personal website service";
  };

  config = lib.mkIf config.modules.website.enable {
    # Create a systemd service to run your SvelteKit app
    systemd.services.personal-website = {
      description = "Personal Website (Node.js + SvelteKit)";
      after = [ "network.target" "postgresql.service" ];
      wants = [ "postgresql.service" ];
      wantedBy = [ "multi-user.target" ];

      environment = {
        # SvelteKit adapter-node configuration
        PORT = "3000";
        HOST = "0.0.0.0";
        ORIGIN = "https://gaspardetienne.com";

        # Application configuration
        NODE_ENV = "production";
        # Unix socket path avoids TCP auth rules and is simpler for local-only access
        DATABASE_URL = "postgresql:///personal-website?host=/run/postgresql";
        
        # Additional runtime environment variables
        BODY_SIZE_LIMIT = "5242880"; # 5MB limit
        XFF_DEPTH = "1"; # Trust first proxy for X-Forwarded-For
      };

      serviceConfig = {
        Type = "simple";
        User = "personal-website";
        Group = "personal-website";
        WorkingDirectory = "${website}/lib";
        
        # Run the SvelteKit app with Node.js
        ExecStart = "${website}/bin/personal-website";
        
        # Graceful shutdown
        KillSignal = "SIGTERM";
        TimeoutStopSec = 30;
        
        # Restart configuration
        Restart = "always";
        RestartSec = 10;

        # Security hardening
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        ReadWritePaths = [ "/var/lib/personal-website" ];
        
        # Resource limits
        MemoryMax = "512M";
        TasksMax = 50;
      };
    };

    # Create user for the service
    users.users.personal-website = {
      isSystemUser = true;
      group = "personal-website";
      home = "/var/lib/personal-website";
      createHome = true;
      description = "Personal Website service user";
    };

    users.groups.personal-website = {
      members = [ "personal-website" ];
    };


    # Set up PostgreSQL database — connection via Unix socket, no TCP auth rules needed
    services.postgresql = {
      enable = true;
      ensureDatabases = [ "personal-website" ];
      ensureUsers = [{
        name = "personal-website";
        ensureDBOwnership = true;
      }];
    };


  };
}
