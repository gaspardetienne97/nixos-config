# camofox-browser (REST server, MIT) with the Camoucat browser it is pinned to
# (formerly Camoufox: a Firefox fork, prebuilt, MPL-2.0).
#
# Updating: bump `version` and its two hashes, then set `browserVersion` to
# BUNDLED_CAMOUFOX_RELEASE in its lib/camoufox-download.js and `model` to
# MODEL_PIN in node_modules/fpgen-js; the three only work as a set.
{
  lib,
  stdenv,
  buildNpmPackage,
  fetchFromGitHub,
  fetchurl,
  autoPatchelfHook,
  patchelfUnstable,
  makeWrapper,
  unzip,
  zstd,
  alsa-lib,
  atk,
  cairo,
  dbus,
  dbus-glib,
  fontconfig,
  freetype,
  gdk-pixbuf,
  glib,
  gtk3,
  libGL,
  libgbm,
  libpulseaudio,
  pango,
  pciutils,
  systemd,
  libx11,
  libxcb,
  libxcomposite,
  libxcursor,
  libxdamage,
  libxext,
  libxfixes,
  libxi,
  libxrandr,
  libxrender,
  libxt,
  libxtst,
  nodejs,
  util-linux,
  which,
  xorg-server,
}:
let
  version = "1.20.0";
  browserVersion = "158.0.1-beta.41";

  browser = stdenv.mkDerivation {
    pname = "camoucat";
    version = browserVersion;
    src = fetchurl {
      url = "https://github.com/daijro/camoucat/releases/download/v${browserVersion}/camoufox-${browserVersion}-lin.x86_64.zip";
      sha256 = "3f2eb1d0451fa58e45e43e55f5e6181565069791ae60c0574f0ceb1f01341c33";
    };
    nativeBuildInputs = [
      autoPatchelfHook
      patchelfUnstable # for patchelfFlags below
      unzip
    ];
    buildInputs = [
      alsa-lib
      atk
      cairo
      dbus
      dbus-glib
      fontconfig
      freetype
      gdk-pixbuf
      glib
      gtk3
      pango
      stdenv.cc.cc.lib
      libx11
      libxcb
      libxcomposite
      libxcursor
      libxdamage
      libxext
      libxfixes
      libxi
      libxrandr
      libxrender
      libxt
      libxtst
    ];
    # Opened with dlopen, so not visible to autoPatchelf.
    runtimeDependencies = [
      libGL
      libgbm
      libpulseaudio
      pciutils
      systemd
    ];
    # As nixpkgs' firefox-bin: otherwise the libraries crash when loaded.
    patchelfFlags = [ "--no-clobber-old-sections" ];
    dontStrip = true;
    # unzip exits 1 on the archive's harmless warnings.
    unpackPhase = ''
      mkdir bundle
      unzip -q "$src" -d bundle || [ $? -eq 1 ]
    '';
    installPhase = ''
      mkdir -p "$out/lib"
      mv bundle "$out/lib/camoufox"
      chmod -R u+rwX,go+rX,go-w "$out/lib/camoufox"
      chmod +x "$out/lib/camoufox/camoufox" "$out/lib/camoufox/camoufox-bin" "$out/lib/camoufox/gfxtest"
      echo '${
        builtins.toJSON {
          version = lib.head (lib.splitString "-" browserVersion);
          release = lib.last (lib.splitString "-" browserVersion);
        }
      }' > "$out/lib/camoufox/version.json"
    '';
  };

  # The fingerprint model, else downloaded on the first launch.
  model = stdenv.mkDerivation {
    name = "camofox-fingerprint-model";
    src = fetchurl {
      url = "https://github.com/scrapfly/fingerprint-generator/releases/download/model-2/2026/model-release.zip";
      sha256 = "6530b8322cdaa4ec042921c8d9a0369a0e6e0269ba636c01a7203e4a2f109936";
    };
    nativeBuildInputs = [
      unzip
      zstd
    ];
    unpackPhase = "unzip -q $src -d model";
    installPhase = ''
      mkdir "$out"
      find model -name '*.zst' -exec cp {} "$out" \;
      zstd -d "$out/values.dat.zst" -o "$out/values.dat"
      sha256sum "$src" | cut -d' ' -f1 > "$out/.pinned-model"
    '';
  };
in
buildNpmPackage {
  pname = "camofox-browser";
  inherit version nodejs;
  src = fetchFromGitHub {
    owner = "jo-inc";
    repo = "camofox-browser";
    rev = "v${version}";
    hash = "sha256-bfr2BH5zT9IvasDwwm20GQtSG0mldtFiVxLVfSRaO+U=";
  };
  npmDepsHash = "sha256-ASjuI+od9i243PfJxKDVRYqNWxuUDltxJoBK2VvNt9U=";
  # Install scripts only download the browser; better-sqlite3 ships its binary.
  npmFlags = [ "--ignore-scripts" ];
  dontBuild = true; # its Makefile downloads the browser
  nativeBuildInputs = [ makeWrapper ];

  postInstall = ''
    makeWrapper ${lib.getExe nodejs} "$out/bin/camofox-server" \
      --add-flags "$out/lib/node_modules/@askjo/camofox-browser/server.js" \
      --set CAMOUFOX_EXECUTABLE ${browser}/lib/camoufox/camoufox-bin \
      --set CAMOUFOX_FPGEN_DATA ${model} \
      --prefix PATH : ${
        lib.makeBinPath [
          util-linux
          which
          xorg-server
        ]
      }
  '';

  passthru = { inherit browser model; };

  meta = {
    description = "Browser server for AI agents, on the Camoucat (formerly Camoufox) browser";
    homepage = "https://github.com/jo-inc/camofox-browser";
    license = lib.licenses.mit;
    mainProgram = "camofox-server";
    platforms = [ "x86_64-linux" ];
  };
}
