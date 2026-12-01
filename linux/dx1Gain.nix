# TOPPING DX1 II headphone gain control: installs `dx1-gain` and grants the
# logged-in user access to the DAC's HID control interface.
#
# The DAC cannot report its current gain, only push changes as they happen.
# A user service (`dx1-gain watch`) records those pushes so `toggle` knows
# which way to flip. Hyprland binds Super+Ctrl+G to `dx1-gain toggle --notify`
# (linux/hypr/hyprland.lua). The wire protocol is documented in
# packages/dx1_gain.py.
{
  config,
  lib,
  customPkgs,
  ...
}:
let
  cfg = config.agindin.dx1Gain;
  inherit (lib) mkEnableOption mkIf;
in
{
  options.agindin.dx1Gain.enable = mkEnableOption "TOPPING DX1 II gain control over USB";

  config = mkIf cfg.enable {
    environment.systemPackages = [ customPkgs.dx1-gain ];

    systemd.user.services.dx1-gain-watch = {
      description = "Track TOPPING DX1 II headphone gain changes";
      wantedBy = [ "default.target" ];
      serviceConfig = {
        ExecStart = "${lib.getExe customPkgs.dx1-gain} watch";
        Restart = "always";
        RestartSec = 5;
      };
    };

    # Today the QMK rules' catch-all hidraw rule also grants this access, but
    # that is incidental. TOPPING reuses 152a:8750 across models. The script
    # matches the product name before writing, so a broad rule here is safe.
    #
    # The second rule covers the raw USB node, which TOPPING's web app needs
    # for firmware updates over WebUSB. The DAC re-enumerates into DFU mode
    # with the same 152a:8750, so one rule covers both modes.
    services.udev.extraRules = ''
      KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{idVendor}=="152a", ATTRS{idProduct}=="8750", MODE="0660", TAG+="uaccess"
      SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="152a", ATTR{idProduct}=="8750", MODE="0660", TAG+="uaccess"
    '';
  };
}
