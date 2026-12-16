# Local transcription: Parakeet v3 (CPU) and Whisper large-v3-turbo (the P2000)
# behind a socket-activated, network-less service. Design:
# docs/plans/2026-12-15-local-transcription-gpu-design.md
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.secondBrain;

  # The server's whole Python closure comes from this pinned nixpkgs, so the
  # CUDA build of ctranslate2 (an hour; nobody caches CUDA 12.9 + sm_61) only
  # rebuilds when this pin is bumped, not on every `nix flake update`.
  # CUDA 13 dropped Pascal, hence 12.9; sm_61 is the P2000. No cuDNN: from
  # 9.12 it needs sm_75+ (nixpkgs only ships 9.27/9.20 for CUDA 12), and
  # ctranslate2 >= 4.5 rejects cuDNN 8; since 4.6.3 its Conv1D (Whisper's
  # encoder stem) has a pure-CUDA im2col+GEMM path, so cuDNN is optional.
  # One process, one nixpkgs: never mix this closure's libraries with the system's.
  # The rev is the flake's nixos-unstable as of 2026-12-15 (so everything but
  # ctranslate2 comes from cache.nixos.org).
  pinnedRev = "0bb8272318b4ca41bf0edc6224df3e3e3046b70d";
  pkgsCuda =
    import
      (builtins.fetchTarball {
        url = "https://github.com/NixOS/nixpkgs/archive/${pinnedRev}.tar.gz";
        sha256 = "sha256-S5keGWzaKpuXo9MNoIC2FfTIuTyTnx8P4NhYJMEsTLI=";
      })
      {
        system = "x86_64-linux";
        config = {
          allowUnfreePredicate =
            p:
            builtins.any (prefix: lib.hasPrefix prefix (lib.getName p)) [
              "cuda"
              "libcu"
              "libnv"
              "libnpp"
            ];
          cudaCapabilities = [ "6.1" ];
          cudaForwardCompat = false;
        };
        overlays = [
          (final: prev: {
            ctranslate2 = prev.ctranslate2.override {
              withCUDA = true;
              withCuDNN = false;
              cudaPackages = final.cudaPackages_12_9;
            };
          })
        ];
      };

  sttServer = pkgsCuda.callPackage ./tools/package.nix {
    withStt = true;
    # ffmpeg-headless/git/yt-dlp/deno come with the call; only ffmpeg is used by the server.
  };

  hf =
    repo: rev: files:
    pkgs.linkFarm "hf-${baseNameOf repo}" (
      lib.mapAttrsToList (name: hash: {
        inherit name;
        path = pkgs.fetchurl {
          url = "https://huggingface.co/${repo}/resolve/${rev}/${name}";
          inherit hash;
        };
      }) files
    );

  # onnx-asr reads config.json when present (Parakeet v3 needs its
  # features_size = 128); the int8 Parakeet files carry no external .onnx.data.
  models = {
    parakeet = hf "istupakov/parakeet-tdt-0.6b-v3-onnx" "36f28a2de19134f6ff12d6fe9da639041b92ae7f" {
      "config.json" = "sha256-e8pWE9J6avvWhbx/7QSiFudTcMXmLbHRTb2Xu9yLKc0=";
      "encoder-model.int8.onnx" = "sha256-YTnS+n4bCGCXsnfHFJcl7bq4nMfHrmSyPHQb5AVa/wk=";
      "decoder_joint-model.int8.onnx" = "sha256-7qdIPuPRowN12u3I7YPjlgyRsJiBISeg2Z0ciXdmenA=";
      "vocab.txt" = "sha256-1YVEZ56kvGrFY9H1Ret9R0vWz6Rn8KbiwdwcfTfjw10=";
    };
    vad = hf "istupakov/silero-vad-onnx" "4eb445749f1adca3812a6a971e870c7d344d733d" {
      "config.json" = "sha256-EJQDnTcMgoiVgrpzmj0cqsV1TIs6F6ZqU0IAyfcghuI=";
      "silero_vad.onnx" = "sha256-9vRAe0HgXid+f1z9m5rpV7Hf52PGB2qTRzTAtEjgmzE=";
    };
    # faster-whisper's "large-v3-turbo" (mobiuslabsgmbh/…, since renamed).
    whisper =
      hf "dropbox-dash/faster-whisper-large-v3-turbo" "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"
        {
          "config.json" = "sha256-sCU+psDTvqax4Z6RoCrP07U/RGc2Lvy1o+axbJs6m34=";
          "model.bin" = "sha256-52Yg+D1fW2nv09h+PcGAwb0h35++us/UM15eHvzAGNo=";
          "preprocessor_config.json" = "sha256-fMxixvJ2WvHztGwAybWJRCaDWgUCHIucAe7LbftUJxE=";
          "tokenizer.json" = "sha256-KXsTNyrEORYoVkT7loet08xi7ioa22DaPcJcyUwYcf0=";
          "vocabulary.json" = "sha256-xpJg8qsm1lm3w5j5orK0jtDfFsO0fXMmeC/Zy6cWkME=";
        };
  };
