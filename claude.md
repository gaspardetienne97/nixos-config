# NixOS Homelab Implementation Guide with Claude

This document provides a step-by-step implementation guide for transforming your NixOS homelab into a comprehensive, secure, and scalable infrastructure. Use this with Claude to implement each phase systematically.

## 📋 Prerequisites & Current State

**Your Current Setup:**

- Single NixOS server (homelab)
- Domain: gaspardetienne.com (Cloudflare managed)
- Services: Jellyfin, Nextcloud, Caddy, Authentik, Homepage, Fail2ban, Cloudflared, Immich, Arr suite, Ollama, Tailscale
- Repository: ~/nixos-config

**Implementation Strategy:**

- Phase-by-phase approach (5 phases over 5 weeks)
- Each phase builds on the previous
- Test thoroughly before proceeding
- Maintain rollback capability with NixOS generations

---

## 🚀 Phase 1: Enhanced Reverse Proxy & Routing (Week 1)

### Objectives

- Create comprehensive Caddy configuration with proper subdomain routing
- Implement security headers and SSL termination
- Configure service discovery and routing

### Step 1.1: Update Caddy Configuration

**Claude Prompt:**

```
I need to replace my current basic Caddy configuration with a comprehensive setup that routes all my services through proper subdomains. Here's my current modules/system/caddy.nix:

[PASTE YOUR CURRENT CADDY.NIX FILE]

Please help me create an enhanced version that:
1. Routes each service to its own subdomain (cloud.gaspardetienne.com, photos.gaspardetienne.com, etc.)
2. Implements proper security headers
3. Uses Cloudflare DNS-01 challenge
4. Includes forward auth integration for Authentik
5. Handles Jellyfin streaming optimization

My services and their ports:
- Homepage: 8082
- Nextcloud: 80 (with /nextcloud path)
- Immich: 2283
- Firefly: 8080
- Authentik: 9000
- Jellyfin: 8096
- Sonarr: 8989
- Radarr: 7878
- Lidarr: 8686
- Prowlar: 9696
- Transmission: 9091
```

### Step 1.2: Update Cloudflare DNS Records

**Claude Prompt:**

```
I need to create DNS records in Cloudflare for my new subdomain structure. Please provide me with:

1. A list of all DNS records I need to create
2. The exact settings for each record (type, name, content, proxy status)
3. Any specific Cloudflare settings I should configure for security/performance

My domain is gaspardetienne.com and my server's public IP is [YOUR_IP].

Services that need subdomains:
- Homepage (home or root)
- Nextcloud (cloud)
- Immich (photos)
- Firefly (finance)
- Authentik (auth)
- Jellyfin (stream)
- Monitoring (monitoring - for future Grafana)
- Protected services (sonarr, radarr, lidarr, prowlar, torrents)
```

### Step 1.3: Test and Deploy

**Commands to run:**

```bash
# Test configuration
sudo nixos-rebuild dry-build --flake ~/nixos-config

# Deploy if successful
sudo nixos-rebuild switch --flake ~/nixos-config

# Check Caddy status
sudo systemctl status caddy
journalctl -u caddy -f

# Test each subdomain
curl -I https://cloud.gaspardetienne.com
curl -I https://photos.gaspardetienne.com
```

### Step 1.4: Validation Checklist

- [ ] All services accessible via subdomains
- [ ] SSL certificates automatically generated
- [ ] Security headers present in responses
- [ ] Cloudflare tunnel routing correctly
- [ ] No broken service functionality

---

## 🔒 Phase 2: Security Hardening (Week 2)

### Objectives

- Implement comprehensive security measures
- Harden SSH and system access
- Add intrusion detection and prevention
- Enable audit logging

### Step 2.1: Create Security Module

**Claude Prompt:**

```
I need to create a comprehensive security hardening module for my NixOS homelab. Please help me create modules/system/security.nix that includes:

1. Enhanced Fail2ban configuration with custom filters
2. SSH hardening (key-only auth, fail2ban integration)
3. Kernel security parameters
4. Network security (IP forwarding, ICMP, etc.)
5. AppArmor/SELinux policies
6. Audit logging with auditd
7. Automatic security updates
8. USB device restrictions
9. Firewall hardening beyond basic rules

Current services that need protection:
- SSH (port 22)
- Caddy (ports 80, 443)
- All internal services (various ports)

I want this to be production-ready security without breaking existing functionality.
```

