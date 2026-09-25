# sudo-mcp: MCP server that runs `sudo` commands via a native OS password dialog.
# Source audited (2026-07-26): single tool `sudo_run`, no network code, password
# flows dialog -> sudo stdin only (never through the MCP transport or model context).
# Upstream: https://github.com/0xMH/sudo-mcp
#
# NOTE: this grants the agent arbitrary root command execution, gated by the OS
# password dialog and sudo's timestamp cache. It has no command denylist. The
# accompanying deny of `Bash(sudo *)` in the Claude settings steers the agent to
# this audited path instead of raw shell sudo.
final: prev: {
  sudo-mcp = prev.rustPlatform.buildRustPackage {
    pname = "sudo-mcp";
    version = "0.1.0-unstable-2026-07-26";

    src = prev.fetchFromGitHub {
      owner = "0xMH";
      repo = "sudo-mcp";
      rev = "ac47cc8aedfe85236baa4c5753c9d9b4f735aee1";
      hash = "sha256-OPWi6/Er3cZv03znSiL8tZgKawE97h4Ui+IbmSJH6XA=";
    };

    # Vendored deterministically from the audited lockfile (all crates.io, no git
    # deps), so no vendorHash/cargoHash to babysit on upstream bumps.
    cargoLock.lockFile = ./sudo-mcp/Cargo.lock;

    nativeBuildInputs = [ prev.makeWrapper ];

    # sudo re-execs this same binary as the SUDO_ASKPASS helper, and sudo tends to
    # sanitize PATH. Guarantee the GUI password prompt (zenity) is reachable.
    # Requires a graphical session (X/Wayland) to actually display the dialog.
    postInstall = ''
      wrapProgram $out/bin/sudo-mcp \
        --prefix PATH : ${prev.lib.makeBinPath [ prev.zenity ]}
    '';

    meta = with prev.lib; {
      description = "MCP server that runs sudo commands via a native OS password dialog";
      homepage = "https://github.com/0xMH/sudo-mcp";
      license = licenses.mit;
      mainProgram = "sudo-mcp";
      platforms = platforms.unix;
    };
  };
}
