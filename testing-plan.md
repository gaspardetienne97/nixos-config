# Homelab Infrastructure Testing Plan

This comprehensive testing guide validates all components of the 5-phase homelab transformation, from basic connectivity to advanced security features.

## 📋 Overview

### Test Environment Context
- **Domain:** gaspardetienne.com (Cloudflare managed)
- **Server:** Single NixOS homelab server
- **Configuration:** ~/nixos-config with Nix Flakes
- **Architecture:** All services running on single host with Caddy reverse proxy

### Testing Prerequisites
1. **Access Requirements:**
   - SSH access to the homelab server
   - Admin credentials for Authentik (`auth.gaspardetienne.com`)
   - Domain admin access via Cloudflare dashboard
   - Email access for alert testing

2. **Testing Tools:**
   - `curl` for HTTP endpoint testing
   - `nmap` for port scanning
   - `systemctl` for service status checks
   - `journalctl` for log analysis
   - Web browser for UI testing

3. **Expected State:**
   - All 5 phases implemented and active
   - Services accessible via subdomains
   - SSO working across all compatible services
   - Monitoring, backup, and security systems operational

## 🔧 Phase 1: Enhanced Reverse Proxy Testing

### 1.1 Basic Connectivity Tests

```bash
# Test HTTP to HTTPS redirect
curl -I http://gaspardetienne.com
# Expected: 301/302 redirect to https://

# Test main domain SSL
curl -I https://gaspardetienne.com
# Expected: 200 OK with security headers

# Test all subdomains SSL
for subdomain in home cloud photos finance auth stream monitoring; do
  echo "Testing $subdomain.gaspardetienne.com"
  curl -I https://$subdomain.gaspardetienne.com
  echo "---"
done
# Expected: All return 200 OK or 401/403 (for auth-protected services)
```

### 1.2 Security Headers Validation

```bash
# Test security headers on main domain
curl -I https://gaspardetienne.com | grep -E "(Strict-Transport-Security|X-Frame-Options|X-Content-Type-Options|Content-Security-Policy)"

# Test security headers on each service
for subdomain in home cloud photos finance auth stream monitoring; do
  echo "=== Security Headers for $subdomain.gaspardetienne.com ==="
  curl -I https://$subdomain.gaspardetienne.com | grep -E "(Strict-Transport-Security|X-Frame-Options|X-Content-Type-Options|Content-Security-Policy)"
  echo ""
done
```

**Expected Headers:**
- `Strict-Transport-Security: max-age=31536000; includeSubDomains; preload`
- `X-Frame-Options: SAMEORIGIN`
- `X-Content-Type-Options: nosniff`
- `Content-Security-Policy: default-src 'self'...`

### 1.3 Service Routing Tests

```bash
# Test service accessibility
services=(
  "gaspardetienne.com:3000"           # Personal website
  "home.gaspardetienne.com:8082"      # Homepage
  "cloud.gaspardetienne.com:NA"       # Nextcloud (PHP-FPM)
  "photos.gaspardetienne.com:2283"    # Immich
  "finance.gaspardetienne.com:8080"   # Firefly III
  "auth.gaspardetienne.com:9000"      # Authentik
  "stream.gaspardetienne.com:8096"    # Jellyfin
  "monitoring.gaspardetienne.com:3001" # Grafana
)

for service in "${services[@]}"; do
  domain=$(echo $service | cut -d: -f1)
  echo "Testing routing for $domain"
  curl -s -o /dev/null -w "%{http_code} %{time_total}s\n" https://$domain
done
```

### 1.4 Caddy Admin API Tests

```bash
# Test Caddy admin API (internal)
curl http://localhost:2019/config/
# Expected: JSON configuration dump

# Test Caddy metrics endpoint
curl http://localhost:2019/metrics
# Expected: Prometheus metrics format
```

## 🔒 Phase 2: Security Hardening Testing

### 2.1 SSH Security Tests

