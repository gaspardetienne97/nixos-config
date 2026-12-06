# Hermes' Baileys WhatsApp bridge, built immutably with the outbound gate.
#
# Upstream copies the bridge into $HERMES_HOME and `npm install`s it at
# runtime, which leaves both the code and the gate writable by the agent.
# Here it lives in the store, dependencies come from the pinned lockfile, and
# Hermes points `platforms.whatsapp.extra.bridge_script` at it.
{
  lib,
  buildNpmPackage,
  nodejs,
  hermesSrc,
}:
buildNpmPackage {
  pname = "hermes-whatsapp-bridge";
  version = "0-unstable-${builtins.substring 0 7 hermesSrc.rev}";
  src = "${hermesSrc}/scripts/whatsapp-bridge";

  # Tied to package-lock.json at the pinned Hermes rev; re-derive on bumps.
  npmDepsHash = "sha256-ULl15r4qIZzFx5GOArV+G21NMSrGUfA8p6ZmDJ4m0tY=";
  dontNpmBuild = true;
  # No install scripts: sharp ships prebuilt @img/* binaries, nothing else
  # needs a build step, and scripts must not reach the network anyway.
  npmRebuildFlags = [ "--ignore-scripts" ];

  patches = [ ./bridge-outbound-gate.patch ];
  postPatch = ''
    cp ${./outbound_gate.js} outbound_gate.js
    cp ${./outbound_gate.test.mjs} outbound_gate.test.mjs
  '';

  doCheck = true;
  checkPhase = ''
    runHook preCheck
    ${lib.getExe nodejs} --test outbound_gate.test.mjs
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall
    mkdir -p $out
    cp -r . $out/
    # The adapter skips `npm install` when this stamp matches package.json
    # (first 16 hex chars of its SHA-256; see plugins/platforms/whatsapp/adapter.py).
    sha256sum package.json | cut -c1-16 | tr -d '\n' > $out/node_modules/.hermes-pkg-hash
    runHook postInstall
  '';

  meta.description = "Hermes WhatsApp bridge with an owner-only outbound gate";
}
