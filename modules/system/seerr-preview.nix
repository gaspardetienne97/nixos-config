{ pkgs }:
pkgs.seerr.overrideAttrs (
  final: old: {
    version = "oidc-0aa6805";
    src = pkgs.fetchFromGitHub {
      owner = "seerr-team";
      repo = "seerr";
      rev = "0aa680565233bcfd67bfa4bce5b12f9f89f134da";
      hash = "sha256:17n1chbmvc7czr7rk3bx5xhsfpv08c42vlz9nrxf2mm79l5pm4sm";
    };
    pnpmDeps = pkgs.fetchPnpmDeps {
      inherit (final) pname version src;
      pnpm = pkgs.pnpm_10;
      fetcherVersion = 3;
      hash = "sha256-gqjz0DM0VYdFKTkoKPG9fjAwZlKeQZS1GB4wwUcwZ9M=";
    };
  }
)
