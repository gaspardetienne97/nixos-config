# Monitoring Stack Configuration
# Based on best practices from Xe's NixOS monitoring setup
# Provides Prometheus, Grafana, Loki, and Promtail for complete observability

{ config, lib, pkgs, ... }:

let
  cfg = config.modules.monitoring;
  
  # Configuration constants
  monitoringDomain = "monitoring.gaspardetienne.com";
  # Authentik's public domain, so the OIDC endpoints below follow it if it moves
  authentikDomain = config.modules.authentik.domain;

  textfileDir = "/var/lib/prometheus-node-exporter-textfile";

  # Apps whose id_tokens are signed by authentik, derived from the same registry
  # the blueprints use, so a new OIDC integration is monitored automatically.
  # Slug convention matches authentik-blueprints.nix: <service>-oidc.
  oidcApps = map (key: "${key}-oidc") (
    lib.attrNames (lib.filterAttrs (_: s: s.auth == "oidc") config.homelab.exposedServices)
  );

  # Probes what clients actually see. authentik publishes the signing certificate
  # in the JWKS x5c field, so no API token is needed, and both failure modes we
  # have hit show up here: an expired certificate (Jellyfin rejects the id_token
  # with IDX10249) and a provider with no signing key at all (empty JWKS, tokens
  # silently downgrade to HS256).
  oidcCertMetrics = pkgs.writeShellApplication {
    name = "authentik-oidc-cert-metrics";
    runtimeInputs = with pkgs; [
      curl
      jq
      openssl
      coreutils
    ];
    text = ''
      set -euo pipefail
      out="${textfileDir}/authentik_oidc.prom"
      tmp="$out.$$"

      {
        echo "# HELP authentik_oidc_probe_success Whether the JWKS endpoint could be read."
        echo "# TYPE authentik_oidc_probe_success gauge"
        echo "# HELP authentik_oidc_jwks_keys Number of keys published for the app."
        echo "# TYPE authentik_oidc_jwks_keys gauge"
        echo "# HELP authentik_oidc_cert_expiry_timestamp_seconds Signing certificate notAfter."
        echo "# TYPE authentik_oidc_cert_expiry_timestamp_seconds gauge"
      } > "$tmp"

      for app in ${lib.concatStringsSep " " oidcApps}; do
        if ! jwks=$(curl -fsS --max-time 10 \
             "https://${authentikDomain}/application/o/$app/jwks/"); then
          echo "authentik_oidc_probe_success{app=\"$app\"} 0" >> "$tmp"
          continue
        fi
        echo "authentik_oidc_probe_success{app=\"$app\"} 1" >> "$tmp"

        keys=$(printf '%s' "$jwks" | jq '.keys | length')
        echo "authentik_oidc_jwks_keys{app=\"$app\"} $keys" >> "$tmp"
        [ "$keys" -gt 0 ] || continue

        # x5c is base64 DER; absent if the provider signs without a certificate.
        x5c=$(printf '%s' "$jwks" | jq -r '.keys[0].x5c[0] // empty')
        [ -n "$x5c" ] || continue

        notafter=$(printf '%s' "$x5c" | base64 -d \
          | openssl x509 -inform DER -noout -enddate | cut -d= -f2)
        echo "authentik_oidc_cert_expiry_timestamp_seconds{app=\"$app\"} $(date -d "$notafter" +%s)" >> "$tmp"
      done

      # The textfile collector requires an atomic swap, not a partial file.
      mv "$tmp" "$out"
    '';
  };
  prometheusPort = 9090;
  grafanaPort = 3001;
  lokiPort = 3100;
  alertmanagerPort = 9093;