```bash
# Test SSH configuration
ssh -o PreferredAuthentications=password user@server
# Expected: Permission denied (password auth disabled)

# Test SSH key authentication
ssh user@server "echo 'SSH key auth working'"
# Expected: Successful connection

# Test SSH hardening
ssh -v user@server 2>&1 | grep -E "(cipher|mac|kex)"
# Expected: Only secure algorithms listed
```

### 2.2 Fail2ban Testing

```bash
# Check Fail2ban status
sudo fail2ban-client status
# Expected: List of active jails

# Check individual jail status
sudo fail2ban-client status sshd
sudo fail2ban-client status caddy-limit
sudo fail2ban-client status authentik

# Test ban functionality (be careful!)
# Simulate failed SSH attempts from test IP
# for i in {1..6}; do ssh invalid@server; done
# Then check: sudo fail2ban-client status sshd
```

### 2.3 Firewall Tests

```bash
# Test open ports
sudo nmap -sS localhost
# Expected: Only 22 (SSH), 80 (HTTP), 443 (HTTPS), 2019 (Caddy admin)

# Test external port scan
nmap -sS gaspardetienne.com
# Expected: Only 22, 80, 443 open

# Test internal service ports (should be blocked externally)
nmap -p 9000,3001,8082,2283 gaspardetienne.com
# Expected: All filtered/closed
```

### 2.4 Security Monitoring Tests

```bash
# Check auditd is running
sudo systemctl status auditd
# Expected: Active (running)

# Check security log collection
sudo journalctl -u auditd --since "1 hour ago"
# Expected: Audit entries present

# Test security event logging
sudo ausearch -m SYSCALL -ts recent
# Expected: System call audit entries
```

## 📊 Phase 3: Monitoring & Alerting Testing

### 3.1 Prometheus Tests

```bash
# Test Prometheus accessibility
curl http://localhost:9090/api/v1/status/config
# Expected: JSON configuration

# Test Prometheus targets
curl http://localhost:9090/api/v1/targets
# Expected: All targets UP

# Test key metrics
curl 'http://localhost:9090/api/v1/query?query=up'
curl 'http://localhost:9090/api/v1/query?query=node_cpu_seconds_total'
curl 'http://localhost:9090/api/v1/query?query=fail2ban_banned_total'
# Expected: Metric data returned
```

### 3.2 Grafana Tests

```bash
# Test Grafana API
curl http://localhost:3001/api/health
# Expected: {"database": "ok", "version": "..."}

# Test Grafana through Caddy
curl -I https://monitoring.gaspardetienne.com
# Expected: 200 OK or redirect to auth

# Test OAuth integration (manual)
# 1. Navigate to https://monitoring.gaspardetienne.com
# 2. Click "Sign in with Authentik"
# 3. Authenticate with Authentik
# 4. Verify access to dashboards
```

### 3.3 Loki & Promtail Tests

```bash
# Test Loki API
curl http://localhost:3100/ready
# Expected: ready

# Test log ingestion
curl http://localhost:3100/api/v1/label
# Expected: JSON with label names

# Test Promtail
sudo systemctl status promtail
# Expected: Active (running)

# Test log query
curl -G 'http://localhost:3100/loki/api/v1/query' \
  --data-urlencode 'query={job="systemd-journal"}' \
  --data-urlencode 'time='"$(date -d '1 hour ago' +%s)000000000"
# Expected: Log entries returned
```

### 3.4 Alerting Tests

```bash
# Test Alertmanager
curl http://localhost:9093/api/v1/status
# Expected: JSON status

# Test alert rules
curl http://localhost:9090/api/v1/rules
# Expected: Alert rules configuration

# Trigger test alert (manual)
# 1. Stop a monitored service: sudo systemctl stop caddy
# 2. Wait 2-3 minutes
# 3. Check alerts: curl http://localhost:9093/api/v1/alerts
# 4. Check email for alert notification
# 5. Restart service: sudo systemctl start caddy
```

