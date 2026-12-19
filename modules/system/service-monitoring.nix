# Monitoring generated from the homelab.services registry, for every entry,
# exposed or internal (modules/shared/homelab-services.nix):
#   - an HTTP probe of the app itself (blackbox exporter), every minute;
#   - a scrape job for the app's own /metrics, when it has one;
#   - alerts: ServiceUnreachable, ServiceSlow, plus the entry's own rules
#     (Alertmanager -> Telegram);
#   - its units on the Telegram failure list (modules.telegramAlerts);
#   - the Grafana "Services" dashboard: a dropdown of every entry with its
#     probe, response time, units and error logs, then public traffic per
#     host (Caddy's access log) and the host itself (CPU, memory, disks).
#     The only provisioned dashboard (monitoring-dashboards.nix's five were removed 2026-12-19).
# Registering a service is all it takes; nothing here names one.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  services = config.homelab.services;
  blackboxPort = 9115;
  probed = lib.filterAttrs (_: s: s.port != null && s.monitoring.probe.enable) services;
  scraped = lib.filterAttrs (_: s: s.monitoring.metrics != null) services;

  probeUrl = s: "http://${s.monitoring.probe.host}:${toString s.port}${s.monitoring.probe.path}";
  unitRegex =
    s:
    if s.monitoring.units == [ ] then
      "none-registered"
    else
      lib.concatMapStringsSep "|" (u: lib.escapeRegex "${u}.service") s.monitoring.units;

  blackboxConfig = pkgs.writeText "blackbox.yml" (
    builtins.toJSON {
      modules.http_up = {
        prober = "http";
        timeout = "15s";
        http = {
          preferred_ip_protocol = "ip4";
          ip_protocol_fallback = true;
          # The app answering at all is "up": its login page, a redirect to
          # one, or 401/403 for an API root. 5xx and no answer are down.
          follow_redirects = false;
          valid_status_codes = lib.range 100 499;
        };
      };
    }
  );

  rules = {
    groups = [
      {
        name = "services.rules";
        rules = [
          {
            alert = "ServiceUnreachable";
            expr = ''probe_success{job="service-probe"} == 0'';
            "for" = "5m";
            labels.severity = "warning";
            annotations = {
              summary = "{{ $labels.service }} is not answering";
              description = "The probe of {{ $labels.instance }} has failed for 5 minutes. Services dashboard in Grafana; journalctl for its units.";
            };
          }
        ]
        ++ lib.mapAttrsToList (name: s: {
          alert = "ServiceSlow";
          expr = ''avg_over_time(probe_duration_seconds{job="service-probe",service="${name}"}[10m]) > ${toString s.monitoring.probe.slowSeconds}'';
          "for" = "10m";
          labels.severity = "warning";
          annotations.summary = "${name} is slow: {{ $value | humanizeDuration }} per request (limit ${toString s.monitoring.probe.slowSeconds} s)";
        }) probed;
      }
      {
        name = "services.custom";
        rules = lib.concatLists (lib.mapAttrsToList (_: s: s.monitoring.rules) services);
      }
    ];
  };

  # One panel per row of the dashboard; ${service:text} is the entry's name,
  # ${service:raw} the regex of its units.
  prom = "Prometheus";
  panel = id: gridPos: attrs: { inherit id gridPos; } // attrs;
  row = id: y: title: {
    inherit id title;
    type = "row";
    collapsed = false;
    gridPos = { x = 0; inherit y; w = 24; h = 1; };
    panels = [ ];
  };
  dashboard = {
    uid = "homelab-services";
    title = "Services";
    tags = [ "homelab" "generated" ];
    timezone = "browser";
    refresh = "1m";
    time = {
      from = "now-24h";
      to = "now";
    };
    schemaVersion = 39;
    templating.list = [
      {
        name = "service";
        label = "Service";
        type = "custom";
        query = lib.concatStringsSep "," (lib.mapAttrsToList (name: s: "${name} : ${unitRegex s}") services);
        current = { };
        options = [ ];
      }
    ];
    panels = [
      (panel 1 { x = 0; y = 0; w = 24; h = 5; } {
        title = "All services: answering now";
        type = "stat";
        datasource = prom;
        targets = [
          {
            expr = ''probe_success{job="service-probe"}'';
            legendFormat = "{{service}}";
            instant = true;
          }
        ];
        options = {
          colorMode = "background";
          graphMode = "none";
          textMode = "value_and_name";
        };
        fieldConfig.defaults = {
          mappings = [
            {
              type = "value";
              options = {
                "1" = { text = "up"; color = "green"; };
                "0" = { text = "DOWN"; color = "red"; };
              };
            }
          ];
          thresholds = {
            mode = "absolute";
            steps = [
              { color = "red"; value = null; }
              { color = "green"; value = 1; }
            ];
          };
        };
      })
      (panel 2 { x = 0; y = 5; w = 6; h = 5; } {
        title = "$service: probe";
        type = "stat";
        datasource = prom;
        targets = [ { expr = ''probe_success{job="service-probe",service="''${service:text}"}''; } ];
        fieldConfig.defaults.mappings = [
          {
            type = "value";
            options = {
              "1" = { text = "up"; color = "green"; };
              "0" = { text = "DOWN"; color = "red"; };
            };
          }
        ];
        options.colorMode = "background";
      })
      (panel 3 { x = 6; y = 5; w = 6; h = 5; } {
        title = "$service: failed units";
        type = "stat";
        datasource = prom;
        targets = [ { expr = ''sum(node_systemd_unit_state{state="failed",name=~"''${service:raw}"}) or vector(0)''; } ];
        fieldConfig.defaults.thresholds = {
          mode = "absolute";
          steps = [
            { color = "green"; value = null; }
            { color = "red"; value = 1; }
          ];
        };
        options.colorMode = "background";
      })
      (panel 4 { x = 12; y = 5; w = 6; h = 5; } {
        title = "$service: app metrics endpoint";
        type = "stat";
        datasource = prom;
        targets = [ { expr = ''up{job=~"svc-.*",service="''${service:text}"}''; } ];
        fieldConfig.defaults.mappings = [
          {
            type = "value";
            options = {
              "1" = { text = "scraped"; color = "green"; };
              "0" = { text = "DOWN"; color = "red"; };
            };
          }
          {
            type = "special";
            options = {
              match = "null";
              result.text = "none";
            };
          }
        ];
        options.colorMode = "background";
      })
      (panel 5 { x = 18; y = 5; w = 6; h = 5; } {
        title = "$service: probe availability (24 h)";
        type = "stat";
        datasource = prom;
        targets = [ { expr = ''avg_over_time(probe_success{job="service-probe",service="''${service:text}"}[24h])''; } ];
        fieldConfig.defaults.unit = "percentunit";
      })
      (panel 6 { x = 0; y = 10; w = 12; h = 8; } {
        title = "$service: response time";
        type = "timeseries";
        datasource = prom;
        targets = [
          {
            expr = ''probe_duration_seconds{job="service-probe",service="''${service:text}"}'';
            legendFormat = "probe";
          }
        ];
        fieldConfig.defaults.unit = "s";
      })
      (panel 7 { x = 12; y = 10; w = 12; h = 8; } {
        title = "$service: units active";
        type = "state-timeline";
        datasource = prom;
        targets = [
          {
            expr = ''node_systemd_unit_state{state="active",name=~"''${service:raw}"}'';
            legendFormat = "{{name}}";
          }
        ];
        fieldConfig.defaults.mappings = [
          {
            type = "value";
            options = {
              "1" = { text = "active"; color = "green"; };
              "0" = { text = "not active"; color = "red"; };
            };
          }
        ];
      })
      (panel 8 { x = 0; y = 18; w = 24; h = 8; } {
        title = "$service: error log lines (journal priority err or worse)";
        type = "timeseries";
        datasource = "Loki";
        targets = [
          {
            expr = ''sum by (unit) (count_over_time({job="systemd-journal", unit=~"''${service:raw}", priority=~"[0-3]"}[5m]))'';
            legendFormat = "{{unit}}";
          }
        ];
      })
      (panel 9 { x = 0; y = 26; w = 24; h = 10; } {
        title = "$service: recent errors";
        type = "logs";
        datasource = "Loki";
        targets = [ { expr = ''{job="systemd-journal", unit=~"''${service:raw}", priority=~"[0-3]"}''; } ];
      })

      # Public requests through the tunnel, from Caddy's access log in Loki
      # (its metrics cannot split by host: every service shares the :8090
      # site, so per_host reports them all as "_other").
      (row 20 36 "Traffic (Caddy access log, every exposed service)")
      (panel 21 { x = 0; y = 37; w = 8; h = 8; } {
        title = "Requests per second";
        type = "timeseries";
        datasource = "Loki";
        targets = [
          {
            expr = ''sum by (vhost) (rate({job="caddy"} | json vhost="request.host" [5m]))'';
            legendFormat = "{{vhost}}";
          }
        ];
        fieldConfig.defaults.unit = "reqps";
      })
      (panel 22 { x = 8; y = 37; w = 8; h = 8; } {
        title = "Response time (95th percentile)";
        type = "timeseries";
        datasource = "Loki";
        targets = [
          {
            expr = ''quantile_over_time(0.95, {job="caddy"} | json vhost="request.host", duration="duration" | unwrap duration [5m]) by (vhost)'';
            legendFormat = "{{vhost}}";
          }
        ];
        fieldConfig.defaults.unit = "s";
      })
      (panel 23 { x = 16; y = 37; w = 8; h = 8; } {
        title = "Server errors (5xx) per second";
        type = "timeseries";
        datasource = "Loki";
        targets = [
          {
            expr = ''sum by (vhost) (rate({job="caddy"} | json vhost="request.host", status="status" | status >= 500 [5m]))'';
            legendFormat = "{{vhost}}";
          }
        ];
        fieldConfig.defaults.unit = "reqps";
      })

      # The machine itself.
      (row 30 45 "Host")
      (panel 31 { x = 0; y = 46; w = 8; h = 8; } {
        title = "CPU busy";
        type = "timeseries";
        datasource = prom;
        targets = [
          {
            expr = ''100 - avg(irate(node_cpu_seconds_total{mode="idle"}[5m])) * 100'';
            legendFormat = "CPU";
          }
        ];
        fieldConfig.defaults = {
          unit = "percent";
          max = 100;
        };
      })
      (panel 32 { x = 8; y = 46; w = 8; h = 8; } {
        title = "Memory used";
        type = "timeseries";
        datasource = prom;
        targets = [
          {
            expr = "(1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) * 100";
            legendFormat = "memory";
          }
        ];
        fieldConfig.defaults = {
          unit = "percent";
          max = 100;
        };
      })
      (panel 33 { x = 16; y = 46; w = 8; h = 8; } {
        title = "Disk used";
        type = "bargauge";
        datasource = prom;
        targets = [
          {
            expr = ''(1 - node_filesystem_avail_bytes{fstype!~"tmpfs|ramfs|overlay|squashfs|nsfs|fuse.*|vfat"} / node_filesystem_size_bytes) * 100'';
            legendFormat = "{{mountpoint}}";
            instant = true;
          }
        ];
        fieldConfig.defaults = {
          unit = "percent";
          min = 0;
          max = 100;
          thresholds = {
            mode = "absolute";
            steps = [
              { color = "green"; value = null; }
              { color = "orange"; value = 75; }
              { color = "red"; value = 90; }
            ];
          };
        };
        options.orientation = "horizontal";
      })
      (panel 34 { x = 0; y = 54; w = 12; h = 6; } {
        title = "Disk health (SMART)";
        type = "stat";
        datasource = prom;
        targets = [
          {
            expr = "smartctl_device_smart_status";
            legendFormat = "{{device}}";
            instant = true;
          }
        ];
        fieldConfig.defaults.mappings = [
          {
            type = "value";
            options = {
              "1" = { text = "healthy"; color = "green"; };
              "0" = { text = "FAILING"; color = "red"; };
            };
          }
        ];
        options = {
          colorMode = "background";
          textMode = "value_and_name";
        };
      })
      (panel 35 { x = 12; y = 54; w = 12; h = 6; } {
        title = "Disk temperature and wear";
        type = "timeseries";
        datasource = prom;
        targets = [
          {
            expr = "smartctl_device_temperature";
            legendFormat = "{{device}} °C";
          }
          {
            expr = "smartctl_device_percentage_used";
            legendFormat = "{{device}} wear %";
          }
        ];
      })
    ];
  };
