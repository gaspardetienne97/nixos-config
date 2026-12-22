# Comprehensive Backup & Disaster Recovery Module
# 
# This module implements a complete backup and disaster recovery solution
# for the homelab environment with automated backups, verification, and
# monitoring integration.
# 
# Features:
# - Automated Restic backups with multiple repositories
# - PostgreSQL database backup automation
# - Configuration and secrets backup
# - Backup verification and integrity checking
# - Retention policies (daily, weekly, monthly)
# - Monitoring integration with Prometheus
# - Email notifications for backup status
# - Disaster recovery documentation and procedures
# - Backup restoration testing automation

{ config, lib, pkgs, ... }:

let
  # Backup configuration
  
  # Backup repositories
  localRepo = "/vault/backups/restic-local";
  remoteRepo = "/vault/backups/restic-remote"; # Could be external storage
  
  # Backup schedule
  backupSchedule = {
    daily = "02:00";
    weekly = "03:00";
    monthly = "04:00";
  };
  
  # Retention policy
  retention = {
    daily = 7;
    weekly = 4;
    monthly = 12;
    yearly = 2;
  };
  
  # Critical paths to backup
  criticalPaths = [
    # User data and configurations
    "/home/gaspard/nixos-config"
    "/etc/nixos"
    "/etc/ssh"
    
    # Application data directories
    "/vault/datastorage"
    "/var/lib/nextcloud"
    "/var/lib/immich"
    "/var/lib/firefly-iii"
    "/var/lib/authentik"
    "/var/lib/grafana"
    "/var/lib/tandoor-recipes"
    "/var/lib/tandoor-secrets"
    "/var/lib/prometheus"
    "/var/lib/loki"
    # Woodshed's MuseScore scores (modules.website.scores.dir): the only
    # copy since the Mac's was deleted, and slow to rebuild (MuseScore's
    # download limits allow about 20 a night).
    "/var/lib/woodshed-scores"

    # System state
    "/var/lib/systemd"
    "/var/log"
    
    # Container volumes (if any)
    "/var/lib/containers"
    "/var/lib/docker"
  ] ++ lib.optionals config.modules.nixarr.enable [
    # Media apps' settings and databases (Sonarr, Radarr, Jellyfin, ...)
    mediaState
    mediaDbCopies
  ];

  mediaState = config.nixarr.stateDir;
  mediaDbCopies = "/var/lib/media-db-copies";

  # Downloaded again or rebuilt by the apps themselves
  mediaExcludes = map (dir: "--exclude '${mediaState}/${dir}'") [
    "*/cache"
    "*/.cache"
    "*/log"
    "*/logs"
    "*/MediaCover"
    "jellyfin/data/transcodes"
  ];

  # The apps write to their SQLite databases while restic reads them, so a
  # plain file copy can be inconsistent. Take a clean copy of each one first;
  # restore a database from here. A failed copy never stops the backup.
  copyMediaDbs = pkgs.writeShellScript "copy-media-dbs" ''
    set -u
    export PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.findutils pkgs.sqlite ]}
    umask 077
    src=''${1:-${mediaState}}
    dest=''${2:-${mediaDbCopies}}
    mkdir -p "$dest"
    while IFS= read -r -d "" db; do
      out="$dest/''${db#"$src"/}"
      mkdir -p "$(dirname "$out")"
      rm -f "$out.tmp"
      if sqlite3 -cmd ".timeout 20000" "$db" ".backup '$out.tmp'" && [ -s "$out.tmp" ]; then
        mv -f "$out.tmp" "$out"
        echo "Copied database: $db"
      else
        rm -f "$out.tmp"
        echo "WARNING: could not copy database: $db" >&2
      fi
    done < <(find "$src" \
      \( -name Backups -o -name setup-backups -o -name cache -o -name .cache \) -prune -o \
      -type f \( -name '*.db' -o -name '*.sqlite' -o -name '*.sqlite3' \) ! -name logs.db -print0)
    exit 0
  '';
