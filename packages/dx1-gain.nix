# Headphone gain control for the TOPPING DX1 II over its vendor HID
# interface. The protocol and the known command table are documented at the
# top of dx1_gain.py.
{ writers }:

writers.writePython3Bin "dx1-gain" { flakeIgnore = [ "E501" ]; } (builtins.readFile ./dx1_gain.py)
