# TOPPING DX1 II headphone gain control: installs `dx1-gain` and grants the
# logged-in user access to the DAC's HID control interface.
#
# Hyprland binds Super+Ctrl+G to `dx1-gain toggle --notify`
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

    # Today the QMK rules' catch-all hidraw rule also grants this access, but
    # that is incidental. TOPPING reuses 152a:8750 across models. The script
    # matches the product name before writing, so a broad rule here is safe.
    services.udev.extraRules = ''
      KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{idVendor}=="152a", ATTRS{idProduct}=="8750", MODE="0660", TAG+="uaccess"
    '';
  };
}