### Step 2.2: Update Secrets Management

**Claude Prompt:**

```
Help me audit and improve my secrets management setup. Here's my current modules/shared/secrets.nix:

[PASTE CURRENT SECRETS.NIX]

I need to:
1. Add new secrets for security features (backup passwords, monitoring tokens, etc.)
2. Implement proper secret rotation strategy
3. Ensure all services use sops-managed secrets
4. Add secrets for the new security monitoring tools

Please provide the updated configuration and a plan for migrating existing plaintext secrets.
```

### Step 2.3: Deploy and Test Security

**Commands to run:**

```bash
# Generate new SSH key if needed
ssh-keygen -t ed25519 -C "homelab-admin"

# Test SSH hardening
ssh -o PasswordAuthentication=no user@server

# Check security services
sudo systemctl status fail2ban
sudo systemctl status auditd

# Review logs
sudo journalctl -u fail2ban
sudo ausearch -m avc -ts recent
```

### Step 2.4: Security Validation

- [ ] SSH key-only authentication working
- [ ] Fail2ban detecting and blocking intrusion attempts
- [ ] Audit logs capturing security events
- [ ] Firewall rules properly restricting access
- [ ] Security headers present on all web services
- [ ] USB device restrictions in place

---

## 📊 Phase 3: Monitoring & Alerting Stack (Week 3)

### Objectives

- Deploy Prometheus/Grafana monitoring stack
- Set up comprehensive service monitoring
- Configure alerting for critical issues
- Implement log aggregation with Loki

### Step 3.1: Create Monitoring Module

**Claude Prompt:**

```
I need to create a comprehensive monitoring stack for my NixOS homelab. Please help me create modules/system/monitoring.nix that includes:

1. Prometheus with proper scrape configs for all my services
2. Grafana with PostgreSQL backend and Authentik OAuth integration
3. Alertmanager with email notifications
4. Node exporter for system metrics
5. Specific exporters for PostgreSQL, Redis, Caddy
6. Loki for log aggregation
7. Promtail for log shipping
8. Pre-configured dashboards for common services

Services to monitor:
- System resources (CPU, memory, disk, network)
- All my current services (Nextcloud, Immich, Jellyfin, etc.)
- Database performance (PostgreSQL)
- Web server metrics (Caddy)
- Security events (from fail2ban, auditd)

I want email alerts sent to my personal address (sops: `personal/email`) for critical issues.
```

### Step 3.2: Configure Service Monitoring

**Claude Prompt:**

```
Help me configure monitoring for each of my specific services. I need:

1. Prometheus scrape configs for each service
2. Custom dashboards for key services (Nextcloud, Jellyfin, Immich)
3. Alerting rules specific to each service
4. Log parsing rules for application logs

For each service, I want to monitor:
- Uptime/availability
- Response times
- Error rates
- Resource usage
- Service-specific metrics

Services: Nextcloud, Immich, Jellyfin, Firefly, Authentik, Arr suite, Transmission
```

### Step 3.3: Deploy Monitoring Stack

**Commands to run:**

```bash
# Deploy monitoring
sudo nixos-rebuild switch --flake ~/nixos-config

# Check service status
sudo systemctl status prometheus
sudo systemctl status grafana
sudo systemctl status loki

# Access Grafana
curl -I https://monitoring.gaspardetienne.com

# Test alerting
# (Temporarily stop a service to trigger alert)
```

### Step 3.4: Monitoring Validation

- [ ] Prometheus collecting metrics from all services
- [ ] Grafana dashboards showing service health
- [ ] Alertmanager sending test notifications
- [ ] Loki aggregating logs from all services
- [ ] OAuth authentication working with Authentik
- [ ] All services showing green in monitoring

---

## 💾 Phase 4: Backup & Disaster Recovery (Week 4)

### Objectives

- Implement automated backup strategy
- Create disaster recovery procedures
- Test backup restoration processes
- Set up offsite backup storage

### Step 4.1: Create Backup Module

