emdashInput: final: prev:
let
  # better-sqlite3 v12.6.0 uses raw V8 C++ API (HandleScope etc.) that became
  # inline-only in V8 13.x (Electron 40 / Chromium 128). The v12.10.0 prebuilt
  # for electron-v143 was compiled against the updated headers and works correctly.
  betterSqlite3Prebuilt = prev.fetchurl {
    url = "https://github.com/WiseLibs/better-sqlite3/releases/download/v12.10.0/better-sqlite3-v12.10.0-electron-v143-linux-x64.tar.gz";
    hash = "sha256-F6EqHljIropJ4TVnSFK+Ic+9mEiNHdBf+tLRd2RDYmw=";
  };

  emdashLibs = prev.lib.makeLibraryPath (with prev; [
    glib
    nspr
    nss
    dbus
    at-spi2-atk
    at-spi2-core
    cups
    cairo
    gtk3
    pango
    libx11
    libxcomposite
    libxdamage
    libxext
    libxfixes
    libxrandr
    libgbm
    expat
    libxcb
    libxkbcommon
    systemd
    alsa-lib
  ]);
in
{
  emdash = emdashInput.packages.${final.stdenv.hostPlatform.system}.default.overrideAttrs (old: {
    nativeBuildInputs = (old.nativeBuildInputs or [ ]) ++ (with prev; [
      makeWrapper
      node-gyp
      python3
    ]);
    pnpmDeps = old.pnpmDeps.overrideAttrs (_: {
      outputHash = "sha256-SRBV1x0BGgjgX21umMgUH6en+j+rugdM2ecWZv1haC0=";
      outputHashAlgo = "sha256";
    });
    # Prepare all native modules BEFORE electron-builder packages the asar, so the
    # manifest marks each .node file as "unpacked" and Electron can load them at runtime.
    preBuild = (old.preBuild or "") + ''
      # Prepare all native modules before electron-builder packages the asar so the
      # manifest marks each .node file as "unpacked" and Electron can load them.
      #
      # better-sqlite3: uses raw V8 C++ API (HandleScope etc.) that became inline-only
      # in V8 13.x / Electron 40. Use the v12.10.0 official prebuilt for electron-v143.
      mkdir -p node_modules/better-sqlite3/build/Release
      tar -xzf ${betterSqlite3Prebuilt} -C node_modules/better-sqlite3/build/Release \
        --strip-components=2 "build/Release/better_sqlite3.node"

      # All other native modules use N-API (ABI-stable): compile from source
      for gyp in node_modules/*/binding.gyp node_modules/*/*/binding.gyp; do
        [ -f "$gyp" ] || continue
        dir=$(dirname "$gyp")
        case "$dir" in *better-sqlite3*) continue ;; esac
        echo "compiling native module: $dir"
        pushd "$dir"
        HOME=$TMPDIR node-gyp rebuild \
          --target=${prev.electron_40.version} \
          --runtime=electron \
          --nodedir=${prev.electron_40.headers} \
          --arch=x64 || echo "WARN: $dir failed, skipping"
        popd
      done
    '';
    buildPhase = prev.lib.replaceStrings
      [ "electron-builder --linux --dir" ]
      [ "electron-builder --linux --dir -c.npmRebuild=false -c.asar=false" ]
      old.buildPhase;
    postBuild = (old.postBuild or "") + ''
      if [ -d dist/linux-unpacked ] && [ ! -d release/linux-unpacked ]; then
        mkdir -p release
        mv dist/linux-unpacked release/linux-unpacked
      fi
    '';
    postInstall = (old.postInstall or "") + ''
      app="$out/share/emdash/linux-unpacked"

      # Electron looks for libEGL.so.1 but the bundled file has no version suffix
      ln -sf libEGL.so "$app/libEGL.so.1"
      ln -sf libGLESv2.so "$app/libGLESv2.so.2"

      wrapProgram $out/bin/emdash \
        --set LD_LIBRARY_PATH "${emdashLibs}:$app" \
        --add-flags "--ozone-platform=x11 --no-sandbox"
    '';
  });
}
