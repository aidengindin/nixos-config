"""Set the headphone gain of a TOPPING DX1 II over USB.

Usage: dx1-gain [get|low|high|toggle|watch] [--notify]

  get      print the last gain seen by `watch` ("unknown" if none yet)
  low      switch to low gain
  high     switch to high gain
  toggle   flip between low and high, using the state `watch` recorded.
           If no state is known yet, switch to low (the safe direction).
  watch    run forever: listen for gain changes (from the remote, this
           script or the web app) and record them in the state file
  --notify also show the result (or error) as a desktop notification

The state file is $XDG_RUNTIME_DIR/dx1-gain/gain, so it is cleared on
logout. `watch` also clears it when the DAC reconnects, because changes made
while it was disconnected cannot be seen.

The DX1 II only exposes gain on its IR remote and in TOPPING's Chromium-only
web app (https://home.toppingaudio.com). Both talk to the same vendor HID
control interface, which this script drives directly through hidraw.

Why `watch` exists
------------------
The current gain cannot be queried. A read of 0x7500 always answers 0,
whatever the real setting is (tested on firmware 2.83). The web app has the
same limitation: it never reads gain. It assumes low and updates only when
the DAC pushes a 0x7500 frame. The DAC pushes that frame whenever gain
changes, from any source, to every open handle. A long-running listener can
therefore track the real state. `low` and `high` do not need it.

Protocol
--------
The protocol below was taken from the web app's JavaScript, which matches the
device by vendor 0x152a, product 0x8750 and product name "DX1 II". It was then
checked against a DX1 II reporting bcdDevice and software version 2.83.
TOPPING shares product ID 0x8750 across several models (DX5 II, E50 II, D900,
DX9 Discrete), whose command tables differ, so the device is matched by name
too.

USB interface 4 is a HID interface with an 8-bit vendor report descriptor:
16-byte input and output reports and no report IDs. Interface 3 is the
firmware-update (DFU) interface; never write to it.

Every message, in both directions, is one 16-byte frame:

    offset  0   1   2     3      4    5   6     7 .. 10      11 12     13 14  15
           22  33  type  total  cur  cmd(BE)  value(BE,u32)  crc(BE)  66 77  00

  type   0x10 = read (value is ignored, send 0), 0x20 = write.
         Replies to reads come back as 0x10 or 0x20 depending on the command.
  total  number of frames in this message, 1 for every plain setting.
         Bulk transfers, such as the EQ preset dump, use more.
  cur    frame index. The web app sends 1 for single-frame commands.
  crc    CRC-16/MODBUS (poly 0xa001 reflected, init 0xffff) over bytes
         2..10 (type through value). The device always fills it in. It also
         accepts 00 00 from the host, which is what the web app sends. This
         script always sends a real CRC.

Writing to hidraw for a device without report IDs requires a leading 0x00
report-number byte, which the kernel strips, so a write is 17 bytes.

A write is acknowledged by an echo of the new value. The device also sends
unsolicited frames to every open hidraw handle:
  - a heartbeat (cmd 0x111a, value 1) about once a second
  - all-zero reports
  - a frame with the new value whenever a setting changes, e.g. 0x7500 for
    gain and 0x7603 for volume as the knob turns
Match replies on the command ID and ignore the rest.

The web app identifies this firmware's protocol by reading 0x8107 (web
feature flag): 0x40 and 0x80 select the legacy DX1 code path, 0xc0 the newer
"DX1II Next" one. This unit answers 0x40. The web app connects by writing
0x1101 (connect state) = 1. The DAC answers with version info and a dump of
its EQ presets (cmd 0x1106, 78 frames each). That handshake is not needed to
send commands.

Commands
--------
DX1 II commands as named in the web app. The meanings and ranges are taken
from the web app's handling of them, and a few are unclear. "Tested" lists
what has been tried on real hardware (firmware 2.83).

  0x7100  state            1 = working, 2 = standby. Read tested: works.
  0x7200  mute             0/1
  0x7300  pcm filter       0..7
  0x7400  output switch    0..2
  0x7500  high gain        0 = low, 1 = high. Write and change push tested.
                           A read always answers 0.
  0x7600  volume           pushes arrive as 0x7603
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
  0x8103  optical active   read tested: works
  0x8104  usb active       read tested: works
  0x8105  uac versions     read tested: works
  0x8106  PEQ factory reset  DESTRUCTIVE
  0x8107  web feature flag  read tested: 0x40
  0x8108  channel balance
  0x8109  display mode     0 = volume, 1 = other
  0x8200  knob click action
  0x8300  knob double-click action
  0x8400  knob event (simulate a click: 1 = single, 2 = double)
  0x1101  connect state, 0x111a heartbeat
  0x1201  hardware version, 0x1202 software version (read tested: 0x283)

To add a setting, put its ID in COMMANDS and use Dx1.write(). Check that
Dx1.read() returns a real value before trusting it. As with gain, a read may
just answer 0. To track a setting that cannot be read, extend watch(). To
discover more, download the web app's JS chunks and search them for "dx1" and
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
GAIN_VALUES = {v: k for k, v in GAIN_NAMES.items()}
ACTIONS = ("get", "low", "high", "toggle", "watch")
USAGE = "Usage: dx1-gain [get|low|high|toggle|watch] [--notify]\n"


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
    """Return (cmd, value) for a valid single-frame message, else None."""
    if len(report) < 15 or report[0:2] != b"\x22\x33":
        return None
    if report[13:15] != b"\x66\x77":
        return None
    if crc16_modbus(report[2:11]) != int.from_bytes(report[11:13], "big"):
        return None
    if report[3] != 1:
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


def open_hidraw(flags):
    path = find_hidraw()
    try:
        return os.open(path, flags)
    except PermissionError:
        raise DeviceError("no permission to open %s" % path)


class Dx1:
    def __init__(self):
        self.fd = open_hidraw(os.O_RDWR)

    def close(self):
        os.close(self.fd)

    def __enter__(self):
        return self

    def __exit__(self, *_):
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
        """Query a setting. Not every command answers truthfully."""
        return self._transact(TYPE_READ, cmd, 0)

    def write(self, cmd, value):
        echoed = self._transact(TYPE_WRITE, cmd, value)
        if echoed != value:
            raise DeviceError(
                "command 0x%04x: wrote %d, device reports %d"
                % (cmd, value, echoed)
            )
        return echoed


def state_path():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    return os.path.join(runtime, "dx1-gain", "gain")


def load_gain():
    try:
        with open(state_path()) as f:
            name = f.read().strip()
    except OSError:
        return None
    return name if name in GAIN_VALUES else None


def save_gain(name):
    path = state_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(name + "\n")
    os.replace(tmp, path)


def clear_gain():
    try:
        os.unlink(state_path())
    except FileNotFoundError:
        pass


def set_gain(name):
    with Dx1() as dac:
        dac.write(COMMANDS["gain"], GAIN_VALUES[name])
    save_gain(name)
    return name


def watch():
    """Track gain pushes from the DAC, reconnecting when it is replugged."""
    connected = False
    while True:
        try:
            fd = open_hidraw(os.O_RDONLY)
        except DeviceError:
            connected = False
            time.sleep(2)
            continue
        if not connected:
            clear_gain()  # changes made while away are invisible
            connected = True
        try:
            while True:
                select.select([fd], [], [])
                parsed = parse_frame(os.read(fd, 64))
                if not parsed or parsed[0] != COMMANDS["gain"]:
                    continue
                name = GAIN_NAMES.get(parsed[1])
                if name and name != load_gain():
                    save_gain(name)
                    print("gain: %s" % name, flush=True)
        except OSError:
            connected = False  # device went away
        finally:
            os.close(fd)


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
    """Return (result, note) for a one-shot action."""
    if action == "get":
        return load_gain() or "unknown", None
    if action in GAIN_VALUES:
        return set_gain(action), None
    current = load_gain()
    if current is None:
        return set_gain("low"), "previous gain unknown"
    return set_gain("high" if current == "low" else "low"), None


def main(argv):
    args = [a for a in argv if a != "--notify"]
    want_notify = len(args) != len(argv)
    action = args[0] if args else "get"
    if len(args) > 1 or action not in ACTIONS:
        sys.stderr.write(USAGE)
        return 2
    if action == "watch":
        watch()
        return 0
    try:
        result, note = run(action)
    except (DeviceError, OSError) as e:
        sys.stderr.write("dx1-gain: %s\n" % e)
        if want_notify:
            notify("DX1 II gain", str(e), urgency="normal")
        return 1
    print(result + (" (%s)" % note if note else ""))
    if want_notify:
        body = result.capitalize() + " gain"
        notify("DX1 II gain", body + (" (%s)" % note if note else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