**Claude Prompt:**

```
I need to create a comprehensive backup and disaster recovery system. Please help me create modules/system/backup.nix that includes:

1. Restic backup for all service data
2. PostgreSQL database backups
3. Configuration backups (NixOS config, secrets)
4. Automated backup verification
5. Retention policies (daily, weekly, monthly)
6. Backup monitoring and alerting

Data to backup:
- /vault/datastorage (Nextcloud data)
- /var/lib/nextcloud
- /var/lib/immich
- /var/lib/firefly-iii
- /var/lib/authentik
- /var/lib/postgresql
- /var/lib/redis
- /home/gaspard/nixos-config
- SSH keys and certificates

I want daily backups with 7 daily, 4 weekly, 12 monthly retention.
```

### Step 4.2: Create Disaster Recovery Plan

**Claude Prompt:**

```
Help me create a comprehensive disaster recovery document that includes:

1. Step-by-step server rebuild procedure
2. Service restoration priority order
3. Database restoration procedures
4. Network and DNS reconfiguration steps
5. Verification checklist to ensure full recovery
6. Recovery time objectives (RTO) and recovery point objectives (RPO)

Assume complete server failure and need to rebuild from scratch on new hardware.
```

### Step 4.3: Test Backup System

**Commands to run:**

```bash
# Manual backup test
sudo systemctl start restic-backups-homelab

# Check backup status
sudo systemctl status restic-backups-homelab

# List backups
sudo restic -r /vault/backups snapshots

# Test restore (to temporary location)
sudo restic -r /vault/backups restore latest --target /tmp/restore-test

# Verify database backup
sudo -u postgres pg_dump nextcloud > /tmp/test-nextcloud-backup.sql
```

### Step 4.4: Backup Validation

- [ ] Automated backups running successfully
- [ ] Database backups completing without errors
- [ ] Configuration backups captured
- [ ] Test restoration successful
- [ ] Backup monitoring showing healthy status
- [ ] Retention policies working correctly

---

## 🔐 Phase 5: Enhanced Authentik Integration (Week 5)

### Objectives

- Configure SSO for all compatible services
- Set up proper user groups and permissions
- Implement OAuth/OIDC where possible
- Create user management workflows

### Step 5.1: Enhanced Authentik Configuration

**Claude Prompt:**

```
I need to enhance my Authentik configuration for proper SSO integration. Help me update modules/system/authentik.nix to include:

1. PostgreSQL database configuration
2. Redis caching setup
3. Email configuration for user management
4. Custom branding and CSS
5. LDAP/OAuth provider configurations
6. User group management
7. Application integrations for each service

Services that support SSO/OAuth:
- Grafana (OAuth)
- Nextcloud (LDAP/OAuth)
- Immich (OAuth)
- Some Arr applications (basic auth proxy)

I want different permission levels:
- Admin: Full access to everything
- Family: Access to media and personal services
- Friends: Limited access to specific services
```

### Step 5.2: Configure Service Integrations

**Claude Prompt:**

```
Help me configure each service to integrate with Authentik SSO. For each service, I need:

1. Service-specific configuration changes
2. Authentik application setup (providers, applications)
3. User group mapping
4. Fallback authentication methods

Services to integrate:
1. Grafana (OAuth 2.0)
2. Nextcloud (LDAP/SAML)
3. Immich (OAuth 2.0)
4. Jellyfin (LDAP if possible)
5. Arr suite (forward auth proxy)

Provide the exact configuration changes needed for each.
```

### Step 5.3: User Management Setup

**Claude Prompt:**

```
Help me design a user management strategy for my homelab. I need:

1. User group definitions and permissions
2. Onboarding process for new users
3. Password policies and MFA setup
4. User lifecycle management (create, modify, disable)
5. Audit logging for user activities

User categories:
- Admin (me): Full access
- Family (3-4 users): Personal services + media
- Friends (occasional): Limited media access
- Service accounts: For automation/monitoring

Provide Authentik configuration and management procedures.
```

### Step 5.4: Deploy and Test SSO

**Commands to run:**

