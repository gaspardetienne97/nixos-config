# Headscale operations

Self-hosted Tailscale coordination server, replacing the hosted service so
there is no cap on how many friends can join. Friends authenticate with the
Authentik account `homelab-invite` already gave them, and headscale enforces
`allowed_groups`, so removing someone from `friends` in Authentik cuts off
their tailnet access as well as their services.

The guide to hand to friends is `docs/joining-the-server.md`.

Config lives in `modules/system/headscale.nix`. It is registered in
`homelab.services` with `auth = "oidc"`, which gives it a Caddy vhost and
tunnel entry without a forward-auth gate — a Tailscale client cannot complete
an Authentik redirect, and headscale runs its own OIDC flow instead.

## First-time setup

1. **DNS.** Add a proxied CNAME `vpn` → `<tunnel-id>.cfargotunnel.com`, same as
   every other service.

2. **Migrate this machine onto the new tailnet.** It is currently registered
   with the hosted service (`tail0d0887.ts.net`); it has to be on the same
   tailnet as the friends who will connect to it:

   ```bash
   sudo tailscale logout
   sudo tailscale up --login-server https://vpn.gaspardetienne.com
   ```

   Do this from a local session, not over SSH via Tailscale, or the logout
   disconnects you mid-way.

3. **Move your own devices** the same way (`docs/joining-the-server.md` step 3).

4. **Check MagicDNS resolves**: `tailscale status` should list `nixos`, and
   `ping nixos.ts.gaspardetienne.com` should answer on a tailnet address.

## Adding someone

There is nothing to do in headscale. They enrol through Authentik, and the
first time they log in with `--login-server`, headscale creates their user
because their token carries a group in `modules.headscale.groups`.

For Minecraft they also need their username on the allow-list:

```nix
# systems/homelab/configuration.nix
minecraft.whitelist = {
  theirMinecraftName = "their-uuid";
};
```

```bash
curl https://api.mojang.com/users/profiles/minecraft/<name>   # to find the UUID
```

## Removing someone

Take them out of the `friends` (or `family`) group in Authentik. They keep any
currently-issued node key until it expires, so for an immediate cutoff also
delete their nodes:

```bash
sudo headscale users list
sudo headscale nodes list
sudo headscale nodes delete -i <node-id>
```

## Useful commands

```bash
sudo headscale users list          # who has enrolled
sudo headscale nodes list          # devices, their IPs and last seen
sudo headscale nodes expire -i N   # force a device to re-authenticate
journalctl -u headscale -f         # server log
```

## Notes and limits

- **Relaying uses Tailscale's public DERP servers.** Peer connections are
  direct where possible; when both ends are behind strict NAT the traffic is
  relayed through Tailscale's infrastructure (encrypted end to end — they
  cannot read it). Self-hosting a DERP server is possible later if the relayed
  path is ever too slow.
- **The hosted tailnet and this one are separate.** A device can only be on one
  at a time, which is why step 2 above is a migration rather than an addition.
- **`tailscale0` is currently a trusted firewall interface**, so anything on the
  tailnet can reach every port on this host, bypassing Caddy and Authentik. That
  was tolerable when the tailnet was only your own devices; with friends on it,
  restrict access — either drop `tailscale0` from
  `networking.firewall.trustedInterfaces` and open only what should be
  reachable, or write headscale ACLs. Worth doing before inviting anyone.