### 3.5 Dashboard Tests

**Manual Dashboard Validation:**
1. Access Grafana at `https://monitoring.gaspardetienne.com`
2. Verify these dashboards exist and show data:
   - Homelab Overview
   - Security Monitoring
   - Application Performance
   - Database Performance
   - Log Analysis
   - Backup Monitoring

## 💾 Phase 4: Backup & Disaster Recovery Testing

### 4.1 Backup Service Tests

```bash
# Check backup services
sudo systemctl status backup-homelab
sudo systemctl status backup-databases
sudo systemctl status backup-verify
# Expected: All active/completed successfully

# Check backup repository
sudo restic -r /vault/backups snapshots
# Expected: List of snapshots

# Check backup metrics
curl 'http://localhost:9200/metrics' | grep backup
# Expected: Backup metrics available
```

### 4.2 Database Backup Tests

```bash
# Check database backup files
sudo ls -la /vault/backups/databases/
# Expected: Recent .sql.gz files for each database

# Test database backup restoration (on test system)
# 1. Create test database
# 2. Restore from backup
# 3. Verify data integrity
```

### 4.3 Backup Verification Tests

```bash
# Run manual backup verification
sudo /etc/nixos/scripts/verify-backups.sh
# Expected: All verifications pass

# Check backup verification logs
sudo journalctl -u backup-verify --since "1 day ago"
# Expected: Successful verification entries
```

### 4.4 Disaster Recovery Testing

**Disaster Recovery Simulation (Test Environment Only):**
1. **Data Loss Simulation:**
   ```bash
   # Stop all services
   sudo systemctl stop authentik nextcloud immich firefly-iii
   
   # Simulate data corruption (test environment only!)
   # sudo rm -rf /var/lib/authentik/test-file
   ```

2. **Recovery Process:**
   ```bash
   # Restore from latest backup
   sudo restic -r /vault/backups restore latest --target /tmp/restore-test
   
   # Verify restored data
   sudo ls -la /tmp/restore-test/
   ```

3. **RTO/RPO Validation:**
   - Measure restoration time (should be < 4 hours)
   - Check data loss (should be < 24 hours)

## 🔐 Phase 5: SSO Integration Testing

### 5.1 Authentik Core Tests

```bash
# Test Authentik API
curl http://localhost:9000/api/v3/core/applications/ \
  -H "Authorization: Bearer $AUTHENTIK_TOKEN"
# Expected: JSON application list

# Test Authentik health
curl http://localhost:9000/-/health/ready/
# Expected: Health check response
```

### 5.2 OAuth Provider Tests

```bash
# Check OAuth providers configuration
curl http://localhost:9000/api/v3/providers/oauth2/ \
  -H "Authorization: Bearer $AUTHENTIK_TOKEN"
# Expected: OAuth providers list including grafana, nextcloud, immich, homepage
```

### 5.3 SSO Integration Tests

**Manual SSO Testing:**

1. **Grafana SSO Test:**
   - Navigate to `https://monitoring.gaspardetienne.com`
   - Click "Sign in with Authentik"
   - Authenticate with test user
   - Verify dashboard access based on user groups

2. **Nextcloud SSO Test:**
   - Navigate to `https://cloud.gaspardetienne.com`
   - Look for "Login with Authentik" option
   - Test authentication flow
   - Verify file access

3. **Forward Auth Test (Protected Services):**
   - Navigate to `https://sonarr.gaspardetienne.com`
   - Should redirect to Authentik for authentication
   - After auth, should access service
   - Test with multiple protected services

### 5.4 User Management Tests

**Manual User Management Testing:**
1. **Create Test User:**
   - Access Authentik admin at `https://auth.gaspardetienne.com/if/admin/`
   - Create new test user
   - Assign to appropriate groups

2. **Test Group Permissions:**
   - Test access with different group memberships
   - Verify role-based access in Grafana
   - Test service-specific permissions