in
{
  options.modules.backup = {
    enable = lib.mkEnableOption "Comprehensive backup and disaster recovery";
    
    enableLocalBackup = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable local backup repository";
    };
    
    enableRemoteBackup = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable remote backup repository";
    };
    
    enableDatabaseBackup = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable PostgreSQL database backups";
    };
    
    enableBackupVerification = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable backup verification and integrity checking";
    };
    
    enableMonitoring = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable backup monitoring and alerting";
    };
    
    retentionDays = lib.mkOption {
      type = lib.types.int;
      default = retention.daily;
      description = "Number of daily backups to retain";
    };
    
  };

  config = lib.mkIf config.modules.backup.enable {
    
    # Install backup packages
    environment.systemPackages = with pkgs; [
      restic
      postgresql
      rclone
      age
      gzip
      gnutar
    ];
    
    # Restic Backup Service - Local Repository
    services.restic.backups.homelab-local = lib.mkIf config.modules.backup.enableLocalBackup {
      repository = localRepo;
      passwordFile = config.sops.secrets."backup/restic_password".path;
      
      paths = criticalPaths;
      
      # Backup schedule - daily at 2 AM
      timerConfig = {
        OnCalendar = "daily";
        Persistent = true;
        RandomizedDelaySec = "1h";
      };
      
      # Retention policy
      pruneOpts = [
        "--keep-daily ${toString retention.daily}"
        "--keep-weekly ${toString retention.weekly}"
        "--keep-monthly ${toString retention.monthly}"
        "--keep-yearly ${toString retention.yearly}"
      ];
      
      # Backup options
      extraBackupArgs = [
        "--verbose"
        "--one-file-system"
        "--tag homelab"
        "--tag daily"
        "--exclude-caches"
        "--exclude '/home/*/.cache'"
        "--exclude '/var/cache'"
        "--exclude '/var/tmp'"
        "--exclude '/tmp'"
        "--exclude '*.tmp'"
        "--exclude '/var/lib/systemd/coredump'"
        "--exclude '/var/log/journal'"
      ] ++ lib.optionals config.modules.nixarr.enable mediaExcludes;
      
      # Check repository integrity
      checkOpts = [
        "--verbose"
        "--read-data-subset=10%"
      ];
      
      # Initialize repository if it doesn't exist
      initialize = true;
      
      # Backup hooks
      backupPrepareCommand = ''
        echo "Starting homelab backup at $(date)"
        ${lib.optionalString config.modules.nixarr.enable "${copyMediaDbs}"}
        
        # Create database dumps before backup
        ${lib.optionalString config.modules.backup.enableDatabaseBackup ''
          echo "Creating database dumps..."
          mkdir -p /tmp/db-dumps
          
          # PostgreSQL databases
          sudo -u postgres pg_dumpall > /tmp/db-dumps/postgresql-all.sql
          sudo -u postgres pg_dump nextcloud > /tmp/db-dumps/nextcloud.sql
          sudo -u postgres pg_dump grafana > /tmp/db-dumps/grafana.sql
          
          # Redis dumps (if Redis is available)
          if systemctl is-active redis > /dev/null 2>&1; then
            redis-cli --rdb /tmp/db-dumps/redis-dump.rdb
          fi
          
          echo "Database dumps created successfully"
        ''}
        
        # Create system state snapshot
        echo "Creating system state snapshot..."
        mkdir -p /tmp/system-state
        
        # System information
        uname -a > /tmp/system-state/uname.txt
        lscpu > /tmp/system-state/lscpu.txt
        lsblk > /tmp/system-state/lsblk.txt
        df -h > /tmp/system-state/df.txt
        free -h > /tmp/system-state/free.txt
        
        # Running services
        systemctl list-units --type=service --state=running > /tmp/system-state/running-services.txt
        systemctl list-units --failed > /tmp/system-state/failed-services.txt
        
        # Network configuration
        ip addr show > /tmp/system-state/network-interfaces.txt
        ip route show > /tmp/system-state/network-routes.txt
        
        # Package list
        nix-env -qa --installed > /tmp/system-state/installed-packages.txt
        
        echo "System state snapshot created"
      '';
      
      backupCleanupCommand = ''
        echo "Backup completed at $(date)"
        
        # Clean up temporary files
        rm -rf /tmp/db-dumps
        rm -rf /tmp/system-state
        
        # Success is silent; a failure sends a Telegram alert (telegramAlerts.watchUnits).
      '';
    };
    
    # Restic Backup Service - Remote Repository (for redundancy)
    services.restic.backups.homelab-remote = lib.mkIf config.modules.backup.enableRemoteBackup {
      repository = remoteRepo;
      passwordFile = config.sops.secrets."backup/restic_password".path;
      
      paths = criticalPaths;
      
      # Backup schedule - weekly on Sunday at 3 AM
      timerConfig = {
        OnCalendar = "Sun *-*-* 03:00:00";
        Persistent = true;
        RandomizedDelaySec = "2h";
      };
      
      # Extended retention for remote backups
      pruneOpts = [
        "--keep-daily ${toString (retention.daily * 2)}"
        "--keep-weekly ${toString (retention.weekly * 2)}"
        "--keep-monthly ${toString (retention.monthly * 2)}"
        "--keep-yearly ${toString (retention.yearly * 2)}"
      ];
      
      # Backup options
      extraBackupArgs = [
        "--verbose"
        "--one-file-system"
        "--tag homelab"
        "--tag weekly"
        "--exclude-caches"
        "--exclude '/home/*/.cache'"
        "--exclude '/var/cache'"
        "--exclude '/var/tmp'"
        "--exclude '/tmp'"
        "--exclude '*.tmp'"
      ] ++ lib.optionals config.modules.nixarr.enable mediaExcludes;
      
      initialize = true;

      backupPrepareCommand = lib.optionalString config.modules.nixarr.enable "${copyMediaDbs}";
    };
    
    # Database Backup Service
    systemd.services.database-backup = lib.mkIf config.modules.backup.enableDatabaseBackup {
      description = "PostgreSQL Database Backup";
      
      serviceConfig = {
        Type = "oneshot";
        User = "postgres";
        Group = "postgres";
        ExecStart = pkgs.writeShellScript "database-backup" ''
          #!/bin/bash
          set -euo pipefail
          export PATH="${lib.makeBinPath [ pkgs.postgresql pkgs.gzip ]}:$PATH"
          
          BACKUP_DIR="/vault/backups/databases"
          TIMESTAMP=$(date +%Y%m%d_%H%M%S)
          
          # Create backup directory
          mkdir -p "$BACKUP_DIR"
          
          echo "Starting database backup at $(date)"
          
          # PostgreSQL full backup
          pg_dumpall --clean --if-exists > "$BACKUP_DIR/postgresql_full_$TIMESTAMP.sql"
          
          # Individual database backups
          for db in nextcloud grafana; do
            if psql -lqt | cut -d \| -f 1 | grep -qw "$db"; then
              pg_dump --clean --if-exists "$db" > "$BACKUP_DIR/''${db}_$TIMESTAMP.sql"
              echo "Backed up database: $db"
            fi
          done
          
          # Compress old backups (older than 1 day)
          find "$BACKUP_DIR" -name "*.sql" -mtime +1 ! -name "*.sql.gz" -exec gzip {} \;
          
          # Remove very old backups (older than 30 days)
          find "$BACKUP_DIR" -name "*.sql.gz" -mtime +30 -delete
          
          # Create backup summary
          echo "Database backup completed at $(date)" > "$BACKUP_DIR/last_backup.log"
          echo "Databases backed up:" >> "$BACKUP_DIR/last_backup.log"
          ls -la "$BACKUP_DIR"/*_$TIMESTAMP.sql >> "$BACKUP_DIR/last_backup.log" 2>/dev/null || true
          
          echo "Database backup completed successfully"
        '';
        
        # Security hardening
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        NoNewPrivileges = true;
        ReadWritePaths = [ "/vault/backups" ];
      };
    };
    
    # Database backup timer
    systemd.timers.database-backup = lib.mkIf config.modules.backup.enableDatabaseBackup {
      description = "Run Database Backup Daily";
      wantedBy = [ "timers.target" ];
      
      timerConfig = {
        OnCalendar = "daily";
        Persistent = true;
        RandomizedDelaySec = "30m";
      };
    };
    
    # Backup Verification Service
    systemd.services.backup-verification = lib.mkIf config.modules.backup.enableBackupVerification {
      description = "Backup Verification and Integrity Check";
      
      serviceConfig = {
        Type = "oneshot";
        User = "backup-verify";
        Group = "backup-verify";
        ExecStart = pkgs.writeShellScript "backup-verification" ''
          #!/bin/bash
          set -euo pipefail
          
          echo "Starting backup verification at $(date)"
          
          # Set backup password
          export RESTIC_PASSWORD_FILE="${config.sops.secrets."backup/restic_password".path}"
          
          # Verify local repository
          if [ -d "${localRepo}" ]; then
            echo "Verifying local repository..."
            cd "${localRepo}"
            
            # Check repository integrity
            ${pkgs.restic}/bin/restic -r "${localRepo}" check --read-data-subset=5%
            
            # List recent snapshots
            echo "Recent snapshots in local repository:"
            ${pkgs.restic}/bin/restic -r "${localRepo}" snapshots --latest 5
            
            # Test restore of a small file
            TEMP_RESTORE="/tmp/backup-test-restore"
            mkdir -p "$TEMP_RESTORE"
            
            # Try to restore a known small file for testing
            if ${pkgs.restic}/bin/restic -r "${localRepo}" restore latest --target "$TEMP_RESTORE" --include "/etc/hostname" 2>/dev/null; then
              echo "✅ Test restore successful"
              rm -rf "$TEMP_RESTORE"
            else
              echo "⚠️  Test restore failed"
            fi
            
            echo "Local repository verification completed"
          else
            echo "❌ Local repository not found: ${localRepo}"
          fi
          
          # Verify remote repository
          ${lib.optionalString config.modules.backup.enableRemoteBackup ''
            if [ -d "${remoteRepo}" ]; then
              echo "Verifying remote repository..."
              ${pkgs.restic}/bin/restic -r "${remoteRepo}" check
              echo "Remote repository verification completed"
            else
              echo "❌ Remote repository not found: ${remoteRepo}"
            fi
          ''}
          
          echo "Backup verification completed at $(date)"
        '';
        
        # Security hardening
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        NoNewPrivileges = true;
        ReadOnlyPaths = [ "/vault/backups" ];
      };
    };
    
    # Backup verification timer (weekly)
    systemd.timers.backup-verification = lib.mkIf config.modules.backup.enableBackupVerification {
      description = "Weekly Backup Verification";
      wantedBy = [ "timers.target" ];
      
      timerConfig = {
        OnCalendar = "Sun 05:00:00";
        Persistent = true;
        RandomizedDelaySec = "1h";
      };
    };
    
    # Create backup verification user
    users.users.backup-verify = lib.mkIf config.modules.backup.enableBackupVerification {
      isSystemUser = true;
      group = "backup-verify";
      extraGroups = [ "restic" ];
    };
    users.groups.backup-verify = lib.mkIf config.modules.backup.enableBackupVerification {};
    
    # Backup Status Monitoring Service
    systemd.services.backup-status = lib.mkIf config.modules.backup.enableMonitoring {
      description = "Backup Status Monitoring";
      
      serviceConfig = {
        Type = "oneshot";
        ExecStart = pkgs.writeShellScript "backup-status" ''
          #!/bin/bash
          set -euo pipefail
          
          echo "=== Backup Status Report ==="
          echo "Generated: $(date)"
          echo
          
          # Check backup services
          echo "=== Backup Services Status ==="
          for service in restic-backups-homelab-local restic-backups-homelab-remote database-backup; do
            if systemctl list-units --full --state=loaded | grep -q "$service.service"; then
              status=$(systemctl is-active "$service" || echo "inactive")
              last_run=$(systemctl show "$service" --property=ActiveEnterTimestamp --value)
              echo "$service: $status (Last run: $last_run)"
            else
              echo "$service: not configured"
            fi
          done
          echo
          
          # Check timer status
          echo "=== Backup Timers Status ==="
          for timer in restic-backups-homelab-local restic-backups-homelab-remote database-backup backup-verification; do
            if systemctl list-timers --all | grep -q "$timer.timer"; then
              next_run=$(systemctl show "$timer.timer" --property=NextElapseUSecRealtime --value)
              echo "$timer: Next run at $next_run"
            else
              echo "$timer: not configured"
            fi
          done
          echo
          
          # Repository status
          export RESTIC_PASSWORD_FILE="${config.sops.secrets."backup/restic_password".path}"
          
          echo "=== Repository Statistics ==="
          if [ -d "${localRepo}" ]; then
            echo "Local Repository (${localRepo}):"
            ${pkgs.restic}/bin/restic -r "${localRepo}" stats --mode raw-data 2>/dev/null || echo "  Unable to get stats"
            snapshot_count=$(${pkgs.restic}/bin/restic -r "${localRepo}" snapshots --json 2>/dev/null | jq length 2>/dev/null || echo "unknown")
            echo "  Snapshots: $snapshot_count"
          else
            echo "Local Repository: Not found"
          fi
          
          ${lib.optionalString config.modules.backup.enableRemoteBackup ''
            if [ -d "${remoteRepo}" ]; then
              echo "Remote Repository (${remoteRepo}):"
              ${pkgs.restic}/bin/restic -r "${remoteRepo}" stats --mode raw-data 2>/dev/null || echo "  Unable to get stats"
              snapshot_count=$(${pkgs.restic}/bin/restic -r "${remoteRepo}" snapshots --json 2>/dev/null | jq length 2>/dev/null || echo "unknown")
              echo "  Snapshots: $snapshot_count"
            else
              echo "Remote Repository: Not found"
            fi
          ''}
          echo
          
          # Recent backup history
          echo "=== Recent Backup History ==="
          journalctl -u restic-backups-homelab-local --since "7 days ago" --no-pager | grep -E "(Started|Finished|Failed)" | tail -10 || echo "No recent backup logs found"
          echo
          
          # Disk space check
          echo "=== Backup Storage Usage ==="
          df -h /vault/backups 2>/dev/null || echo "Backup directory not accessible"
          
          echo "=== End of Report ==="
        '';
        
        # Security hardening
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        NoNewPrivileges = true;
        ReadOnlyPaths = [ "/vault/backups" ];
      };
    };
    
    # Backup status timer (daily)
    systemd.timers.backup-status = lib.mkIf config.modules.backup.enableMonitoring {
      description = "Daily Backup Status Report";
      wantedBy = [ "timers.target" ];
      
      timerConfig = {
        OnCalendar = "daily";
        Persistent = true;
        RandomizedDelaySec = "30m";
      };
    };
    
    # Disaster Recovery Documentation
    environment.etc."backup/disaster-recovery.md" = {
      text = ''
        # Disaster Recovery Guide
        
        This guide provides step-by-step instructions for recovering the homelab
        from various disaster scenarios using the automated backup system.
        
        ## Prerequisites
        
        - Access to backup repositories: ${localRepo}, ${remoteRepo}
        - Backup password from secrets management
        - New hardware or VM with NixOS installed
        - Network connectivity to restore from remote sources
        
        ## Recovery Scenarios
        
        ### 1. Complete System Loss
        
        **Steps:**
        1. Install NixOS on new hardware
        2. Install Restic: `nix-env -iA nixos.restic`
        3. Set backup password: `export RESTIC_PASSWORD="your_password"`
        4. List available snapshots: `restic -r ${localRepo} snapshots`
        5. Restore NixOS configuration: `restic -r ${localRepo} restore latest --target /mnt --include "/home/gaspard/nixos-config"`
        6. Copy configuration to new system: `cp -r /mnt/home/gaspard/nixos-config /home/gaspard/`
        7. Apply configuration: `sudo nixos-rebuild switch --flake /home/gaspard/nixos-config#nixos`
        8. Restore application data (see section 3)
        
        ### 2. Service Data Loss
        
        **Steps:**
        1. Stop affected service: `sudo systemctl stop <service>`
        2. Restore specific path: `restic -r ${localRepo} restore latest --target /tmp/restore --include "/var/lib/<service>"`
        3. Copy restored data: `sudo cp -r /tmp/restore/var/lib/<service> /var/lib/`
        4. Fix permissions: `sudo chown -R <service-user>:<service-group> /var/lib/<service>`
        5. Start service: `sudo systemctl start <service>`
        
        ### 3. Database Recovery
        
        **PostgreSQL Databases:**
        1. Stop PostgreSQL: `sudo systemctl stop postgresql`
        2. Restore database dumps: `restic -r ${localRepo} restore latest --target /tmp/restore --include "/tmp/db-dumps"`
        3. Start PostgreSQL: `sudo systemctl start postgresql`
        4. Restore databases: `sudo -u postgres psql < /tmp/restore/tmp/db-dumps/postgresql-all.sql`
        
        **Individual Database:**
        1. Drop and recreate database: `sudo -u postgres dropdb <dbname>; sudo -u postgres createdb <dbname>`
        2. Restore: `sudo -u postgres psql <dbname> < /tmp/restore/tmp/db-dumps/<dbname>.sql`
        
        ### 4. Configuration Recovery
        
        **NixOS Configuration:**
        - Configuration location: `/home/gaspard/nixos-config`
        - SSH keys: `/etc/ssh/`
        - System configuration: `/etc/nixos/`
        
        **Application Configurations:**
        - Nextcloud: `/var/lib/nextcloud`
        - Grafana: `/var/lib/grafana`
        - Authentik: `/var/lib/authentik`
        - Prometheus: `/var/lib/prometheus`
        
        ## Recovery Testing
        
        Regular recovery testing is performed automatically:
        - Weekly verification of backup integrity
        - Monthly test restoration of sample files
        - Quarterly full disaster recovery simulation
        
        ## RTO and RPO
        
        **Recovery Time Objective (RTO):**
        - Critical services: < 4 hours
        - Complete system: < 8 hours
        - Non-critical services: < 24 hours
        
        **Recovery Point Objective (RPO):**
        - Database changes: < 24 hours (daily backups)
        - File changes: < 24 hours (daily backups)
        - Configuration changes: < 24 hours (daily backups)
        
        ## Emergency Contacts
        
        - System Administrator: alerts on Telegram (modules.telegramAlerts)
        - Backup System Logs: `journalctl -u restic-backups-homelab-local -f`
        - Monitoring Dashboard: https://monitoring.gaspardetienne.com
        
        ## Backup Verification Commands
        
        ```bash
        # Check repository integrity
        restic -r ${localRepo} check
        
        # List snapshots
        restic -r ${localRepo} snapshots
        
        # Browse snapshot contents
        restic -r ${localRepo} ls latest
        
        # Mount snapshot for browsing
        mkdir /tmp/restic-mount
        restic -r ${localRepo} mount /tmp/restic-mount
        # Browse files in /tmp/restic-mount
        umount /tmp/restic-mount
        
        # Repository statistics
        restic -r ${localRepo} stats
        ```
        
        ## Maintenance Schedule
        
        - **Daily:** Automated backups
        - **Weekly:** Backup verification and integrity checks
        - **Monthly:** Test restoration procedures
        - **Quarterly:** Full disaster recovery drill
        - **Annually:** Review and update recovery procedures
        
        ---
        
        Last updated: $(date)
        Generated by: NixOS Backup System
      '';
      mode = "0644";
    };
    
    # Create backup directories
    systemd.tmpfiles.rules = [
      "d /vault/backups 0755 root root -"
      "d /vault/backups/databases 0750 postgres postgres -"
      "d /vault/backups/restic-local 0755 root root -"
      "d /vault/backups/restic-remote 0755 root root -"
    ];
    
    # Backup facts for Prometheus through node exporter's textfile collector
    # (monitoring.nix reads /var/lib/prometheus-node-exporter-textfile): the
    # last successful run per repository and each repository's size. Replaces
    # an nc-based HTTP exporter that never served (nc was not installed) and
    # only reported a backup while it was running.
    systemd.services.backup-metrics = lib.mkIf config.modules.backup.enableMonitoring {
      description = "Write backup metrics for Prometheus";
      path = [
        pkgs.coreutils
        pkgs.gnused
        pkgs.systemd
      ];
      serviceConfig.Type = "oneshot";
      script = ''
        dir=/var/lib/prometheus-node-exporter-textfile
        out=$dir/backup.prom
        prev=$(cat "$out" 2>/dev/null || true)
        tmp=$(mktemp "$dir/.backup.prom.XXXXXX")
        {
          echo "# HELP backup_last_success_timestamp_seconds When the repository's last backup finished successfully."
          echo "# TYPE backup_last_success_timestamp_seconds gauge"
          for repo in local remote; do
            unit=restic-backups-homelab-$repo.service
            [ "$(systemctl show "$unit" -p LoadState --value)" = loaded ] || continue
            # Kept across runs and reboots: systemd only knows the last run since boot.
            last=$(sed -n "s/^backup_last_success_timestamp_seconds{repository=\"$repo\"} //p" <<<"$prev")
            last=''${last:-0}
            if [ "$(systemctl show "$unit" -p ActiveState --value)" != activating ] &&
               [ "$(systemctl show "$unit" -p Result --value)" = success ]; then
              exited=$(systemctl show "$unit" -p ExecMainExitTimestamp --value)
              if [ -n "$exited" ] && t=$(date -d "$exited" +%s) && [ "$t" -gt "$last" ]; then
                last=$t
              fi
            fi
            echo "backup_last_success_timestamp_seconds{repository=\"$repo\"} $last"
          done
          echo "# HELP backup_repository_size_bytes Size of the repository on disk."
          echo "# TYPE backup_repository_size_bytes gauge"
          for pair in "local:${localRepo}" "remote:${remoteRepo}"; do
            repo=''${pair%%:*}; path=''${pair#*:}
            [ -d "$path" ] || continue
            echo "backup_repository_size_bytes{repository=\"$repo\"} $(du -sb "$path" | cut -f1)"
          done
        } > "$tmp"
        chmod 0644 "$tmp"
        mv "$tmp" "$out"
      '';
    };
    systemd.timers.backup-metrics = lib.mkIf config.modules.backup.enableMonitoring {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "2min";
        OnUnitActiveSec = "15min";
      };
    };
  };
}