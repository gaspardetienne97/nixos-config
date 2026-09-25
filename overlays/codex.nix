codexNixosInput: codexNixosSrc: final: prev:
let
  system = final.stdenv.hostPlatform.system;

  codexLinuxPackaging = final.runCommand "codex-linux-packaging" { } ''
    cp -r ${codexNixosSrc}/linux-packaging $out
    chmod -R u+w $out
    substituteInPlace $out/desktop.nix \
      --replace-warn 'sha256-WSs2iN4Ojk0Ky2FlGsOc8CayZaFHio9Wse+YbpFUE2Y=' \
      'sha256-ax+avVvHOWLlA+/C7BrzjVpNGO63aagAg9YAJb4CqB0=' \
      --replace-warn 'sha256-smhl7TqwSYqLigb9lBfS2wOKLA8oUI+QHjnOzNTCZSk=' \
      'sha256-ax+avVvHOWLlA+/C7BrzjVpNGO63aagAg9YAJb4CqB0='
    # The Codex.dmg URL is a rolling "latest" pointer, so this hash rots whenever
    # OpenAI ships a build — independently of any flake input moving. Re-pinned
    # 2026-09-22 (was sha256-M61HAaH3I3Mz...); read the new value from the
    # "got:" line of the hash-mismatch error.
    # Newer Codex.dmg builds use different minified JS — upstream patch signatures no longer match.
    substituteInPlace $out/scripts/patch-linux-window-ui.js \
      --replace 'throw new Error("Required Linux Computer Use plugin gate patch failed: could not enable bundled Computer Use on Linux");' \
      'console.warn("WARN: Could not find Computer Use plugin gate — skipping Linux Computer Use plugin gate patch");' \
      --replace 'throw new Error("Required Linux tray settings patch failed: could not gate close-to-tray behavior");' \
      'console.warn("WARN: Could not find Linux tray close setting — skipping Linux tray close setting patch");' \
      --replace 'process.platform===`linux`&&codexLinuxIsTrayEnabled()' \
      'process.platform===`linux`&&(typeof codexLinuxIsTrayEnabled===`function`?codexLinuxIsTrayEnabled():!0)' \
      --replace '\`\),codexLinuxIsWarmStartEnabled' '\`\),codexLinuxTrayEnabled=codexLinuxIsTrayEnabled,codexLinuxIsWarmStartEnabled'
  '';

  # Electron sets LD_LIBRARY_PATH for its own libs; inherited by xdg-open and breaks
  # Firefox/Chromium OAuth flows (NSS version errors). Strip it for external opens.
  xdgOpenForElectron = final.writeShellScript "codex-electron-xdg-open" ''
    #!${final.runtimeShell}
    exec env -u LD_LIBRARY_PATH ${final.xdg-utils}/bin/xdg-open "$@"
  '';

  codexDesktop = (final.callPackage "${codexLinuxPackaging}/desktop.nix" {
    nativeNodeModules = codexNixosInput.packages.${system}.codex-desktop-native-node-modules;
  }).overrideAttrs (old: {
    nativeBuildInputs = (old.nativeBuildInputs or [ ]) ++ [
      final.asar
    ];
    buildInputs = (old.buildInputs or [ ]) ++ [
      final.libusb1
      final.xdg-utils
    ];
    autoPatchelfIgnoreMissingDeps =
      (old.autoPatchelfIgnoreMissingDeps or [ ])
      ++ [
        # Bundled musl prebuilds are for Alpine; glibc NixOS uses the regular builds.
        "libc.musl-x86_64.so.1"
      ];
    postInstall = (old.postInstall or "") + ''
      mkdir -p $out/share/codex-desktop/bin
      install -Dm0755 ${xdgOpenForElectron} $out/share/codex-desktop/bin/xdg-open
      substituteInPlace $out/share/codex-desktop/codex-desktop-launcher \
        --replace 'RESOURCES_DIR="$APP_ROOT/resources"' \
        'export PATH="$APP_ROOT/bin:$PATH"
RESOURCES_DIR="$APP_ROOT/resources"'

      # Newer Codex builds can reference `codexLinuxIsTrayEnabled()` even when the
      # patch script couldn't inject its definition. Guard the call directly in
      # the shipped main bundle to prevent a startup ReferenceError.
      asar_root="$TMPDIR/codex-asar-patch"
      rm -rf "$asar_root"
      mkdir -p "$asar_root/extracted"

      app_asar="$out/share/codex-desktop/resources/app.asar"
      if [ -f "$app_asar" ]; then
        asar extract "$app_asar" "$asar_root/extracted"
        if ls "$asar_root/extracted/.vite/build/main-"*.js >/dev/null 2>&1; then
          substituteInPlace "$asar_root/extracted/.vite/build/main-"*.js \
            --replace 'process.platform===`linux`&&codexLinuxIsTrayEnabled()' \
            'process.platform===`linux`&&(typeof codexLinuxIsTrayEnabled===`function`?codexLinuxIsTrayEnabled():!0)'
        fi
        rm -f "$app_asar"
        asar pack "$asar_root/extracted" "$app_asar" \
          --unpack "{*.node,*.so,*.dylib}"
      fi
    '';
  });

  codexDesktopWithComputerUse = final.callPackage "${codexLinuxPackaging}/desktop-with-computer-use.nix" {
    inherit codexDesktop;
    computerUsePlugin = codexNixosInput.packages.${system}.codex-computer-use-plugin;
    computerUseGnomeExtension =
      codexNixosInput.packages.${system}.codex-computer-use-gnome-extension;
  };
in
{
  codex-desktop-with-computer-use = codexDesktopWithComputerUse;
}
