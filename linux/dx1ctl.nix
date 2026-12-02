# TOPPING DX1 II control: installs `dx1ctl` (headphone gain and volume) and
# grants the logged-in user access to the DAC's HID control interface and
# raw USB node.
#
# The DAC cannot report its current gain, only push changes as they happen.
# A user service (`dx1ctl watch`) records those pushes so `dx1ctl gain
# toggle` knows which way to flip. Hyprland binds Super+Ctrl+G to
# `dx1ctl gain toggle --notify` (linux/hypr/hyprland.lua). With the DIY shell,
# the volume keys drive the DAC's own volume when it is the default output
# (linux/hyprland/scripts/volume.sh). The wire protocol is documented in
# packages/dx1ctl.py.
{
  config,
  lib,
  pkgs,
  customPkgs,
  ...
}:
let
  cfg = config.agindin.dx1ctl;
  inherit (lib) mkEnableOption mkIf;
in
{
  options.agindin.dx1ctl.enable = mkEnableOption "TOPPING DX1 II gain and volume control over USB";

  config = mkIf cfg.enable {
    environment.systemPackages = [ customPkgs.dx1ctl ];

    systemd.user.services.dx1ctl-watch = {
      description = "Track TOPPING DX1 II headphone gain changes";
      wantedBy = [ "default.target" ];
      serviceConfig = {
        ExecStart = "${lib.getExe customPkgs.dx1ctl} watch";
        Restart = "always";
        RestartSec = 5;
      };
    };

    # The first rule covers the HID control interface. Today the QMK rules'
    # catch-all hidraw rule also grants this access, but that is incidental.
    # TOPPING reuses 152a:8750 across models. dx1ctl matches the product name
    # before writing, so a broad rule here is safe.
    #
    # The second rule covers the raw USB node, which TOPPING's web app needs
    # for firmware updates over WebUSB. The DAC re-enumerates into DFU mode
    # with the same 152a:8750, so one rule covers both modes.
    #
    # These must sort before systemd's 73-seat-late.rules, which turns the
    # uaccess tag into an ACL for the seat user. services.udev.extraRules
    # lands in 99-local.rules, after that step, where the tag does nothing.
    services.udev.packages = [
      (pkgs.writeTextDir "lib/udev/rules.d/70-topping-dx1.rules" ''
        KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{idVendor}=="152a", ATTRS{idProduct}=="8750", MODE="0660", TAG+="uaccess"
        SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="152a", ATTR{idProduct}=="8750", MODE="0660", TAG+="uaccess"
      '')
    ];
  };
}
