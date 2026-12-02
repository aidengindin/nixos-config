# Gain and volume control for the TOPPING DX1 II over its vendor HID
# interface. The protocol and the known command table are documented at the
# top of dx1ctl.py.
{ writers }:

writers.writePython3Bin "dx1ctl" { flakeIgnore = [ "E501" ]; } (builtins.readFile ./dx1ctl.py)
