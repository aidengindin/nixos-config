"""Get or set the headphone gain of a TOPPING DX1 II over USB.

Usage: dx1-gain [get|low|high|toggle] [--notify]

  get      print the current gain (default)
  low      switch to low gain
  high     switch to high gain
  toggle   flip between low and high
  --notify also show the result (or error) as a desktop notification

The DX1 II only exposes gain on its IR remote and in TOPPING's Chromium-only
web app (https://home.toppingaudio.com). Both talk to the same vendor HID
control interface, which this script drives directly through hidraw.

Protocol
--------
The protocol below was taken from the web app's JavaScript, which matches the
device by vendor 0x152a, product 0x8750 and product name "DX1 II", and
confirmed against a DX1 II reporting bcdDevice 2.83. TOPPING shares product
ID 0x8750 across several models (DX5 II, E50 II, D900, DX9 Discrete), whose
command tables differ, so the device is matched by name too.

USB interface 4 is a HID interface with an 8-bit vendor report descriptor:
16-byte input and output reports and no report IDs. Interface 3 is the
firmware-update (DFU) interface; never write to it.

Every message, in both directions, is one 16-byte frame:

    offset  0   1   2     3      4    5   6     7 .. 10      11 12     13 14  15
           22  33  type  total  cur  cmd(BE)  value(BE,u32)  crc(BE)  66 77  00

  type   0x10 = read (value is ignored, send 0), 0x20 = write.
         The device replies with type 0x20 to both.
  total  number of frames in this message. Every setting is 1.
  cur    frame index. The web app sends 1 for single-frame commands.
  crc    CRC-16/MODBUS (poly 0xa001 reflected, init 0xffff) over bytes
         2..10 (type through value). Replies carry it. The device also
         accepts 00 00 from the host. This script always sends a real CRC.

Writing to hidraw for a device without report IDs requires a leading 0x00
report-number byte, which the kernel strips, so a write is 17 bytes.

A write is acknowledged by an echo of the new value. A read is answered with
the current value. The device also sends unsolicited frames, for example a
heartbeat (cmd 0x111a, value 1) about once a second, plus all-zero reports and
a frame whenever a setting changes on the device or remote. Match replies on
the command ID and ignore the rest.

Commands
--------
DX1 II commands as named in the web app. Only 0x7500 has been exercised
against real hardware. The meanings and ranges of the others are taken from
the web app's handling of them, and a few are unclear:

  0x7100  state            1 = working, 2 = standby (write)
  0x7200  mute             0/1
  0x7300  pcm filter       0..7
  0x7400  output switch    0..2
  0x7500  high gain        0 = low, 1 = high              <- used here
  0x7600  volume
  0x7700  preset save      slot + 1
  0x7800  preset call      slot + 1
  0x7900  auto standby
  0x7a00  brightness       0..2
  0x7b00  input            0 = usb, 1 = optical
  0x7c00  optical mode     0/1
  0x7d00  eq follow / auto screen off (meaning depends on firmware)
  0x7e00  volume follow
  0x7f00  factory reset    DESTRUCTIVE
  0x8101  line-out mode
  0x8102  remote disable   0/1
  0x8103  optical active
  0x8104  usb active
  0x8105  uac versions
  0x8106  PEQ factory reset  DESTRUCTIVE
  0x8107  web feature flag (read-only; selects the web app's protocol era)
  0x8108  channel balance
  0x8109  display mode     0 = volume, 1 = other
  0x8200  knob click action
  0x8300  knob double-click action
  0x8400  knob event (simulate a click: 1 = single, 2 = double)
  0x1101  connect state, 0x111a heartbeat
  0x1201  hardware version, 0x1202 software version

To add a setting, put its ID in COMMANDS, then reuse read() and write().
Try a read before any write: reads have no side effects. To discover more,
download the web app's JS chunks and search them for "dx1" and
"sendRawCommand".
"""

import glob
import os
import select
import subprocess
import sys
import time

VENDOR_ID = 0x152A
PRODUCT_ID = 0x8750
PRODUCT_NAME = "DX1 II"