```bash
# Deploy enhanced Authentik
sudo nixos-rebuild switch --flake ~/nixos-config

# Test SSO login flow
curl -I https://auth.gaspardetienne.com

# Test service integrations
# (Login to each service via SSO)

# Check user provisioning
# (Create test user and verify access)
```

### Step 5.5: SSO Validation

- [ ] Authentik admin interface accessible
- [ ] All services integrated with SSO
- [ ] User groups and permissions working
- [ ] Test users can access appropriate services
- [ ] Admin can manage users and applications
- [ ] Audit logging capturing authentication events

---

## 🔧 Troubleshooting & Maintenance

### Common Issues and Solutions

**Claude Prompt for Issues:**

```
I'm having an issue with [SPECIFIC SERVICE/COMPONENT]. Here are the symptoms:
[DESCRIBE ISSUE]

Here are the relevant logs:
[PASTE LOGS]

Based on my NixOS homelab configuration, help me:
1. Diagnose the root cause
2. Provide step-by-step fix
3. Suggest prevention measures
4. Update configuration if needed
```

### Regular Maintenance Tasks

**Weekly Maintenance Checklist:**

- [ ] Review monitoring alerts and dashboards
- [ ] Check backup completion status
- [ ] Review security logs for unusual activity
- [ ] Update NixOS channel and rebuild
- [ ] Test one service restoration from backup
- [ ] Review user access and permissions

**Monthly Maintenance:**

- [ ] Full disaster recovery test
- [ ] Security audit and vulnerability scan
- [ ] Performance optimization review
- [ ] Documentation updates
- [ ] Backup retention policy review

### Monitoring Commands Reference

```bash
# Service status overview
sudo systemctl list-units --failed
sudo systemctl status caddy authentik nextcloud

# Resource monitoring
htop
df -h
free -h

# Log monitoring
journalctl -f
journalctl -u caddy -f
journalctl -u authentik -f

# Backup status
sudo restic -r /vault/backups snapshots
sudo systemctl status restic-backups-homelab

# Security monitoring
sudo fail2ban-client status
sudo ausearch -m avc -ts recent
```

---

## 📈 Future Scaling Considerations

### Multi-Server Architecture (Phase 6+)

**When to Scale:**

- CPU/Memory consistently >80%
- Storage approaching capacity
- Network bandwidth limitations
- Need for high availability

**Scaling Strategy:**

1. Add second server for redundancy
2. Implement load balancing
3. Migrate to distributed storage
4. Consider container orchestration

**Claude Prompt for Scaling:**

```
I'm ready to scale my homelab to multiple servers. Help me plan:

1. Multi-server architecture design
2. Service distribution strategy
3. Shared storage implementation
4. Load balancing configuration
5. Database clustering approach
6. Migration plan from single server

Current resource usage: [PROVIDE STATS]
Growth requirements: [DESCRIBE NEEDS]
```

---

## 📚 Documentation & Knowledge Base

### Configuration Documentation

Keep track of:

- Service endpoints and credentials
- Network topology and IP assignments
- Backup and recovery procedures
- User management processes
- Troubleshooting runbooks

### External Dependencies

Document:

- Cloudflare configuration
- Domain registrar settings
- External backup storage
- Third-party integrations
- Vendor contacts and support

---

## 🎯 Success Metrics

### Phase Completion Criteria

**Phase 1 - Routing:**

- All services accessible via proper subdomains
- SSL certificates working automatically
- Security headers implemented

**Phase 2 - Security:**

- SSH hardened to key-only access
- Intrusion detection active
- Security audit logs enabled

**Phase 3 - Monitoring:**

- All services monitored with alerts
- Dashboards showing service health
- Log aggregation working

**Phase 4 - Backup:**

- Automated backups running
- Restoration tested and documented
- Disaster recovery plan validated

**Phase 5 - SSO:**

- Single sign-on for all compatible services
- User management workflows established
- Access controls properly configured

### Overall Success Indicators

- **Uptime >99.5%** for critical services
- **Security incidents = 0** (detected and blocked)
- **Recovery time <4 hours** for complete failure
- **User satisfaction** with service access and performance

---

Use this document section by section with Claude to implement your homelab transformation. Each phase builds upon the previous, ensuring a stable and progressive improvement of your infrastructure.
