# NVIDIA Quadro P2000 (Pascal, sm_61, 5 GB) for compute only: Ollama (Vulkan)
# and the second-brain transcription service (CUDA 12.9). The Intel iGPU stays
# the console. NVIDIA's 590+ drivers dropped Pascal; 580 is its legacy branch.
{
  config,
  lib,
  ...
}:
{
  options.modules.nvidia.enable = lib.mkEnableOption "the NVIDIA P2000 (legacy 580 driver, compute only)";

  config = lib.mkIf config.modules.nvidia.enable {
    services.xserver.videoDrivers = [ "nvidia" ]; # loads the module headless; blacklists nouveau
    hardware.graphics.enable = true;
    hardware.nvidia = {
      package = config.boot.kernelPackages.nvidiaPackages.legacy_580;
      open = false; # the open kernel modules need Turing or newer
      modesetting.enable = true;
      nvidiaSettings = false;
      # Keeps the card initialised: each transcription request skips the wake-up.
      nvidiaPersistenced = true;
    };
    # The sandboxed services can't load it on demand (nvidia-modprobe is setuid).
    boot.kernelModules = [ "nvidia_uvm" ];
  };
}