in
{
  options.modules.secondBrain.stt = {
    server = lib.mkOption {
      type = lib.types.package;
      readOnly = true;
      default = sttServer;
      description = "second-brain-tools built with the transcription engines (CUDA ctranslate2).";
    };
    models = lib.mkOption {
      type = lib.types.attrsOf lib.types.package;
      readOnly = true;
      default = models;
      description = "Pinned model directories (Parakeet, Silero VAD, Whisper turbo).";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.modules.nvidia.enable or false;
        message = "modules.secondBrain's transcription service expects modules.nvidia (Whisper on the P2000).";
      }
    ];

    systemd.sockets.second-brain-stt = {
      description = "Second-brain transcription socket";
      wantedBy = [ "sockets.target" ];
      socketConfig = {
        ListenStream = "/run/second-brain/stt.sock";
        Accept = true;
        # A voice note can run while a long video transcribes.
        MaxConnections = 2;
        SocketUser = "root";
        SocketGroup = config.services.hermes-agent.group;
        SocketMode = "0660";
      };
    };

    systemd.services."second-brain-stt@" = {
      description = "Second-brain transcription (one request)";
      # Instances killed by RuntimeMaxSec or the OOM killer don't pile up in
      # `systemctl --failed` (the journal keeps their logs).
      unitConfig.CollectMode = "inactive-or-failed";
      environment = {
        SB_STT_PARAKEET_DIR = "${models.parakeet}";
        SB_STT_VAD_DIR = "${models.vad}";
        SB_STT_WHISPER_DIR = "${models.whisper}";
        HF_HUB_OFFLINE = "1";
        HOME = "/tmp"; # DynamicUser has no home; any library cache lands in PrivateTmp
      };
      serviceConfig = {
        ExecStart = "${sttServer}/bin/sb-stt-serve";
        StandardInput = "socket";
        StandardOutput = "socket";
        StandardError = "journal";
        DynamicUser = true;
        # Timeouts nest: this (50 min) < the client's SB_STT_TIMEOUT (52 min) <
        # capture's terminal timeout (60 min, which also covers the download), so
        # the owner always gets the innermost, most specific error.
        # Worst case it guards: 45 min of Creole on the CPU after a CUDA failure.
        RuntimeMaxSec = "50min";
        MemoryMax = "6G";
        # Second to everything else on the box (onnxruntime and CTranslate2 use
        # every core by default).
        CPUWeight = 50;
        Nice = 5;
        # No network at all: audio from strangers never reaches the internet.
        PrivateNetwork = true;
        IPAddressDeny = "any";
        RestrictAddressFamilies = [ "AF_UNIX" ];
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        DevicePolicy = "closed";
        DeviceAllow = [
          "char-nvidiactl"
          "char-nvidia-caps"
          "char-nvidia-frontend"
          "char-nvidia-uvm"
        ];
        PrivateDevices = false; # would hide /dev/nvidia*
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectKernelLogs = true;
        ProtectControlGroups = true;
        ProtectClock = true;
        ProtectHostname = true;
        ProtectProc = "invisible";
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        # No writable+executable memory. Works with Whisper on CUDA (checked
        # 2026-12-16): ctranslate2 ships sm_61 code, so the driver's PTX JIT, which
        # would need W+X, never runs. A build without sm_61 would fail here.
        MemoryDenyWriteExecute = true;
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        SystemCallArchitectures = "native";
        SystemCallFilter = [ "@system-service" ];
        UMask = "0077";
      };
    };
  };
}