in
lib.mkIf (config.modules.monitoring.enable or false) {
  services.prometheus = {
    exporters.blackbox = {
      enable = true;
      listenAddress = "127.0.0.1";
      port = blackboxPort;
      configFile = blackboxConfig;
    };

    scrapeConfigs = [
      {
        job_name = "service-probe";
        metrics_path = "/probe";
        params.module = [ "http_up" ];
        scrape_interval = "1m";
        static_configs = lib.mapAttrsToList (name: s: {
          targets = [ (probeUrl s) ];
          labels.service = name;
        }) probed;
        relabel_configs = [
          {
            source_labels = [ "__address__" ];
            target_label = "__param_target";
          }
          {
            source_labels = [ "__param_target" ];
            target_label = "instance";
          }
          {
            target_label = "__address__";
            replacement = "127.0.0.1:${toString blackboxPort}";
          }
        ];
      }
    ]
    ++ lib.mapAttrsToList (name: s: {
      job_name = "svc-${name}";
      metrics_path = s.monitoring.metrics.path;
      static_configs = [
        {
          targets = [ "${s.monitoring.metrics.host}:${toString s.monitoring.metrics.port}" ];
          labels.service = name;
        }
      ];
    }) scraped;

    ruleFiles = [ (pkgs.writeText "service-alerts.yml" (builtins.toJSON rules)) ];
  };

  modules.telegramAlerts.watchUnits = lib.concatMap (s: s.monitoring.units) (lib.attrValues services);

  # Its own provider and folder (monitoring.nix's "homelab" provider reads
  # /var/lib/grafana/dashboards, for dashboards made by hand).
  environment.etc."grafana/generated-dashboards/services.json".text = builtins.toJSON dashboard;
  services.grafana.provision.dashboards.settings.providers = [
    {
      name = "generated";
      orgId = 1;
      folder = "Generated";
      type = "file";
      disableDeletion = true;
      allowUiUpdates = false;
      updateIntervalSeconds = 60;
      options.path = "/etc/grafana/generated-dashboards";
    }
  ];
}