in {
  options.modules.monitoring = {
    enable = lib.mkEnableOption "monitoring stack with Prometheus, Grafana, and Loki";
    
    retentionDays = lib.mkOption {
      type = lib.types.int;
      default = 30;
      description = "Data retention period in days";
    };

    enableGrafana = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable Grafana dashboard service";
    };

    enableLoki = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable Loki log aggregation";
    };

    enableAlerting = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable Alertmanager for notifications";
    };
  };

  config = lib.mkIf cfg.enable {

    # Register Grafana in the homelab service registry
    homelab.services.grafana = lib.mkIf cfg.enableGrafana {
      monitoring = {
        units = [ "grafana" ];
        probe.path = "/api/health";
      };
      displayName = "Monitoring";
      subdomain = "monitoring";
      port = grafanaPort;
      auth = "oidc";
      groups = [ "homelab-admin" ];
      # Grafana checks the browser's Origin against Host on session requests.
      preserveHost = true;
      websockets = true;
      icon = "grafana.png";
      homepage = {
        category = "System & Monitoring";
        description = "Monitoring dashboard";
        widget = {
          type = "grafana";
          url = "http://localhost:${toString grafanaPort}";
          username = "{{HOMEPAGE_VAR_GRAFANA_USERNAME}}";
          password = "{{HOMEPAGE_VAR_GRAFANA_PASSWORD}}";
        };
      };
    };

    # Prometheus metrics collection
    services.prometheus = {
      enable = true;
      port = prometheusPort;
      listenAddress = "127.0.0.1";
      
      retentionTime = "${toString cfg.retentionDays}d";
      
      extraFlags = [
        "--storage.tsdb.retention.size=10GB"
        "--web.enable-lifecycle"
        "--web.enable-admin-api"
      ];

      globalConfig = {
        scrape_interval = "15s";
        evaluation_interval = "15s";
        external_labels = {
          monitor = "homelab";
          environment = "production";
        };
      };

      exporters = {
        node = {
          enable = true;
          # nixarr's monitoring module also defines enabledCollectors (systemd/tcpstat/network_route);
          # lists would concatenate and node_exporter >= 1.12 rejects repeated flags. Force the union.
          enabledCollectors = lib.mkForce [
            "systemd"
            "processes"
            "interrupts"
            "tcpstat"
            "netstat"
            "mountstats"
            "network_route"
          ];
          port = 9100;
          listenAddress = "127.0.0.1";
          # Picks up the OIDC certificate metrics written by
          # authentik-oidc-cert-metrics.service below.
          extraFlags = [ "--collector.textfile.directory=${textfileDir}" ];
        };

        postgres = {
          enable = true;
          port = 9187;
          listenAddress = "127.0.0.1";
          # Peer auth: the exporter has to run as postgres to log in as it
          # (as its own user it never connected: pg_up was 0).
          runAsLocalSuperUser = true;
          dataSourceName = "user=postgres host=/run/postgresql dbname=postgres sslmode=disable";
        };

        redis = {
          enable = true;
          port = 9121;
          listenAddress = "127.0.0.1";
          extraFlags = [ "--redis.addr=redis://localhost:6379" ];
        };

        # SMART health of every disk (autodiscovered: the two NVMe drives).
        # smartctl runs at most once per maxInterval, whatever the scrape rate.
        smartctl = {
          enable = true;
          listenAddress = "127.0.0.1";
          maxInterval = "5m";
        };
      };

      scrapeConfigs = [
        {
          job_name = "prometheus";
          static_configs = [{
            targets = [ "127.0.0.1:${toString prometheusPort}" ];
            labels = {
              service = "prometheus";
              environment = "production";
            };
          }];
        }
        {
          job_name = "node";
          static_configs = [{
            targets = [ "127.0.0.1:${toString config.services.prometheus.exporters.node.port}" ];
            labels = {
              service = "node-exporter";
              instance = "homelab";
            };
          }];
        }
        {
          job_name = "caddy";
          static_configs = [{
            targets = [ "127.0.0.1:2019" ];
            labels = {
              service = "caddy";
              environment = "production";
            };
          }];
          metrics_path = "/metrics";
        }
        {
          job_name = "postgres";
          static_configs = [{
            targets = [ "127.0.0.1:${toString config.services.prometheus.exporters.postgres.port}" ];
            labels = {
              service = "postgresql";
              database = "homelab";
            };
          }];
        }
        {
          job_name = "redis";
          static_configs = [{
            targets = [ "127.0.0.1:${toString config.services.prometheus.exporters.redis.port}" ];
            labels = {
              service = "redis";
              environment = "production";
            };
          }];
        }
        {
          job_name = "grafana";
          static_configs = [{
            targets = [ "127.0.0.1:${toString grafanaPort}" ];
            labels = {
              service = "grafana";
              environment = "production";
            };
          }];
          metrics_path = "/metrics";
        }
      ]
      # Exporters nixarr's monitoring module runs (bound to 127.0.0.1 in
      # nixarr.nix), and SMART. Scraped, so their health shows up and
      # ServiceDown covers them.
      ++ map
        (e: {
          job_name = e;
          static_configs = [{
            targets = [ "127.0.0.1:${toString config.services.prometheus.exporters.${e}.port}" ];
          }];
        })
        (lib.filter (e: config.services.prometheus.exporters.${e}.enable or false) [
          "exportarr-sonarr"
          "exportarr-radarr"
          "exportarr-lidarr"
          "exportarr-prowlarr"
          "systemd"
          "wireguard"
          "smartctl"
        ]);

      ruleFiles = [
        (pkgs.writeText "homelab-alerts.yml" ''
          groups:
            - name: system.rules
              rules:
                - alert: HighCPUUsage
                  expr: 100 - (avg by(instance) (irate(node_cpu_seconds_total{mode="idle"}[5m])) * 100) > 80
                  for: 5m
                  labels:
                    severity: warning
                  annotations:
                    summary: "High CPU usage detected"
                    description: "CPU usage is above 80% for more than 5 minutes"

                - alert: HighMemoryUsage
                  expr: (1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100 > 85
                  for: 5m
                  labels:
                    severity: warning
                  annotations:
                    summary: "High memory usage detected"
                    description: "Memory usage is above 85% for more than 5 minutes"

                - alert: PostgresDown
                  expr: pg_up == 0
                  for: 5m
                  labels:
                    severity: critical
                  annotations:
                    summary: "PostgreSQL is unreachable for the exporter"

                - alert: ServiceDown
                  expr: up == 0
                  for: 1m
                  labels:
                    severity: critical
                  annotations:
                    summary: "Service is down"
                    description: "{{ $labels.job }} service is down"

            - name: host.rules
              rules:
                - alert: DiskSpaceLow
                  expr: |
                    node_filesystem_avail_bytes{fstype!~"tmpfs|ramfs|overlay|squashfs|nsfs|fuse.*"}
                      / node_filesystem_size_bytes{fstype!~"tmpfs|ramfs|overlay|squashfs|nsfs|fuse.*"} < 0.10
                  for: 15m
                  labels:
                    severity: critical
                  annotations:
                    summary: "Disk space low on {{ $labels.mountpoint }}"
                    description: "{{ $labels.mountpoint }} has {{ $value | humanizePercentage }} free."

                - alert: DiskFillingUp
                  expr: |
                    predict_linear(node_filesystem_avail_bytes{fstype!~"tmpfs|ramfs|overlay|squashfs|nsfs|fuse.*"}[6h], 24 * 3600) < 0
                      and node_filesystem_avail_bytes{fstype!~"tmpfs|ramfs|overlay|squashfs|nsfs|fuse.*"}
                        / node_filesystem_size_bytes{fstype!~"tmpfs|ramfs|overlay|squashfs|nsfs|fuse.*"} < 0.25
                  for: 1h
                  labels:
                    severity: warning
                  annotations:
                    summary: "{{ $labels.mountpoint }} will be full within a day"

                # The units in modules.telegramAlerts.watchUnits already alert
                # the moment they fail (OnFailure); this catches every other one.
                - alert: SystemdUnitFailed
                  expr: node_systemd_unit_state{state="failed", name!~"(${lib.concatStringsSep "|" (config.modules.telegramAlerts.watchUnits or [ ])})[.]service"} == 1
                  for: 5m
                  labels:
                    severity: warning
                  annotations:
                    summary: "{{ $labels.name }} failed"
                    description: "journalctl -u {{ $labels.name }}"

            - name: backup.rules
              rules:
                - alert: BackupTooOld
                  expr: |
                    (time() - backup_last_success_timestamp_seconds{repository="local"} > 36 * 3600
                      or time() - backup_last_success_timestamp_seconds{repository="remote"} > 8 * 86400)
                    and backup_last_success_timestamp_seconds > 0
                  for: 30m
                  labels:
                    severity: critical
                  annotations:
                    summary: "No successful {{ $labels.repository }} backup for {{ $value | humanizeDuration }}"

                - alert: BackupMetricsStale
                  expr: time() - node_textfile_mtime_seconds{file=~".*backup.prom"} > 3600
                  for: 15m
                  labels:
                    severity: warning
                  annotations:
                    summary: "Backup metrics have not been updated for over an hour (backup-metrics.timer)"

            # NVMe health from smartctl_exporter. A drive that fails its own
            # self-assessment, raises a critical warning or runs out of spare
            # blocks is on its way out: back up and replace it.
            - name: disk.rules
              rules:
                - alert: DiskSmartFailed
                  expr: smartctl_device_smart_status != 1
                  labels:
                    severity: critical
                  annotations:
                    summary: "{{ $labels.device }} fails its SMART health check"
                    description: "smartctl -a /dev/{{ $labels.device }}"

                - alert: DiskCriticalWarning
                  expr: smartctl_device_critical_warning > 0
                  labels:
                    severity: critical
                  annotations:
                    summary: "{{ $labels.device }} raised an NVMe critical warning ({{ $value }})"
                    description: "smartctl -a /dev/{{ $labels.device }}"

                - alert: DiskSpareLow
                  expr: smartctl_device_available_spare <= on(device) smartctl_device_available_spare_threshold
                  labels:
                    severity: critical
                  annotations:
                    summary: "{{ $labels.device }} is at its spare-block threshold ({{ $value }}% left)"

                - alert: DiskWearHigh
                  expr: smartctl_device_percentage_used > 80
                  labels:
                    severity: warning
                  annotations:
                    summary: "{{ $labels.device }} has used {{ $value }}% of its rated endurance"

                - alert: DiskMediaErrors
                  expr: increase(smartctl_device_media_errors[1h]) > 0
                  labels:
                    severity: warning
                  annotations:
                    summary: "{{ $labels.device }} logged new media errors"
                    description: "smartctl -a /dev/{{ $labels.device }}"

                - alert: DiskTemperatureHigh
                  expr: smartctl_device_temperature{temperature_type="current"} > 70
                  for: 15m
                  labels:
                    severity: warning
                  annotations:
                    summary: "{{ $labels.device }} is at {{ $value }}°C"

                - alert: SmartMetricsMissing
                  expr: absent(smartctl_device_smart_status)
                  for: 30m
                  labels:
                    severity: warning
                  annotations:
                    summary: "smartctl_exporter reports no disks"

            # SSO breaks silently: an expired signing certificate or a provider
            # that lost its key only surfaces when someone fails to log in, and
            # then only on strict clients. Watch it directly.
            - name: authentik.rules
              rules:
                - alert: AuthentikSigningCertExpiringSoon
                  expr: (authentik_oidc_cert_expiry_timestamp_seconds - time()) / 86400 < 30
                  for: 1h
                  labels:
                    severity: warning
                  annotations:
                    summary: "authentik signing certificate expires in under 30 days"
                    description: "{{ $labels.app }} certificate expires in {{ $value | printf \"%.0f\" }} days. authentik never renews it; generate a new one under System > Certificates and point modules.authentik.signingCertificate at it."

                - alert: AuthentikSigningCertExpired
                  expr: (authentik_oidc_cert_expiry_timestamp_seconds - time()) <= 0
                  for: 5m
                  labels:
                    severity: critical
                  annotations:
                    summary: "authentik signing certificate has expired"
                    description: "{{ $labels.app }} id_tokens are being rejected by strict clients (Jellyfin fails with IDX10249)."

                - alert: AuthentikProviderMissingSigningKey
                  expr: authentik_oidc_jwks_keys == 0
                  for: 15m
                  labels:
                    severity: critical
                  annotations:
                    summary: "authentik provider has no signing key"
                    description: "{{ $labels.app }} publishes an empty JWKS, so id_tokens fall back to HS256 and clients such as Immich reject them."

                - alert: AuthentikOidcProbeFailing
                  expr: authentik_oidc_probe_success == 0
                  for: 30m
                  labels:
                    severity: warning
                  annotations:
                    summary: "Cannot read authentik JWKS"
                    description: "The JWKS endpoint for {{ $labels.app }} is unreachable, so certificate expiry is no longer being monitored."
        '')
      ];

      alertmanagers = lib.mkIf cfg.enableAlerting [{
        static_configs = [{
          targets = [ "127.0.0.1:${toString alertmanagerPort}" ];
        }];
      }];

      alertmanager = lib.mkIf cfg.enableAlerting {
        enable = true;
        port = alertmanagerPort;
        listenAddress = "127.0.0.1";
        
        # Alerts go to Telegram (modules.telegramAlerts' bot and chat); token
        # and chat ID are handed over as credentials, never in this config.
        configuration = {

          route = {
            group_by = [ "alertname" ];
            group_wait = "10s";
            group_interval = "10s";
            repeat_interval = "12h";
            receiver = "default";
          };

          receivers = [{
            name = "default";
            telegram_configs = [{
              bot_token_file = "/run/credentials/alertmanager.service/telegram-token";
              chat_id_file = "/run/credentials/alertmanager.service/telegram-chat";
              parse_mode = "HTML";
              send_resolved = true;
            }];
          }];
        };
      };
    };

    systemd.services.alertmanager.serviceConfig.LoadCredential = lib.mkIf cfg.enableAlerting [
      "telegram-token:${config.sops.secrets."alerts/telegram_bot_token".path}"
      "telegram-chat:${config.sops.secrets."alerts/telegram_chat_id".path}"
    ];

    # Grafana dashboard service
    services.grafana = lib.mkIf cfg.enableGrafana {
      enable = true;
      
      settings = {
        server = {
          http_port = grafanaPort;
          http_addr = "127.0.0.1";
          domain = monitoringDomain;
          root_url = "https://${monitoringDomain}/";
        };

        database = {
          type = "postgres";
          host = "/run/postgresql";
          name = "grafana";
          user = "grafana";
          password = "";
        };

        security = {
          admin_user = "admin";
          admin_password = "$__file{${config.sops.secrets."grafana/admin_password".path}}";
          secret_key = "$__file{${config.sops.secrets."grafana/secret_key".path}}";
          disable_gravatar = true;
          cookie_secure = true;
        };

        users = {
          allow_sign_up = false;
          allow_org_create = false;
        };

        auth = {
          disable_login_form = false;
        };

        "auth.generic_oauth" = {
          enabled = true;
          name = "Authentik";
          client_id = "$__file{${config.sops.secrets."grafana/oauth_client_id".path}}";
          client_secret = "$__file{${config.sops.secrets."grafana/oauth_client_secret".path}}";
          scopes = "openid profile email groups";
          auth_url = "https://${authentikDomain}/application/o/authorize/";
          token_url = "https://${authentikDomain}/application/o/token/";
          api_url = "https://${authentikDomain}/application/o/userinfo/";
          allow_sign_up = true;
          # Map Authentik groups to Grafana roles
          role_attribute_path = "contains(groups[*], 'homelab-admin') && 'Admin' || 'Viewer'";
          allow_assign_grafana_admin = true;
          # Redirect to Authentik on logout
          signout_redirect_url = "https://${authentikDomain}/application/o/grafana-oidc/end-session/";
        };

        analytics = {
          reporting_enabled = false;
          check_for_updates = false;
        };
      };

      provision = {
        enable = true;
        
        datasources.settings = {
          apiVersion = 1;
          datasources = [
            {
              name = "Prometheus";
              type = "prometheus";
              access = "proxy";
              url = "http://127.0.0.1:${toString prometheusPort}";
              isDefault = true;
            }
            {
              name = "Loki";
              type = "loki";
              access = "proxy";
              url = "http://127.0.0.1:${toString lokiPort}";
            }
          ];
        };

        dashboards.settings = {
          apiVersion = 1;
          providers = [{
            name = "homelab";
            orgId = 1;
            folder = "Homelab";
            type = "file";
            disableDeletion = false;
            updateIntervalSeconds = 300;
            options.path = "/var/lib/grafana/dashboards";
          }];
        };
      };
    };

    # Loki log aggregation
    services.loki = lib.mkIf cfg.enableLoki {
      enable = true;
      
      configuration = {
        server = {
          http_listen_port = lokiPort;
          http_listen_address = "127.0.0.1";
          grpc_listen_port = 9095;
          grpc_listen_address = "127.0.0.1";
        };

        # Advertise loopback: gRPC listens only there, and the auto-detected
        # LAN address made the querier fail to reach its own frontend, so every
        # log query (Grafana's included) hung.
        # Setting `common` also makes it the default for every ring, whose
        # default store is Consul: keep them all in memory, single instance.
        common = {
          instance_addr = "127.0.0.1";
          replication_factor = 1;
          ring = {
            instance_addr = "127.0.0.1";
            kvstore.store = "inmemory";
          };
        };
        frontend.address = "127.0.0.1";

        auth_enabled = false;

        ingester = {
          lifecycler = {
            address = "127.0.0.1";
            ring = {
              kvstore.store = "inmemory";
              replication_factor = 1;
            };
          };
          chunk_idle_period = "1h";
          max_chunk_age = "1h";
          chunk_target_size = 1048576;
          chunk_retain_period = "30s";
        };

        schema_config = {
          configs = [
            {
              from = "2020-10-24";
              store = "boltdb-shipper";
              object_store = "filesystem";
              schema = "v11";
              index = {
                prefix = "index_";
                period = "24h";
              };
            }
            {
              from = "2024-01-01";
              store = "tsdb";
              object_store = "filesystem";
              schema = "v13";
              index = {
                prefix = "tsdb_index_";
                period = "24h";
              };
            }
          ];
        };

        storage_config = {
          boltdb_shipper = {
            active_index_directory = "/var/lib/loki/boltdb-shipper-active";
            cache_location = "/var/lib/loki/boltdb-shipper-cache";
          };
          tsdb_shipper = {
            active_index_directory = "/var/lib/loki/tsdb-index";
            cache_location = "/var/lib/loki/tsdb-cache";
          };
          filesystem = {
            directory = "/var/lib/loki/chunks";
          };
        };

        limits_config = {
          reject_old_samples = true;
          reject_old_samples_max_age = "168h";
          retention_period = "${toString cfg.retentionDays}d";
          max_query_series = 10000;
          max_query_parallelism = 32;
          tsdb_max_query_parallelism = 512;
        };

        table_manager = {
          retention_deletes_enabled = true;
          retention_period = "${toString cfg.retentionDays}d";
        };

        compactor = {
          working_directory = "/var/lib/loki/compactor";
          compaction_interval = "10m";
          retention_enabled = true;
          retention_delete_delay = "2h";
          retention_delete_worker_count = 150;
          delete_request_store = "filesystem";
        };

        query_scheduler = {
          max_outstanding_requests_per_tenant = 2048;
        };

        querier = {
          max_concurrent = 16;
        };
      };
    };

    # Grafana Alloy log shipping (replacing deprecated Promtail)
    # Caddy's log files are caddy:caddy 0640.
    systemd.services.alloy.serviceConfig.SupplementaryGroups = lib.mkIf cfg.enableLoki [ "caddy" ];

    services.alloy = lib.mkIf cfg.enableLoki {
      enable = true;
      configPath = pkgs.writeText "alloy-config.alloy" ''
        // Loki logs client
        loki.write "default" {
          endpoint {
            url = "http://127.0.0.1:${toString lokiPort}/loki/api/v1/push"
          }
        }

        // Journal logs source
        loki.source.journal "systemd" {
          format_as_json = true
          max_age       = "12h"
          labels        = {
            job  = "systemd-journal",
            host = "homelab",
          }
          forward_to = [loki.process.add_labels.receiver]
        }

        // Process journal logs to add more labels
        loki.process "add_labels" {
          stage.json {
            expressions = {
              unit     = "__journal__systemd_unit",
              priority = "__journal_priority",
            }
          }
          
          stage.labels {
            values = {
              unit     = "",
              priority = "",
            }
          }

          forward_to = [loki.write.default.receiver]
        }

        // Caddy's access log. A literal path: loki.source.file takes no globs
        // ("*.log" failed with "stat ... no such file" and shipped nothing).
        loki.source.file "caddy" {
          targets = [
            {__path__ = "/var/log/caddy/access.log", job = "caddy", host = "homelab"},
          ]
          forward_to = [loki.write.default.receiver]
        }

        // fail2ban logs to the journal (picked up above), not to a file.
      '';
    };

    # Database setup for Grafana
    services.postgresql = {
      ensureDatabases = [ "grafana" ];
      ensureUsers = [{
        name = "grafana";
        ensureDBOwnership = true;
      }];
    };

    # Create directories
    systemd.tmpfiles.rules = [
      "d /var/lib/grafana/dashboards 0755 grafana grafana -"
      "d ${textfileDir} 0755 root root -"
    ];

    systemd.services.authentik-oidc-cert-metrics = {
      description = "Export authentik OIDC signing certificate metrics";
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = lib.getExe oidcCertMetrics;
      };
    };

    systemd.timers.authentik-oidc-cert-metrics = {
      description = "Check authentik OIDC signing certificates daily";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "10m";
        OnUnitActiveSec = "1d";
        Persistent = true;
      };
    };

    # Install monitoring packages
    environment.systemPackages = with pkgs; [
      prometheus
      grafana
      grafana-loki
      prometheus-alertmanager
    ];
  };
}