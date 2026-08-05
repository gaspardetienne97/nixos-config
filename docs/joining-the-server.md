# Joining the Minecraft server

Send this page to whoever you're inviting. It takes about five minutes.

The server isn't on the public internet — you join a small private network
first, then connect to Minecraft normally. That means there's no public address
for strangers to find, and nothing to open on anyone's router.

You need two things: **an account** (which Gaspard sends you) and **Tailscale**
(free, and it's the same app on every platform).

---

## 1. Set up your account

Gaspard sends you a link that looks like:

```
https://auth.gaspardetienne.com/if/flow/homelab-enroll-friends/?itoken=...
```

Open it and pick a username and password. That's the account you'll use for
everything — Minecraft, Jellyfin, and anything else you're given access to.

If instead you were told to just "sign in with Google", open
<https://auth.gaspardetienne.com> and use the **Continue with Google** button.

## 2. Install Tailscale

Download it for your platform from <https://tailscale.com/download>:

- **Windows / macOS** — run the installer
- **Linux** — `curl -fsSL https://tailscale.com/install.sh | sh`
- **Android / iOS** — install "Tailscale" from the store

Don't sign in yet. It will ask you to log in with Google or GitHub — **skip
that**, because this network is run by Gaspard, not by Tailscale.

## 3. Point Tailscale at the right server and log in

This is the one unusual step. You're telling Tailscale to use Gaspard's
coordination server rather than Tailscale's own.

**Windows:** open a Command Prompt and run

```
tailscale login --login-server https://vpn.gaspardetienne.com
```

**macOS / Linux:**

```
sudo tailscale up --login-server https://vpn.gaspardetienne.com
```

**Android / iOS:** open the Tailscale app, go to **Settings → Accounts**, tap
the ⋮ / gear menu and choose **Use alternate server**, then enter
`https://vpn.gaspardetienne.com`.

A browser window opens asking you to log in — use the account from step 1.
Once it says you're connected, you're on the network.

## 4. Connect to Minecraft

Open Minecraft (Java Edition), go to **Multiplayer → Add Server**, and enter:

```
nixos.ts.gaspardetienne.com
```

Give Gaspard your **exact Minecraft username** beforehand — the server uses an
allow-list, so you'll be turned away until you've been added.

That's it. Tailscale runs quietly in the background; as long as it's connected,
the server appears in your list like any other.

---

## If something doesn't work

**"Failed to connect to the server" / server shows offline**
Check Tailscale is connected (the tray or menu-bar icon should say so). On
Windows/Linux, `tailscale status` should list `nixos`.

**"You are not whitelisted on this server"**
Gaspard hasn't added your Minecraft username yet, or added a different spelling.
Send him the exact name from your Minecraft launcher.

**The login page says you're not allowed**
Your account exists but isn't in the right group. Ask Gaspard to add you.

**Tailscale keeps sending you to Tailscale's own login**
The `--login-server` part was missed. Run
`tailscale logout`, then repeat step 3 exactly.

**It worked yesterday and doesn't today**
Reconnect Tailscale. If the login expired, run the step 3 command again.

---

## What this does and doesn't do

- Your device joins a private network containing Gaspard's server. It is not a
  VPN for your general internet traffic — your browsing does not go through it,
  and your IP address is not changed.
- You can only reach what you've been granted; the network is not an open door
  to everything on the server.
- You can disconnect any time from the Tailscale app, and nothing else on your
  machine changes.