3. **MFA Testing:**
   - Enable TOTP for test user
   - Test login with MFA requirement
   - Verify backup codes functionality

## 🌐 End-to-End Integration Tests

### Full Service Stack Test

```bash
#!/bin/bash
# Complete service stack test script

echo "=== Full Homelab Service Stack Test ==="

# 1. Basic connectivity
echo "1. Testing basic connectivity..."
services=("gaspardetienne.com" "home.gaspardetienne.com" "cloud.gaspardetienne.com" "photos.gaspardetienne.com" "finance.gaspardetienne.com" "auth.gaspardetienne.com" "stream.gaspardetienne.com" "monitoring.gaspardetienne.com")

for service in "${services[@]}"; do
  status=$(curl -s -o /dev/null -w "%{http_code}" https://$service)
  if [[ $status -eq 200 || $status -eq 401 || $status -eq 403 ]]; then
    echo "✅ $service: $status"
  else
    echo "❌ $service: $status"
  fi
done

# 2. Internal services
echo "2. Testing internal services..."
internal_services=("prometheus:9090" "grafana:3001" "loki:3100" "authentik:9000")

for service in "${internal_services[@]}"; do
  name=$(echo $service | cut -d: -f1)
  port=$(echo $service | cut -d: -f2)
  if curl -s --connect-timeout 5 http://localhost:$port/health > /dev/null 2>&1 || 
     curl -s --connect-timeout 5 http://localhost:$port/ > /dev/null 2>&1; then
    echo "✅ $name (port $port): reachable"
  else
    echo "❌ $name (port $port): unreachable"
  fi
done

# 3. Database connectivity
echo "3. Testing database connectivity..."
if sudo -u postgres psql -c '\l' > /dev/null 2>&1; then
  echo "✅ PostgreSQL: accessible"
else
  echo "❌ PostgreSQL: not accessible"
fi

if redis-cli ping > /dev/null 2>&1; then
  echo "✅ Redis: accessible"
else
  echo "❌ Redis: not accessible"
fi

# 4. Backup system
echo "4. Testing backup system..."
if [[ -d "/vault/backups" ]] && [[ $(sudo restic -r /vault/backups snapshots | wc -l) -gt 1 ]]; then
  echo "✅ Backup repository: has snapshots"
else
  echo "❌ Backup repository: no snapshots or not accessible"
fi

# 5. Security services
echo "5. Testing security services..."
if sudo fail2ban-client status > /dev/null 2>&1; then
  echo "✅ Fail2ban: active"
else
  echo "❌ Fail2ban: not active"
fi

if sudo systemctl is-active auditd > /dev/null 2>&1; then
  echo "✅ Auditd: active"
else
  echo "❌ Auditd: not active"
fi

echo "=== Test Complete ==="
```

## 🚨 Alert Testing Scenarios

### Manual Alert Testing

1. **High CPU Alert Test:**
   ```bash
   # Generate CPU load
   stress --cpu 4 --timeout 300s &
   # Wait 5-10 minutes, check for alert email
   ```

2. **Service Down Alert Test:**
   ```bash
   # Stop critical service
   sudo systemctl stop caddy
   # Wait 2 minutes, check for alert
   # Restart service
   sudo systemctl start caddy
   ```

3. **Security Alert Test:**
   ```bash
   # Trigger multiple SSH failures (safely)
   # Check fail2ban logs and email alerts
   sudo journalctl -u fail2ban -f
   ```

4. **Backup Failure Test:**
   ```bash
   # Simulate backup failure
   sudo systemctl stop backup-homelab
   # Wait for scheduled backup time
   # Check for backup failure alerts
   ```

## 📋 Test Checklist

### Pre-Test Setup
- [ ] SSH access to homelab server confirmed
- [ ] Admin access to Authentik confirmed
- [ ] Email access for alert testing confirmed
- [ ] Test user account created in Authentik
- [ ] Testing tools installed and available

