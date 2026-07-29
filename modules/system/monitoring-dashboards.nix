# Monitoring Dashboards for Homelab
# Provides pre-configured Grafana dashboards for comprehensive monitoring

{ config, lib, pkgs, ... }:

let
  cfg = config.modules.monitoring;
  
  # Dashboard creation helper function
  mkDashboard = name: dashboard: {
    mode = "0644";
    text = builtins.toJSON { inherit dashboard; };
  };

  # Common dashboard configuration
  commonDashboard = {
    id = null;
    timezone = "browser";
    schemaVersion = 30;
    version = 1;
    editable = true;
    gnetId = null;
    graphTooltip = 0;
    links = [];
    style = "dark";
    tags = [];
  };

  # Main system overview dashboard
  overviewDashboard = commonDashboard // {
    title = "Homelab Overview";
    description = "Main overview dashboard for homelab infrastructure";
    tags = [ "homelab" "overview" "system" ];
    
    panels = [
      {
        id = 1;
        title = "Service Status";
        type = "stat";
        targets = [{
          expr = "up";
          legendFormat = "{{job}}";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            mappings = [{
              options = {
                "0" = { text = "Down"; color = "red"; };
                "1" = { text = "Up"; color = "green"; };
              };
              type = "value";
            }];
            thresholds = {
              mode = "absolute";
              steps = [
                { color = "red"; value = 0; }
                { color = "green"; value = 1; }
              ];
            };
          };
        };
        gridPos = { h = 8; w = 12; x = 0; y = 0; };
      }
      
      {
        id = 2;
        title = "CPU Usage";
        type = "timeseries";
        targets = [{
          expr = "100 - (avg by(instance) (irate(node_cpu_seconds_total{mode=\"idle\"}[5m])) * 100)";
          legendFormat = "CPU Usage %";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            unit = "percent";
            min = 0;
            max = 100;
            thresholds = {
              mode = "absolute";
              steps = [
                { color = "green"; value = 0; }
                { color = "yellow"; value = 70; }
                { color = "red"; value = 85; }
              ];
            };
          };
        };
        gridPos = { h = 8; w = 12; x = 12; y = 0; };
      }
      
      {
        id = 3;
        title = "Memory Usage";
        type = "timeseries";
        targets = [{
          expr = "(1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100";
          legendFormat = "Memory Usage %";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            unit = "percent";
            min = 0;
            max = 100;
            thresholds = {
              mode = "absolute";
              steps = [
                { color = "green"; value = 0; }
                { color = "yellow"; value = 70; }
                { color = "red"; value = 85; }
              ];
            };
          };
        };
        gridPos = { h = 8; w = 12; x = 0; y = 8; };
      }
      
      {
        id = 4;
        title = "Disk Usage";
        type = "timeseries";
        targets = [{
          expr = "(1 - (node_filesystem_avail_bytes{fstype!=\"tmpfs\"} / node_filesystem_size_bytes)) * 100";
          legendFormat = "{{mountpoint}}";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            unit = "percent";
            min = 0;
            max = 100;
            thresholds = {
              mode = "absolute";
              steps = [
                { color = "green"; value = 0; }
                { color = "yellow"; value = 80; }
                { color = "red"; value = 90; }
              ];
            };
          };
        };
        gridPos = { h = 8; w = 12; x = 12; y = 8; };
      }
    ];
    
    time = {
      from = "now-1h";
      to = "now";
    };
    refresh = "5s";
  };

  # Security monitoring dashboard
  securityDashboard = commonDashboard // {
    title = "Security Monitoring";
    description = "Security events and intrusion detection monitoring";
    tags = [ "security" "fail2ban" "intrusion" ];
    
    panels = [
      {
        id = 1;
        title = "Failed Login Attempts";
        type = "timeseries";
        targets = [{
          expr = "increase(fail2ban_banned_total[1h])";
          legendFormat = "{{jail}} - Bans/hour";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            unit = "short";
            thresholds = {
              mode = "absolute";
              steps = [
                { color = "green"; value = 0; }
                { color = "yellow"; value = 5; }
                { color = "red"; value = 10; }
              ];
            };
          };
        };
        gridPos = { h = 8; w = 24; x = 0; y = 0; };
      }
      
      {
        id = 2;
        title = "Security Logs";
        type = "logs";
        targets = [{
          expr = "{job=\"security\"} |~ \"(?i)fail|ban|block|deny\"";
          refId = "A";
        }];
        options = {
          showTime = true;
          sortOrder = "Descending";
        };
        gridPos = { h = 12; w = 24; x = 0; y = 8; };
      }
    ];
    
    time = {
      from = "now-24h";
      to = "now";
    };
    refresh = "30s";
  };

  # Application performance dashboard
  applicationDashboard = commonDashboard // {
    title = "Application Performance";
    description = "HTTP performance and application metrics";
    tags = [ "performance" "applications" "caddy" ];
    
    panels = [
      {
        id = 1;
        title = "HTTP Request Rate";
        type = "timeseries";
        targets = [{
          expr = "rate(caddy_http_requests_total[5m])";
          legendFormat = "{{server}} - {{method}}";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            unit = "reqps";
          };
        };
        gridPos = { h = 8; w = 12; x = 0; y = 0; };
      }
      
      {
        id = 2;
        title = "Response Time";
        type = "timeseries";
        targets = [
          {
            expr = "histogram_quantile(0.95, rate(caddy_http_request_duration_seconds_bucket[5m]))";
            legendFormat = "95th percentile";
            refId = "A";
          }
          {
            expr = "histogram_quantile(0.50, rate(caddy_http_request_duration_seconds_bucket[5m]))";
            legendFormat = "50th percentile";
            refId = "B";
          }
        ];
        fieldConfig = {
          defaults = {
            unit = "s";
          };
        };
        gridPos = { h = 8; w = 12; x = 12; y = 0; };
      }
      
      {
        id = 3;
        title = "HTTP Status Codes";
        type = "timeseries";
        targets = [{
          expr = "rate(caddy_http_requests_total[5m])";
          legendFormat = "{{status}} - {{server}}";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            unit = "reqps";
          };
        };
        gridPos = { h = 8; w = 24; x = 0; y = 8; };
      }
    ];
    
    time = {
      from = "now-1h";
      to = "now";
    };
    refresh = "15s";
  };

  # Database monitoring dashboard
  databaseDashboard = commonDashboard // {
    title = "Database Monitoring";
    description = "PostgreSQL and Redis performance monitoring";
    tags = [ "database" "postgresql" "redis" ];
    
    panels = [
      {
        id = 1;
        title = "PostgreSQL Connections";
        type = "timeseries";
        targets = [{
          expr = "pg_stat_activity_count";
          legendFormat = "Active connections";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            unit = "short";
          };
        };
        gridPos = { h = 8; w = 12; x = 0; y = 0; };
      }
      
      {
        id = 2;
        title = "Redis Memory Usage";
        type = "timeseries";
        targets = [{
          expr = "redis_memory_used_bytes";
          legendFormat = "Memory used";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            unit = "bytes";
          };
        };
        gridPos = { h = 8; w = 12; x = 12; y = 0; };
      }
      
      {
        id = 3;
        title = "Query Performance";
        type = "timeseries";
        targets = [{
          expr = "rate(pg_stat_statements_calls_total[5m])";
          legendFormat = "Queries/sec";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            unit = "ops";
          };
        };
        gridPos = { h = 8; w = 24; x = 0; y = 8; };
      }
    ];
    
    time = {
      from = "now-1h";
      to = "now";
    };
    refresh = "30s";
  };

  # Log analysis dashboard
  logsDashboard = commonDashboard // {
    title = "Log Analysis";
    description = "Centralized log analysis and monitoring";
    tags = [ "logs" "loki" "analysis" ];
    
    panels = [
      {
        id = 1;
        title = "Log Volume by Service";
        type = "timeseries";
        targets = [{
          expr = "sum by (job) (rate({job=~\".+\"}[1m]))";
          legendFormat = "{{job}}";
          refId = "A";
        }];
        fieldConfig = {
          defaults = {
            unit = "logs/sec";
          };
        };
        gridPos = { h = 8; w = 24; x = 0; y = 0; };
      }
      
      {
        id = 2;
        title = "Error Logs";
        type = "logs";
        targets = [{
          expr = "{job=~\".+\"} |~ \"(?i)error|exception|fail|critical\"";
          refId = "A";
        }];
        options = {
          showTime = true;
          sortOrder = "Descending";
          wrapLogMessage = true;
        };
        gridPos = { h = 12; w = 24; x = 0; y = 8; };
      }
    ];
    
    time = {
      from = "now-1h";
      to = "now";
    };
    refresh = "10s";
  };

in {
  config = lib.mkIf cfg.enable {
    # Main system overview dashboard
    environment.etc."grafana/dashboards/homelab-overview.json" = 
      mkDashboard "homelab-overview" overviewDashboard;

    # Security monitoring dashboard
    environment.etc."grafana/dashboards/security.json" = 
      mkDashboard "security" securityDashboard;

    # Application performance dashboard
    environment.etc."grafana/dashboards/application-performance.json" = 
      mkDashboard "application-performance" applicationDashboard;

    # Database monitoring dashboard
    environment.etc."grafana/dashboards/database-monitoring.json" = 
      mkDashboard "database-monitoring" databaseDashboard;

    # Log analysis dashboard
    environment.etc."grafana/dashboards/log-analysis.json" = 
      mkDashboard "log-analysis" logsDashboard;
  };
}