TYPE_READ = 0x10
TYPE_WRITE = 0x20

COMMANDS = {
    "gain": 0x7500,
}
GAIN_NAMES = {0: "low", 1: "high"}
USAGE = "Usage: dx1-gain [get|low|high|toggle] [--notify]\n"


class DeviceError(Exception):
    pass


def crc16_modbus(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def build_frame(frame_type, cmd, value):
    body = bytes([frame_type, 1, 1, cmd >> 8, cmd & 0xFF])
    body += value.to_bytes(4, "big")
    crc = crc16_modbus(body)
    return (
        b"\x22\x33" + body + bytes([crc >> 8, crc & 0xFF]) + b"\x66\x77\x00"
    )


def parse_frame(report):
    """Return (cmd, value) for a valid frame, otherwise None."""
    if len(report) < 15 or report[0:2] != b"\x22\x33":
        return None
    if report[13:15] != b"\x66\x77":
        return None
    if crc16_modbus(report[2:11]) != int.from_bytes(report[11:13], "big"):
        return None
    return (report[5] << 8 | report[6], int.from_bytes(report[7:11], "big"))


def find_hidraw():
    want = "HID_ID=0003:%08X:%08X" % (VENDOR_ID, PRODUCT_ID)
    for node in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            with open(os.path.join(node, "device/uevent")) as f:
                uevent = f.read()
        except OSError:
            continue
        if want in uevent and PRODUCT_NAME in uevent:
            return "/dev/" + os.path.basename(node)
    raise DeviceError("TOPPING %s not connected" % PRODUCT_NAME)


class Dx1:
    def __init__(self):
        path = find_hidraw()
        try:
            self.fd = os.open(path, os.O_RDWR)
        except PermissionError:
            raise DeviceError("no permission to open %s" % path)

    def close(self):
        os.close(self.fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _transact(self, frame_type, cmd, value, timeout=1.0):
        while select.select([self.fd], [], [], 0)[0]:
            os.read(self.fd, 64)
        os.write(self.fd, b"\x00" + build_frame(frame_type, cmd, value))
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                raise DeviceError("no reply to command 0x%04x" % cmd)
            parsed = parse_frame(os.read(self.fd, 64))
            if parsed and parsed[0] == cmd:
                return parsed[1]

    def read(self, cmd):
        return self._transact(TYPE_READ, cmd, 0)

    def write(self, cmd, value):
        echoed = self._transact(TYPE_WRITE, cmd, value)
        if echoed != value:
            raise DeviceError(
                "command 0x%04x: wrote %d, device reports %d"
                % (cmd, value, echoed)
            )
        return echoed


def notify(summary, body, urgency="low"):
    try:
        subprocess.run(
            [
                "notify-send",
                "--app-name=dx1-gain",
                "--urgency=" + urgency,
                "--hint=string:x-canonical-private-synchronous:dx1-gain",
                summary,
                body,
            ],
            check=False,
        )
    except FileNotFoundError:
        pass


def run(action):
    gain = COMMANDS["gain"]
    with Dx1() as dac:
        current = dac.read(gain)
        if current not in GAIN_NAMES:
            raise DeviceError("unexpected gain value %d" % current)
        if action == "get":
            return GAIN_NAMES[current]
        target = {"low": 0, "high": 1, "toggle": current ^ 1}[action]
        if target != current:
            dac.write(gain, target)
        return GAIN_NAMES[target]


def main(argv):
    args = [a for a in argv if a != "--notify"]
    want_notify = len(args) != len(argv)
    action = args[0] if args else "get"
    if len(args) > 1 or action not in ("get", "low", "high", "toggle"):
        sys.stderr.write(USAGE)
        return 2
    try:
        result = run(action)
    except (DeviceError, OSError) as e:
        sys.stderr.write("dx1-gain: %s\n" % e)
        if want_notify:
            notify("DX1 II gain", str(e), urgency="normal")
        return 1
    print(result)
    if want_notify:
        notify("DX1 II gain", result.capitalize() + " gain")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