### Phase 1 - Reverse Proxy
- [ ] All subdomains resolve and respond
- [ ] HTTPS certificates valid for all domains
- [ ] Security headers present on all services
- [ ] HTTP to HTTPS redirect working
- [ ] Caddy admin API accessible
- [ ] Service routing correct (proper backend services)

### Phase 2 - Security
- [ ] SSH password authentication disabled
- [ ] SSH key authentication working
- [ ] Fail2ban active with all jails
- [ ] Firewall properly configured
- [ ] Only required ports open externally
- [ ] Audit logging functional
- [ ] Security monitoring collecting data

### Phase 3 - Monitoring
- [ ] Prometheus collecting metrics from all targets
- [ ] Grafana accessible with all dashboards
- [ ] Loki collecting logs from all sources
- [ ] Alertmanager sending email notifications
- [ ] All monitoring dashboards showing data
- [ ] Alert rules triggering correctly

### Phase 4 - Backup
- [ ] Backup services running successfully
- [ ] Database backups completing
- [ ] Backup verification passing
- [ ] Backup metrics being collected
- [ ] Restoration process tested
- [ ] RTO/RPO requirements met

### Phase 5 - SSO
- [ ] Authentik core service functional
- [ ] OAuth providers configured for all services
- [ ] SSO working for Grafana
- [ ] SSO working for compatible services
- [ ] Forward auth protecting admin services
- [ ] User groups and permissions working
- [ ] MFA functional for test users

### Integration Testing
- [ ] All services accessible via intended URLs
- [ ] Service interdependencies working
- [ ] Cross-service authentication functional
- [ ] Monitoring covering all components
- [ ] Backup covering all critical data
- [ ] Security policies applied consistently

## 🐛 Troubleshooting Guide

### Common Issues and Solutions

1. **Service Not Accessible:**
   ```bash
   # Check service status
   sudo systemctl status [service-name]
   
   # Check service logs
   sudo journalctl -u [service-name] -f
   
   # Check Caddy routing
   curl http://localhost:2019/config/apps/http/servers
   ```

2. **SSL Certificate Issues:**
   ```bash
   # Check certificate status
   curl -I https://[domain] | grep -i cert
   
   # Check Caddy logs for ACME
   sudo journalctl -u caddy | grep -i acme
   ```

3. **Authentication Issues:**
   ```bash
   # Check Authentik logs
   sudo journalctl -u authentik -f
   
   # Check OAuth provider configuration
   curl -H "Authorization: Bearer $TOKEN" \
     http://localhost:9000/api/v3/providers/oauth2/
   ```

4. **Monitoring Data Missing:**
   ```bash
   # Check Prometheus targets
   curl http://localhost:9090/api/v1/targets
   
   # Check specific metric
   curl 'http://localhost:9090/api/v1/query?query=[metric_name]'
   ```

5. **Backup Failures:**
   ```bash
   # Check backup service logs
   sudo journalctl -u backup-homelab -f
   
   # Test manual backup
   sudo restic -r /vault/backups backup /test/path
   ```

## 📅 Regular Testing Schedule

### Daily (Automated)
- Service health checks
- Basic connectivity tests
- Backup verification

### Weekly (Manual)
- Full service stack test
- Security scan
- Performance baseline check
- Backup restoration test (small dataset)

### Monthly (Comprehensive)
- Complete disaster recovery simulation
- Security penetration testing
- Alert testing for all scenarios
- Documentation updates

### Quarterly (Full Audit)
- Complete infrastructure review
- Security audit with external tools
- Performance optimization review
- Disaster recovery plan update

---

**Testing Environment Notes:**
- Always test destructive operations in a non-production environment first
- Keep backups before running any tests that modify data
- Document any issues found and their resolutions
- Update this testing plan as the infrastructure evolves

**Emergency Contacts:**
- Primary Admin: the owner (address in sops, `personal/email`)
- Infrastructure Documentation: /home/gaspard/nixos-config/README.md
- Implementation Guide: /home/gaspard/nixos-config/claude.md