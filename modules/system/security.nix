# Comprehensive Security Hardening Module for NixOS Homelab
#
# This module implements enterprise-grade security hardening for the homelab
# environment with comprehensive protections against common attack vectors.
#
# Features:
# - SSH hardening with key-only authentication
# - Kernel security parameters and sysctl hardening
# - Network security configuration
# - AppArmor mandatory access control
# - Comprehensive audit logging with auditd
# - Automatic security updates
# - USB device restrictions
# - Advanced firewall configuration
# - Intrusion detection and prevention
# - System resource limits and protection

{
  config,
  lib,
  pkgs,
  ...
}:

{
  options.modules.security = {
    enable = lib.mkEnableOption "Comprehensive security hardening";

    sshHardening = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable SSH hardening with key-only authentication";
    };

    auditLogging = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable comprehensive audit logging";
    };

    appArmorEnabled = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable AppArmor mandatory access control";
    };

    kernelHardening = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable kernel security hardening";
    };

    networkHardening = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable network security hardening";
    };

    usbRestrictions = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Enable USB device restrictions";
    };
  };

  config = lib.mkIf config.modules.security.enable {

    # SSH Hardening Configuration
    services.openssh = lib.mkIf config.modules.security.sshHardening {
      enable = true;
      settings = {
        # Disable password authentication - keys only
        PasswordAuthentication = false;
        PermitRootLogin = "prohibit-password";
        ChallengeResponseAuthentication = false;
        UsePAM = false;

        # Protocol and cipher hardening
        Protocol = 2;
        Ciphers = [
          "chacha20-poly1305@openssh.com"
          "aes256-gcm@openssh.com"
          "aes128-gcm@openssh.com"
          "aes256-ctr"
          "aes192-ctr"
          "aes128-ctr"
        ];

        # MAC algorithms
        Macs = [
          "hmac-sha2-256-etm@openssh.com"
          "hmac-sha2-512-etm@openssh.com"
          "hmac-sha2-256"
          "hmac-sha2-512"
        ];

        # Key exchange algorithms
        KexAlgorithms = [
          # Post-quantum hybrids first (OpenSSH 10 prefers mlkem; sntrup for
          # older clients), so recorded sessions resist "store now, decrypt
          # later". Classic curve25519 stays for clients without either.
          "mlkem768x25519-sha256"
          "sntrup761x25519-sha512@openssh.com"
          "curve25519-sha256"
          "curve25519-sha256@libssh.org"
          "diffie-hellman-group16-sha512"
          "diffie-hellman-group18-sha512"
          "diffie-hellman-group14-sha256"
        ];

        # Connection limits and timeouts
        MaxAuthTries = 3;
        MaxSessions = 2;
        MaxStartups = "10:30:60";
        LoginGraceTime = 30;
        ClientAliveInterval = 300;
        ClientAliveCountMax = 2;

        # Disable dangerous features
        AllowAgentForwarding = false;
        AllowTcpForwarding = false;
        GatewayPorts = "no";
        X11Forwarding = false;
        PermitTunnel = false;
        PermitUserEnvironment = false;

        # Logging
        LogLevel = "INFO";
        SyslogFacility = "AUTH";

        # Only allow specific users/groups
        AllowUsers = [ "gaspard" ];
        DenyUsers = [ "root" ];

        # Host-based authentication
        HostbasedAuthentication = false;
        IgnoreUserKnownHosts = true;
        IgnoreRhosts = true;

        # Banner and identification
        Banner = "/etc/ssh/banner";
        PrintLastLog = true;
        PrintMotd = false;

        # Use strong host keys only (configured via services.openssh.hostKeys)

        # Disable unused authentication methods
        # KerberosAuthentication / GSSAPIAuthentication omitted: nixpkgs OpenSSH
        # is now built without GSSAPI/Kerberos, so these options are invalid.
        PubkeyAuthentication = true;
      };

      # Generate only strong host keys
      hostKeys = [
        {
          path = "/etc/ssh/ssh_host_ed25519_key";
          type = "ed25519";
        }
        {
          path = "/etc/ssh/ssh_host_rsa_key";
          type = "rsa";
          bits = 4096;
        }
      ];

    };

    # Kernel Security Hardening
    boot.kernel.sysctl = lib.mkIf config.modules.security.kernelHardening {
      # Network security
      "net.ipv4.ip_forward" = lib.mkDefault 0;
      "net.ipv4.conf.all.rp_filter" = 1;
      "net.ipv4.conf.default.rp_filter" = 1;
      "net.ipv4.conf.all.accept_source_route" = 0;
      "net.ipv4.conf.default.accept_source_route" = 0;
      "net.ipv6.conf.all.accept_source_route" = 0;
      "net.ipv6.conf.default.accept_source_route" = 0;
      "net.ipv4.conf.all.accept_redirects" = 0;
      "net.ipv4.conf.default.accept_redirects" = 0;
      "net.ipv6.conf.all.accept_redirects" = 0;
      "net.ipv6.conf.default.accept_redirects" = 0;
      "net.ipv4.conf.all.secure_redirects" = 0;
      "net.ipv4.conf.default.secure_redirects" = 0;
      "net.ipv4.conf.all.send_redirects" = 0;
      "net.ipv4.conf.default.send_redirects" = 0;
      "net.ipv4.icmp_echo_ignore_broadcasts" = 1;
      "net.ipv4.icmp_ignore_bogus_error_responses" = 1;
      "net.ipv4.tcp_syncookies" = 1;
      "net.ipv4.conf.all.log_martians" = 1;
      "net.ipv4.conf.default.log_martians" = 1;

      # IPv6 security
      "net.ipv6.conf.all.disable_ipv6" = 0;
      "net.ipv6.conf.default.disable_ipv6" = 0;
      "net.ipv6.conf.all.accept_ra" = 0;
      "net.ipv6.conf.default.accept_ra" = 0;
      "net.ipv6.conf.all.accept_ra_defrtr" = 0;
      "net.ipv6.conf.default.accept_ra_defrtr" = 0;
      "net.ipv6.conf.all.accept_ra_pinfo" = 0;
      "net.ipv6.conf.default.accept_ra_pinfo" = 0;
      "net.ipv6.conf.all.autoconf" = 0;
      "net.ipv6.conf.default.autoconf" = 0;
      "net.ipv6.conf.all.dad_transmits" = 0;
      "net.ipv6.conf.default.dad_transmits" = 0;
      "net.ipv6.conf.all.max_addresses" = 1;
      "net.ipv6.conf.default.max_addresses" = 1;

      # Kernel security
      "kernel.dmesg_restrict" = 1;
      "kernel.kptr_restrict" = 2;
      "kernel.kexec_load_disabled" = 1;
      "kernel.unprivileged_bpf_disabled" = 1;
      "net.core.bpf_jit_harden" = 2;
      "dev.tty.ldisc_autoload" = 0;
      "kernel.unprivileged_userns_clone" = 0;
      "kernel.sysrq" = 0;
      "kernel.core_uses_pid" = 1;
      "kernel.ctrl-alt-del" = 0;

      # Memory protection
      "vm.mmap_rnd_bits" = 32;
      "vm.mmap_rnd_compat_bits" = 16;
      "vm.unprivileged_userfaultfd" = 0;

      # File system security
      "fs.protected_hardlinks" = 1;
      "fs.protected_symlinks" = 1;
      "fs.protected_fifos" = 2;
      "fs.protected_regular" = 2;
      "fs.suid_dumpable" = 0;

      # Process security
      "kernel.yama.ptrace_scope" = 2;
      "kernel.perf_event_paranoid" = 3;
    };

    # Network Security Configuration
    networking = lib.mkIf config.modules.security.networkHardening {
      # Network time security
      timeServers = [
        "time.cloudflare.com"
        "time.google.com"
        "pool.ntp.org"
      ];

      # Enhanced firewall configuration
      firewall = {
        enable = true;

        # Default deny policy
        rejectPackets = true;

        # Rate limiting for common services
        extraCommands = ''
          # Rate limit SSH connections
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --dport 22 -m conntrack --ctstate NEW -m recent --set
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --dport 22 -m conntrack --ctstate NEW -m recent --update --seconds 60 --hitcount 3 -j DROP

          # Rate limit HTTP/HTTPS connections
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --dport 80 -m conntrack --ctstate NEW -m recent --set
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --dport 80 -m conntrack --ctstate NEW -m recent --update --seconds 1 --hitcount 20 -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --dport 443 -m conntrack --ctstate NEW -m recent --set
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --dport 443 -m conntrack --ctstate NEW -m recent --update --seconds 1 --hitcount 20 -j DROP

          # Drop invalid packets
          ${pkgs.iptables}/bin/iptables -A INPUT -m conntrack --ctstate INVALID -j DROP
          ${pkgs.iptables}/bin/iptables -A FORWARD -m conntrack --ctstate INVALID -j DROP
          ${pkgs.iptables}/bin/iptables -A OUTPUT -m conntrack --ctstate INVALID -j DROP

          # Log dropped packets (rate limited)
          ${pkgs.iptables}/bin/iptables -A INPUT -m limit --limit 5/min -j LOG --log-prefix "iptables denied: " --log-level 7
          ${pkgs.iptables}/bin/iptables -A FORWARD -m limit --limit 5/min -j LOG --log-prefix "iptables denied: " --log-level 7

          # Block common attack patterns
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags ALL NONE -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags ALL ALL -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags ALL FIN,URG,PSH -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags ALL SYN,RST,ACK,FIN,URG -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags SYN,RST SYN,RST -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags SYN,FIN SYN,FIN -j DROP

          # Block fragmented packets
          ${pkgs.iptables}/bin/iptables -A INPUT -f -j DROP

          # Block packets with bogus TCP flags
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags FIN,SYN,RST,PSH,ACK,URG NONE -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags FIN,SYN FIN,SYN -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags SYN,RST SYN,RST -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags FIN,RST FIN,RST -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags FIN,ACK FIN -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags ACK,URG URG -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags ACK,PSH PSH -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags ALL ALL -j DROP
          ${pkgs.iptables}/bin/iptables -A INPUT -p tcp --tcp-flags ALL FIN -j DROP
        '';

        # Log refused connections
        logRefusedConnections = true;
        logRefusedPackets = true;
        logRefusedUnicastsOnly = false;

        # Ping settings
        allowPing = false;
        pingLimit = "--limit 1/minute --limit-burst 5";
      };

      # Enable IPv6 for services that require it (like epmd)
      enableIPv6 = true;
    };

    # AppArmor Mandatory Access Control
    security.apparmor = lib.mkIf config.modules.security.appArmorEnabled {
      enable = true;
      killUnconfinedConfinables = true;

      # Include additional profiles
      packages = with pkgs; [
        apparmor-profiles
        apparmor-utils
      ];

      policies = {
        "usr.bin.caddy" = {
          state = "enforce";
          profile = ''
            #include <tunables/global>

            /usr/bin/caddy {
              #include <abstractions/base>
              #include <abstractions/nameservice>
              #include <abstractions/ssl_certs>

              capability net_bind_service,
              capability setuid,
              capability setgid,
              capability dac_override,

              /usr/bin/caddy mr,
              /var/lib/caddy/ rw,
              /var/lib/caddy/** rw,
              /var/log/caddy/ rw,
              /var/log/caddy/** rw,
              /etc/caddy/ r,
              /etc/caddy/** r,
              /run/caddy/ rw,
              /run/caddy/** rw,
              /tmp/ rw,
              /tmp/** rw,

              # Network access
              network inet stream,
              network inet6 stream,
              network inet dgram,
              network inet6 dgram,

              # Certificate management
              /etc/ssl/certs/ r,
              /etc/ssl/certs/** r,
              /var/lib/acme/ rw,
              /var/lib/acme/** rw,

              # Nextcloud integration
              /var/lib/nextcloud/ r,
              /var/lib/nextcloud/** r,
              /run/phpfpm/ rw,
              /run/phpfpm/** rw,
            }
          '';
        };
      };
    };

    # Comprehensive Audit Logging. auditd takes the records into
    # /var/log/audit/audit.log (rotated below); without a daemon the kernel
    # prints every one to its ring buffer, drowning out boot messages.
    security.auditd.enable = lib.mkIf config.modules.security.auditLogging true;

    # The "auid>=1000" rules also say auid!=unset: a service started by systemd
    # has no login uid, stored as 4294967295, which is >= 1000 too, so without
    # it every system service's deletes were logged as the user's.
    security.audit = lib.mkIf config.modules.security.auditLogging {
      enable = true;
      rules = [
        # Monitor file system changes
        "-w /etc/passwd -p wa -k identity"
        "-w /etc/group -p wa -k identity"
        "-w /etc/shadow -p wa -k identity"
        "-w /etc/sudoers -p wa -k identity"
        "-w /etc/sudoers.d -p wa -k identity"

        # Monitor system configuration changes
        "-w /etc/ssh/sshd_config -p wa -k ssh-config"
        "-w /etc/caddy -p wa -k caddy-config"
        "-w /etc/nixos -p wa -k nixos-config"

        # Monitor authentication events (NixOS uses journald instead of log files)
        # "-w /var/log/auth.log -p wa -k authentication"
        # "-w /var/log/secure -p wa -k authentication"

        # Monitor network configuration changes
        "-w /etc/hosts -p wa -k network-config"
        "-w /etc/resolv.conf -p wa -k network-config"
        # "-w /etc/network -p wa -k network-config"  # Doesn't exist on NixOS

        # Monitor kernel module loading (NixOS uses different paths)
        # "-w /sbin/insmod -p x -k modules"
        # "-w /sbin/rmmod -p x -k modules"
        # "-w /sbin/modprobe -p x -k modules"
        "-a always,exit -F arch=b64 -S init_module,delete_module -k modules"

        # Monitor system calls
        "-a always,exit -F arch=b64 -S adjtimex,settimeofday -k time-change"
        "-a always,exit -F arch=b64 -S clock_settime -k time-change"
        "-w /etc/localtime -p wa -k time-change"

        # Monitor process and session initiation
        "-w /var/run/utmp -p wa -k session"
        "-w /var/log/wtmp -p wa -k session"
        "-w /var/log/btmp -p wa -k session"

        # Monitor file permission changes
        "-a always,exit -F arch=b64 -S chmod,fchmod,fchmodat -F auid>=1000 -F auid!=unset -k perm_mod"
        "-a always,exit -F arch=b64 -S chown,fchown,fchownat,lchown -F auid>=1000 -F auid!=unset -k perm_mod"
        "-a always,exit -F arch=b64 -S setxattr,lsetxattr,fsetxattr,removexattr,lremovexattr,fremovexattr -F auid>=1000 -F auid!=unset -k perm_mod"

      ]
      # Refused opens, only where they mean something: everywhere, the desktop
      # apps (Orca IDE alone: ~2,400 a minute) probe paths they may not open.
      ++ lib.concatMap
        (dir: map
          (err: "-a always,exit -F arch=b64 -S creat,open,openat,truncate,ftruncate -F exit=-${err} -F dir=${dir} -F auid>=1000 -F auid!=unset -k access")
          [ "EACCES" "EPERM" ])
        [ "/etc" "/root" "/boot" "/run/secrets.d" "/var/lib" "/var/log" ]
      ++ [

        # Monitor privileged commands (NixOS uses different paths)
        # "-a always,exit -F path=/usr/bin/sudo -F perm=x -F auid>=1000 -F auid!=unset -k privileged"
        # "-a always,exit -F path=/usr/bin/su -F perm=x -F auid>=1000 -F auid!=unset -k privileged"

        # Monitor system administration (sudo logs go to journald on NixOS)
        # "-w /var/log/sudo.log -p wa -k actions"
        # Power management commands don't exist in /sbin on NixOS
        # "-w /sbin/shutdown -p x -k power"
        # "-w /sbin/poweroff -p x -k power"
        # "-w /sbin/reboot -p x -k power"
        # "-w /sbin/halt -p x -k power"

        # Monitor mount operations
        "-a always,exit -F arch=b64 -S mount -F auid>=1000 -F auid!=unset -k mounts"
        "-a always,exit -F arch=b64 -S umount2 -F auid>=1000 -F auid!=unset -k mounts"

        # Monitor file deletion
        "-a always,exit -F arch=b64 -S unlink,unlinkat,rename,renameat -F auid>=1000 -F auid!=unset -k delete"

        # Make the configuration immutable (disabled for troubleshooting)
        # "-e 2"
      ];
    };

    # lockdown=integrity rejects ALL audit control operations (-b/-f/-r/-e) at runtime,
    # not just -b: auditctl -R aborts at the first control line, leaving ALL rules
    # unloaded. NixOS's generated rules lead with -b/-f/-r, so load a rules file with
    # only -D + the watch/syscall rules instead. Omitting -f 1 (printk) and -r 0
    # changes nothing: both are the kernel defaults. The backlog is already set at
    # boot via the audit_backlog_limit kernel cmdline parameter.
    systemd.services.audit-rules-nixos.serviceConfig.ExecStart =
      lib.mkIf config.modules.security.auditLogging (
        let
          rulesFile = pkgs.writeText "audit-nolockdown.rules" (lib.concatStringsSep "\n" (
            [ "-D" ] ++ config.security.audit.rules
          ) + "\n");
        in
        lib.mkForce "${config.security.audit.package or pkgs.audit}/bin/auditctl -R ${rulesFile}"
      );

    # `auditctl -e 0` (the default ExecStopPost) is likewise blocked under lockdown;
    # disabling audit at stop is impossible and not desired. No-op it.
    systemd.services.audit-rules-nixos.serviceConfig.ExecStopPost =
      lib.mkIf config.modules.security.auditLogging (
        lib.mkForce "${pkgs.coreutils}/bin/true"
      );

    # System Resource Limits
    security.pam.loginLimits = [
      {
        domain = "*";
        type = "soft";
        item = "nofile";
        value = "65536";
      }
      {
        domain = "*";
        type = "hard";
        item = "nofile";
        value = "65536";
      }
      {
        domain = "*";
        type = "soft";
        item = "nproc";
        value = "32768";
      }
      {
        domain = "*";
        type = "hard";
        item = "nproc";
        value = "32768";
      }
    ];

    # USB Security (if enabled)
    services.udev.extraRules = lib.mkIf config.modules.security.usbRestrictions ''
      # Block USB storage devices for non-root users
      SUBSYSTEM=="usb", ATTRS{bDeviceClass}=="08", GROUP="wheel"

      # Log all USB device connections
      SUBSYSTEM=="usb", ACTION=="add", RUN+="${pkgs.logger}/bin/logger -t udev 'USB device connected: %k'"
      SUBSYSTEM=="usb", ACTION=="remove", RUN+="${pkgs.logger}/bin/logger -t udev 'USB device disconnected: %k'"

      # Restrict USB HID devices
      SUBSYSTEM=="usb", ATTRS{bDeviceClass}=="03", ATTRS{bDeviceSubClass}=="01", ATTRS{bDeviceProtocol}=="02", GROUP="wheel"
    '';

    # Additional Security Packages
    environment.systemPackages = with pkgs; [
      # Security monitoring tools
      aide # Advanced Intrusion Detection Environment
      #chkrootkit # Rootkit detection
      # rkhunter # Not available in nixpkgs
      lynis # Security auditing tool

      # Network security tools
      nmap # Network discovery and security auditing
      tcpdump # Network packet analyzer
      wireshark-cli # Network protocol analyzer

      # System monitoring
      htop # Interactive process viewer
      iotop # I/O monitoring
      nethogs # Network traffic monitor

      # Security utilities
      openssl # SSL/TLS toolkit
      gnupg # GNU Privacy Guard
      fail2ban # Intrusion prevention

      # Audit tools
      audit # Linux audit framework and daemon
    ];

    # Automatic Security Updates — off since 2026-12-05.
    #
    # Four reasons it could not work as written:
    #   1. The unit runs as root against /home/gaspard/nixos-config, and
    #      libgit2 refuses a repo owned by another user ("repository path
    #      '/home/gaspard/nixos-config' is not owned by current user"). Every
    #      run had been failing on this.
    #   2. --commit-lock-file would have root write root-owned git objects
    #      into a user-owned repo.
    #   3. A flake ref to a local git repo picks up the working tree, so an
    #      unattended run deploys uncommitted work-in-progress at 04:00.
    #   4. --update-input is a deprecated alias for `nix flake update`.
    # And the deeper problem: this config carries vendored hashes that rot on
    # every nixpkgs bump (caddy's Go vendor hash; the Codex dmg, before it was
    # dropped) plus modules that break on dependency API changes. The 2026-11
    # bump needed six manual fixes across eval, build and runtime, so an
    # unattended bump cannot be expected to land unassisted.
    #
    # Upgrades are deliberate instead: `nix flake update` then `nhs`. To
    # re-enable safely, push main and point it at the remote so that only
    # committed, reviewed config can be deployed:
    #   system.autoUpgrade = {
    #     enable = true;
    #     flake = "github:gaspardetienne97/nixos-config";
    #     dates = "04:00";
    #     randomizedDelaySec = "45min";
    #   };
    system.autoUpgrade.enable = false;

    # Security-focused services
    services = {
      # Fail2ban enhancement will be handled by the existing module

      # System monitoring
      journald = {
        settings.Journal = {
          Storage = "persistent";
          Compress = true;
          SystemMaxUse = "500M";
          SystemMaxFileSize = "50M";
          SystemKeepFree = "1G";
          MaxRetentionSec = "30day";
          ForwardToSyslog = true;
        };
      };

      # Automatic log rotation
      logrotate = {
        enable = true;
        settings = {
          # NixOS doesn't use /var/log/auth.log - using journald instead
          # "/var/log/auth.log" = {
          #   frequency = "daily";
          #   rotate = 30;
          #   compress = true;
          #   delaycompress = true;
          #   missingok = true;
          #   notifempty = true;
          #   create = "640 root root";
          #   postrotate = "systemctl reload rsyslog";
          # };

          "/var/log/audit/audit.log" = {
            frequency = "daily";
            rotate = 30;
            compress = true;
            delaycompress = true;
            missingok = true;
            notifempty = true;
            create = "640 root root";
            postrotate = "systemctl reload auditd";
          };
        };
      };

      # Time synchronization (important for security)
      chrony = {
        enable = true;
        servers = [
          "time.cloudflare.com"
          "time.google.com"
          "pool.ntp.org"
        ];
      };
    };

    # Secure boot configuration
    boot = {
      # Kernel hardening
      kernelParams = [
        "audit=1" # Enable audit subsystem
        "audit_backlog_limit=1024" # Set at boot; auditctl -b fails under lockdown=integrity
        "slab_nomerge"
        "init_on_alloc=1"
        "init_on_free=1"
        "pti=on"
        "vsyscall=none"
        "debugfs=off"
        "oops=panic"
        # No module.sig_enforce=1 / lockdown=integrity: nixpkgs' kernels (6.18.64+) sign
        # modules with per-build keys that only reach the kernel image through
        # `boot.kernelPackages.rebuildImage` (see nixos/tests/kernel-module-verification.nix).
        # With the stock image both reject every module, dm_crypt and nvme included: no boot.
        # They were inert before (6.18.33 had no module signing). Re-enable together with a
        # re-imaged kernel that carries the certificates (NVIDIA's included).
        "mce=0"
        "page_alloc.shuffle=1"
        "rng_core.default_quality=500"
        "quiet"
        "loglevel=3"
      ];

      # Blacklist vulnerable or unnecessary kernel modules
      blacklistedKernelModules = [
        # Bluetooth (if not needed)
        #"bluetooth"
        #"btusb"

        # Wireless (if not needed)
        "cfg80211"
        "mac80211"

        # Uncommon filesystems
        "cramfs"
        "freevxfs"
        "jffs2"
        "hfs"
        "hfsplus"
        "squashfs"
        "udf"
        "cifs"
        "nfs"
        "nfsv3"
        "nfsv4"
        "gfs2"
        "vivid"

        # Protocols
        "dccp"
        "sctp"
        "rds"
        "tipc"
        "n-hdlc"
        "ax25"
        "netrom"
        "x25"
        "rose"
        "decnet"
        "econet"
        "af_802154"
        "ipx"
        "appletalk"
        "psnap"
        "p8023"
        "llc"
        "p8022"

        # Rare hardware
        "firewire-core"
        "firewire-ohci"
        "firewire-sbp2"
        "ohci1394"
        "sbp2"
        "dv1394"
        "raw1394"
        "video1394"

        # Thunderbolt
        "thunderbolt"

        # USB storage (if restricted)
        # ${lib.optionalString config.modules.security.usbRestrictions ''"usb-storage"''}
      ];
    };

    # System hardening
    security = {
      # Disable sudo password timeout
      sudo.wheelNeedsPassword = true;

      # Restrict /proc access
      # hideProcessInformation was removed in newer NixOS versions due to cgroups-v2 incompatibility

      # Restrict access to kernel logs
      #dmesg.enable = false;

      # Polkit security
      polkit.enable = true;

      # PAM configuration
      pam.services = {
        login.failDelay = {
          enable = true;
          delay = 3000000; # 3 seconds
        };
        passwd.failDelay = {
          enable = true;
          delay = 3000000;
        };
        su.failDelay = {
          enable = true;
          delay = 3000000;
        };
        sudo.failDelay = {
          enable = true;
          delay = 3000000;
        };
      };
    };

    # File system security
    fileSystems = {
      "/tmp" = {
        device = "tmpfs";
        fsType = "tmpfs";
        options = [
          "noexec"
          "nosuid"
          "nodev"
          "size=2G"
        ];
      };
      "/var/tmp" = {
        device = "tmpfs";
        fsType = "tmpfs";
        options = [
          "noexec"
          "nosuid"
          "nodev"
          "size=1G"
        ];
      };
    };

    # No systemd sandboxing on sshd (removed 2026-12-16). Every login session
    # is a child of sshd.service and inherits its sandbox: ProtectHome hid
    # /home from logged-in users, NoNewPrivileges broke sudo, and
    # SystemCallFilter=@system-service blocks chroot (@mount), which OpenSSH
    # 10.6's sshd-auth calls, so every login died with SIGSYS ("unpriv child
    # crash" in the sshd journal). Harden sshd through sshd_config instead.
  };
}
