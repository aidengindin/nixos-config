"""Control a TOPPING DX1 II (headphone gain and volume) over USB.

Usage:
  dx1ctl gain [get|low|high|toggle] [--notify]
  dx1ctl volume [get|up|down|mute] [--porcelain]
  dx1ctl watch

gain
  get      print the last gain seen by `watch` ("unknown" if none yet)
  low      switch to low gain
  high     switch to high gain
  toggle   flip between low and high, using the state `watch` recorded.
           If no state is known yet, switch to low (the safe direction).
  --notify also show the result (or error) as a desktop notification

volume (needs firmware 16.x, see "Protocol eras" below)
  get      print the active volume, e.g. "-8.0 dB" or "-8.0 dB (muted)"
  up/down  step the active volume the way the device knob does: 0.5 dB
           above -9.5 dB, 1 dB below
  mute     toggle mute on the active output
  --porcelain  print "<raw 0-990> <muted 0|1>" instead

watch
  Runs forever as the DAC's daemon (a user service). It records gain in
  $XDG_RUNTIME_DIR/dx1ctl/gain, learnt from the pushes the DAC sends when
  gain changes. On firmware 16.x it also keeps the active volume in
  .../dx1ctl/volume ("<raw> <muted>"): read on connect, updated from the
  DAC's pushes (knob, remote, host), and re-read every couple of seconds
  while idle, because pushes are not reliable.
  It also takes "volume up|down|mute" datagrams on .../dx1ctl/socket and
  applies them to a target at once, publishing it before the DAC answers.
  It keeps at most one write in flight and sends the latest target when
  that write is acknowledged, so a held key never queues up writes.
  For example: printf 'volume up' | socat -u - UNIX-SENDTO:$XDG_RUNTIME_DIR/dx1ctl/socket
  State is cleared on logout and whenever the DAC reconnects. After each
  change it runs $DX1CTL_ON_CHANGE through sh -c, if set; see Daemon.

The DX1 II's own controls are the knob, the IR remote and TOPPING's
Chromium-only web app (https://home.toppingaudio.com). The web app talks to a
vendor HID control interface, which this tool drives directly through hidraw.

Protocol
--------
The protocol below was taken from the web app's JavaScript, which matches the
device by vendor 0x152a, product 0x8750 and product name "DX1 II". It was then
checked against a real DX1 II. TOPPING shares product ID 0x8750 across several
models (DX5 II, E50 II, D900, DX9 Discrete), whose command tables differ, so
the device is matched by name too.

USB interface 4 is a HID interface with an 8-bit vendor report descriptor:
16-byte input and output reports and no report IDs. Interface 3 is the
firmware-update (DFU) interface, which the web app drives over WebUSB. Never
write to it from here.

Every message, in both directions, is one 16-byte frame:

    offset  0   1   2     3      4    5   6     7 .. 10      11 12     13 14  15
           22  33  type  total  cur  cmd(BE)  value(BE,u32)  crc(BE)  66 77  00

  type   host to device: 0x10 = read (value 0), 0x20 = write.
         Device to host: 0x10 or 0x20 for replies and pushes, 0x21 for a
         write acknowledgement that echoes a whole group.
  total  number of frames in the message. Plain settings use 1. Groups use
         more, e.g. the 12-frame output group, and so do bulk transfers such
         as the EQ preset dump (cmd 0x1106).
  cur    1-based frame index within a group. Single settings use 1.
  crc    CRC-16/MODBUS (poly 0xa001 reflected, init 0xffff) over bytes
         2..10 (type through value). The device always fills it in and
         accepts 00 00 from the host, which is what the web app sends. This
         tool always sends a real CRC.

Writing to hidraw for a device without report IDs requires a leading 0x00
report-number byte, which the kernel strips, so a write is 17 bytes.

The device sends frames to every open hidraw handle: replies, write echoes,
a heartbeat (cmd 0x111a, value 1) about once a second, all-zero reports, and
a push whenever a setting changes from any source. Match on the command ID
(and frame index for groups) and ignore the rest.

DANGER: reads are not always reads. A "read" of a command that the firmware
does not support reading is executed as a write of 0. On firmware 2.83 a read
of the volume set it to -99 dB, and a read of 0x7500 (gain) always answers 0
and very likely switches the DAC to low gain. Only read commands that are
listed as readable below.

Protocol eras
-------------
The web app picks a protocol by reading 0x8107 (web feature flag):
  0x40/0x80  legacy (firmware 15.x, e.g. 15.83.22.83 = software 2.83)
  0xc0       "DX1II Next" (firmware 16.x, tested on 16.19.23.19)
Setting writes (gain and the other single commands) are the same in both.
Volume and mute differ. Legacy has no safe way to read volume. Next exposes
it in the output group (below), and `volume` refuses to run on legacy.

Next readable commands (per the web app): 0x7100 state, 0x7900 auto standby,
0x7d00 auto screen off, 0x810a output group, 0x810b/0x810c analog/OPT
balance, 0x810d cycle ranges, 0x810e/0x810f remote arrow/mute action,
0x8200/0x8300/0x8400 knob actions, 0x1204/0x1206 EQ state. Also safe on both
eras: 0x1202 software version, 0x8105 UAC versions, 0x8107 feature flag.

Output group (0x810a, Next)
---------------------------
Read with a single-frame read (type 0x10, total 1, cur 1). The DAC answers
with 12 frames (total 12, cur 1..12):

   1  protocol      low byte = version (2), next byte = capabilities
   2  state         bits 0-2 output mask (1 = line, 2 = headphone, 4 = OPT),
                    bit 3 fixed 0 dB, bit 4 analog+OPT volume linked,
                    bit 5 control target (0 analog, 1 OPT),
                    bits 6-7 PEQ route (0 analog, 1 OPT, 2 both)
   3  hp volume     used when only headphone is enabled
   4  lo volume     used when only line out is enabled
   5  lo+hp volume  used when both analog outputs are enabled
   6  OPT volume
   7  mute          bit 0 analog, bit 1 OPT
   8-12             fixed-0-dB restore snapshot (ignored here)

Volumes are 0..990, dB = value / 10 - 99. The knob moves in 10 (1 dB) steps
up to 890 and 5 (0.5 dB) steps above. To set one field, write that single
frame (type 0x20, total 12, cur = field index). The DAC acknowledges with
the whole group (type 0x21) and then re-sends it (type 0x10).

Commands
--------
DX1 II commands as named in the web app. Meanings and ranges are taken from
the web app's handling of them, and a few are unclear.

  0x7100  state            1 = working, 2 = standby
  0x7200  mute (legacy)    0/1
  0x7300  pcm filter       0..7
  0x7400  output switch    0..2 (legacy)
  0x7500  high gain        0 = low, 1 = high. Write and push tested on both
                           eras. NOT readable (see DANGER).
  0x7600  volume (legacy)  pushes arrive as 0x7603. NOT readable.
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
  0x8105  uac versions     read: e.g. 0x23191619 on 16.19.23.19
  0x8106  PEQ factory reset  DESTRUCTIVE
  0x8107  web feature flag  read: 0x40 legacy, 0xc0 Next
  0x8108  channel balance (legacy)
  0x8109  display mode     0 = volume, 1 = other
  0x810a  output group (Next), see above. Read and write tested.
  0x810b  analog balance, 0x810c OPT balance (Next)
  0x810d  cycle ranges, 0x810e remote arrow, 0x810f remote mute (Next)
  0x8200  knob click action
  0x8300  knob double-click action
  0x8400  knob event (simulate a click: 1 = single, 2 = double)
  0x1101  connect state. Writing 1 makes the DAC dump versions and EQ presets.
  0x111a  heartbeat
  0x1201  hardware version, 0x1202 software version (read: 0x319 on 16.19)

To add a setting: put its ID in COMMANDS and use Dx1.write(). Read it only
if it is listed as readable. To track a setting that cannot be read, extend
watch(). To discover more, download the web app's JS chunks and search them
for "dx1", "DX1II Next" and "sendRawCommand".
"""

import fcntl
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
TYPE_WRITE_ACK = 0x21  # whole-group acknowledgement of a group write

COMMANDS = {
    "gain": 0x7500,
    "feature_flag": 0x8107,
    "output": 0x810A,
}
FEATURE_NEXT = 0xC0

OUT_FRAMES = 12
OUT_PROTOCOL, OUT_STATE, OUT_HP, OUT_LO, OUT_LOHP, OUT_OPT, OUT_MUTE = range(
    1, 8
)
MASK_LO, MASK_HP, MASK_OPT = 1, 2, 4
VOLUME_MAX = 990

GAIN_NAMES = {0: "low", 1: "high"}
GAIN_VALUES = {v: k for k, v in GAIN_NAMES.items()}
USAGE = (
    "Usage: dx1ctl gain [get|low|high|toggle] [--notify]\n"
    "       dx1ctl volume [get|up|down|mute] [--porcelain]\n"
    "       dx1ctl watch\n"
)


class DeviceError(Exception):
    pass


def crc16_modbus(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def build_frame(frame_type, cmd, value, total=1, cur=1):
    body = bytes([frame_type, total, cur, cmd >> 8, cmd & 0xFF])
    body += value.to_bytes(4, "big")
    crc = crc16_modbus(body)
    return (
        b"\x22\x33" + body + bytes([crc >> 8, crc & 0xFF]) + b"\x66\x77\x00"
    )


def parse_frame(report):
    """Return (cmd, value, total, cur, type) for a valid frame, else None."""
    if len(report) < 15 or report[0:2] != b"\x22\x33":
        return None
    if report[13:15] != b"\x66\x77":
        return None
    if crc16_modbus(report[2:11]) != int.from_bytes(report[11:13], "big"):
        return None
    cmd = report[5] << 8 | report[6]
    value = int.from_bytes(report[7:11], "big")
    return (cmd, value, report[3], report[4], report[2])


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


def runtime_dir():
    base = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    path = os.path.join(base, "dx1ctl")
    os.makedirs(path, exist_ok=True)
    return path


class Dx1:
    """One command at a time, serialised across processes by a lock file."""

    def __init__(self):
        self.lock = open(os.path.join(runtime_dir(), "lock"), "w")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        try:
            self.fd = open_hidraw(os.O_RDWR)
        except Exception:
            self.lock.close()
            raise

    def close(self):
        os.close(self.fd)
        self.lock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _send(self, frame_type, cmd, value, total=1, cur=1):
        while select.select([self.fd], [], [], 0)[0]:
            os.read(self.fd, 64)
        frame = build_frame(frame_type, cmd, value, total, cur)
        os.write(self.fd, b"\x00" + frame)

    def _frames(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                return
            parsed = parse_frame(os.read(self.fd, 64))
            if parsed:
                yield parsed

    def read(self, cmd, timeout=1.0):
        """Single-frame read. Only for commands known to be readable."""
        self._send(TYPE_READ, cmd, 0)
        for rcmd, value, total, _, _ in self._frames(timeout):
            if rcmd == cmd and total == 1:
                return value
        raise DeviceError("no reply to command 0x%04x" % cmd)

    def write(self, cmd, value, timeout=1.0):
        self._send(TYPE_WRITE, cmd, value)
        for rcmd, echoed, total, _, _ in self._frames(timeout):
            if rcmd == cmd and total == 1:
                if echoed != value:
                    raise DeviceError(
                        "command 0x%04x: wrote %d, device reports %d"
                        % (cmd, value, echoed)
                    )
                return echoed
        raise DeviceError("no reply to command 0x%04x" % cmd)

    def read_group(self, cmd, count, timeout=1.0):
        """Read a multi-frame group; returns values indexed 1..count."""
        self._send(TYPE_READ, cmd, 0)
        return self._collect(cmd, count, timeout)

    def write_group_field(self, cmd, count, index, value, timeout=1.0):
        """Write one frame of a group; returns the acknowledged group."""
        self._send(TYPE_WRITE, cmd, value, total=count, cur=index)
        # Only the 0x21 acknowledgement counts: the 0x10 copy the DAC sends
        # after each change can arrive late and belong to a previous write.
        group = self._collect(cmd, count, timeout, TYPE_WRITE_ACK)
        if group[index] != value:
            raise DeviceError(
                "0x%04x[%d]: wrote %d, device reports %d"
                % (cmd, index, value, group[index])
            )
        return group

    def _collect(self, cmd, count, timeout, frame_type=None):
        group = {}
        for rcmd, value, total, cur, ftype in self._frames(timeout):
            if frame_type is not None and ftype != frame_type:
                continue
            if rcmd == cmd and total == count and 1 <= cur <= count:
                group[cur] = value
                if len(group) == count:
                    return group
        raise DeviceError("incomplete reply to group 0x%04x" % cmd)


# --- state files ----------------------------------------------------------
#
# $XDG_RUNTIME_DIR/dx1ctl/gain    "low" | "high"
# $XDG_RUNTIME_DIR/dx1ctl/volume  "<raw 0-990> <muted 0|1>" for the output
#                                 the knob controls


def state_path(name):
    return os.path.join(runtime_dir(), name)


def load_state(name):
    try:
        with open(state_path(name)) as f:
            return f.read().strip() or None
    except OSError:
        return None


def save_state(name, text):
    # watch and the CLI both save after a write; per-process temp files keep
    # their renames from colliding.
    tmp = "%s.%d.tmp" % (state_path(name), os.getpid())
    with open(tmp, "w") as f:
        f.write(text + "\n")
    os.replace(tmp, state_path(name))


def clear_state(name):
    try:
        os.unlink(state_path(name))
    except FileNotFoundError:
        pass


# --- gain -----------------------------------------------------------------


def load_gain():
    name = load_state("gain")
    return name if name in GAIN_VALUES else None


def set_gain(name):
    with Dx1() as dac:
        dac.write(COMMANDS["gain"], GAIN_VALUES[name])
    save_state("gain", name)
    return name


def gain(action):
    """Return (result, note)."""
    if action == "get":
        return load_gain() or "unknown", None
    if action in GAIN_VALUES:
        return set_gain(action), None
    current = load_gain()
    if current is None:
        return set_gain("low"), "previous gain unknown"
    return set_gain("high" if current == "low" else "low"), None


# --- volume ---------------------------------------------------------------


def snap_volume(v):
    """Round to a value the knob can reach (mirrors the web app)."""
    v = max(0, min(VOLUME_MAX, round(v)))
    if v <= 890:
        return 10 * round(v / 10)
    if v < 895:
        return 890
    return min(VOLUME_MAX, 895 + 5 * round((v - 895) / 5))


def step_volume(v, direction):
    if direction > 0:
        return snap_volume(v + (5 if v >= 890 else 10))
    return snap_volume(v - (5 if v > 890 else 10))


def control_target(state):
    """Return ("analog"|"opt", volume field) the knob currently controls."""
    mask = state & 7
    fixed_0db = bool(state & 8)
    linked = bool(state & 16)
    target_opt = bool(state & 32)
    analog = bool(mask & (MASK_LO | MASK_HP))
    opt = bool(mask & MASK_OPT)
    if fixed_0db:
        raise DeviceError("fixed 0 dB output is on; volume is disabled")
    if linked and analog and opt:
        kind = "opt" if target_opt else "analog"
    elif target_opt and opt:
        kind = "opt"
    else:
        kind = "analog" if analog else "opt"
    if kind == "opt":
        return kind, OUT_OPT
    pair = mask & (MASK_LO | MASK_HP)
    field = {MASK_HP: OUT_HP, MASK_LO: OUT_LO}.get(pair, OUT_LOHP)
    return kind, field


def active_volume(group):
    """Return (raw, muted) for the output the knob controls."""
    if group[OUT_STATE] & 8:  # fixed 0 dB
        return VOLUME_MAX, False
    kind, field = control_target(group[OUT_STATE])
    mute_bit = 1 if kind == "analog" else 2
    return group[field], bool(group[OUT_MUTE] & mute_bit)


def require_next(dac):
    flag = dac.read(COMMANDS["feature_flag"])
    if flag != FEATURE_NEXT:
        raise DeviceError(
            "volume needs DX1 II firmware 16.x (feature flag 0x%02x)" % flag
        )


def volume(action):
    """Return (raw volume, muted)."""
    out = COMMANDS["output"]
    with Dx1() as dac:
        require_next(dac)
        group = dac.read_group(out, OUT_FRAMES)
        if group[OUT_PROTOCOL] & 0xFF != 2:
            raise DeviceError(
                "unknown output protocol %d" % (group[OUT_PROTOCOL] & 0xFF)
            )
        kind, field = control_target(group[OUT_STATE])
        mute_bit = 1 if kind == "analog" else 2
        if action in ("up", "down"):
            new = step_volume(group[field], 1 if action == "up" else -1)
            if new != group[field]:
                group = dac.write_group_field(out, OUT_FRAMES, field, new)
        elif action == "mute":
            group = dac.write_group_field(
                out, OUT_FRAMES, OUT_MUTE, group[OUT_MUTE] ^ mute_bit
            )
    raw, muted = active_volume(group)
    save_state("volume", "%d %d" % (raw, muted))
    return raw, muted


def format_db(raw):
    return "%.1f dB" % (raw / 10 - 99)


# --- watch (daemon) -------------------------------------------------------


def socket_path():
    return state_path("socket")


class Daemon:
    """Owns the DAC while running: tracks gain and volume, and applies
    volume commands from the socket without waiting on the device.

    Commands are datagrams on $XDG_RUNTIME_DIR/dx1ctl/socket: "volume up",
    "volume down" or "volume mute". Each one updates a target immediately,
    which is what gets published (state file and hook), so feedback does
    not wait for the DAC. At most one write is in flight. When it is
    acknowledged, the latest target is sent if it has moved on, so a held
    key costs one write per round trip, not one per repeat.

    After each published change, $DX1CTL_ON_CHANGE runs through /bin/sh -c with
    DX1CTL_EVENT (gain|volume), DX1CTL_ORIGIN (command|device),
    DX1CTL_GAIN, DX1CTL_VOLUME (raw 0-990) and DX1CTL_MUTED (0|1) set.
    Runs are coalesced: while one is running, only the latest change is
    queued.
    """

    WRITE_TIMEOUT = 0.6
    # Knob pushes sometimes never arrive, so an idle daemon re-reads the
    # output group this often. Otherwise a missed push leaves a stale base,
    # and the next key press jumps from it.
    POLL_INTERVAL = 2.0

    def __init__(self):
        self.hook = os.environ.get("DX1CTL_ON_CHANGE")
        self.hook_proc = None
        self.hook_queued = None
        self.fd = None
        self.sock = None
        self.reset()

    def reset(self):
        self.flag = None  # feature flag, once the DAC has answered
        self.next = False
        self.next_poll = 0.0
        self.group = {}
        self.pending_volume = None  # target raw value for the active field
        self.pending_mute = None  # target mute bits
        self.inflight = None  # (field, value, sent_at)
        self.published = None

    # -- plumbing ----------------------------------------------------------

    def open_socket(self):
        import socket

        path = socket_path()
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.bind(path)
        os.chmod(path, 0o600)

    def send(self, frame_type, cmd, value, total=1, cur=1):
        frame = build_frame(frame_type, cmd, value, total, cur)
        os.write(self.fd, b"\x00" + frame)

    def emit(self, event, origin):
        if not self.hook:
            return
        raw, muted = self.shown() or ("", "")
        env = dict(
            os.environ,
            DX1CTL_EVENT=event,
            DX1CTL_ORIGIN=origin,
            DX1CTL_GAIN=load_gain() or "unknown",
            DX1CTL_VOLUME=str(raw),
            DX1CTL_MUTED=str(int(muted)) if muted != "" else "",
        )
        if self.hook_queued and self.hook_queued["DX1CTL_ORIGIN"] == "command":
            env["DX1CTL_ORIGIN"] = "command"  # keep the OSD for a key press
        self.hook_queued = env
        self.run_hook()

    def run_hook(self):
        if self.hook_proc and self.hook_proc.poll() is None:
            return
        self.hook_proc = None
        if self.hook_queued:
            env, self.hook_queued = self.hook_queued, None
            # /bin/sh: a systemd user service's PATH has no shell on it.
            try:
                self.hook_proc = subprocess.Popen(
                    ["/bin/sh", "-c", self.hook], env=env
                )
            except OSError as e:
                print("hook failed: %s" % e, flush=True)

    # -- state -------------------------------------------------------------

    def target(self):
        """(kind, field) for the active output, or None if unknown."""
        if not self.next or any(
            i not in self.group for i in range(1, OUT_MUTE + 1)
        ):
            return None
        if self.group[OUT_STATE] & 8:  # fixed 0 dB
            return None
        return control_target(self.group[OUT_STATE])

    def shown(self):
        """(raw, muted) to display: the pending target, else the device."""
        tgt = self.target()
        if not tgt:
            return None
        kind, field = tgt
        raw = self.pending_volume
        if raw is None:
            raw = self.group[field]
        mute = self.pending_mute
        if mute is None:
            mute = self.group[OUT_MUTE]
        return raw, bool(mute & (1 if kind == "analog" else 2))

    def publish(self, origin):
        shown = self.shown()
        if shown == self.published:
            return
        self.published = shown
        if shown is None:
            clear_state("volume")
        else:
            save_state("volume", "%d %d" % shown)
            print("volume: %s%s" % (format_db(shown[0]),
                                    " (muted)" if shown[1] else ""),
                  flush=True)
        self.emit("volume", origin)

    def forget(self):
        clear_state("gain")  # changes made while away are invisible
        clear_state("volume")
        self.reset()
        self.emit("gain", "device")

    # -- device traffic ----------------------------------------------------

    def maybe_send(self):
        if self.inflight or self.fd is None:
            return
        tgt = self.target()
        if not tgt:
            self.pending_volume = self.pending_mute = None
            return
        _, field = tgt
        for index, want, attr in (
            (OUT_MUTE, self.pending_mute, "pending_mute"),
            (field, self.pending_volume, "pending_volume"),
        ):
            if want is None:
                continue
            if want == self.group[index]:
                setattr(self, attr, None)
                continue
            self.send(TYPE_WRITE, COMMANDS["output"], want, OUT_FRAMES, index)
            self.inflight = (index, want, time.monotonic())
            print("write: output[%d] = %d" % (index, want), flush=True)
            return

    def on_frame(self, cmd, value, total, cur, ftype):
        if cmd == COMMANDS["gain"] and total == 1:
            name = GAIN_NAMES.get(value)
            if name and name != load_gain():
                save_state("gain", name)
                print("gain: %s" % name, flush=True)
                self.emit("gain", "device")
        elif cmd == COMMANDS["feature_flag"] and total == 1:
            self.flag = value
            self.next = value == FEATURE_NEXT
            if self.next:
                self.send(TYPE_READ, COMMANDS["output"], 0)
        elif cmd == COMMANDS["output"] and total == OUT_FRAMES:
            if not 1 <= cur <= OUT_FRAMES:
                return
            self.group[cur] = value
            if self.inflight and ftype == TYPE_WRITE_ACK:
                if cur == self.inflight[0]:
                    self.inflight = None
            self.maybe_send()
            self.publish("device")

    def on_command(self, words):
        if words[:1] != ["volume"] or len(words) != 2:
            return
        tgt = self.target()
        if not tgt:
            print("ignored %r: volume unknown or unsupported" % " ".join(words),
                  flush=True)
            return
        kind, field = tgt
        if words[1] in ("up", "down"):
            base = self.pending_volume
            if base is None:
                base = self.group[field]
            direction = 1 if words[1] == "up" else -1
            self.pending_volume = step_volume(base, direction)
        elif words[1] == "mute":
            base = self.pending_mute
            if base is None:
                base = self.group[OUT_MUTE]
            self.pending_mute = base ^ (1 if kind == "analog" else 2)
        else:
            return
        self.publish("command")
        self.maybe_send()

    # -- main loop ---------------------------------------------------------

    def resync(self):
        """Re-read the device when idle: the feature flag until it has
        answered (the first read can be lost while the DAC is still
        enumerating), then the output group. Never while a write is pending,
        so a read cannot race our own changes."""
        if self.fd is None or time.monotonic() < self.next_poll:
            return
        self.next_poll = time.monotonic() + self.POLL_INTERVAL
        idle = not self.inflight and (self.pending_volume,
                                      self.pending_mute) == (None, None)
        if self.flag is None:
            self.send(TYPE_READ, COMMANDS["feature_flag"], 0)
        elif self.next and idle:
            self.send(TYPE_READ, COMMANDS["output"], 0)

    def poll(self, timeout):
        """Wait for device frames, commands or timers; one pass."""
        if self.fd is not None:
            left = max(0, self.next_poll - time.monotonic())
            timeout = left if timeout is None else min(timeout, left)
        if self.inflight:
            left = self.inflight[2] + self.WRITE_TIMEOUT - time.monotonic()
            timeout = max(0, left) if timeout is None else max(0, min(timeout, left))
        if self.hook_proc:
            timeout = min(timeout, 0.05) if timeout is not None else 0.05
        fds = [self.sock] + ([self.fd] if self.fd is not None else [])
        ready = select.select(fds, [], [], timeout)[0]
        if self.sock in ready:
            msg = self.sock.recv(256).decode(errors="replace")
            self.on_command(msg.split())
        if self.fd is not None and self.fd in ready:
            parsed = parse_frame(os.read(self.fd, 64))
            if parsed:
                self.on_frame(*parsed)
        if self.inflight and (
            time.monotonic() - self.inflight[2] > self.WRITE_TIMEOUT
        ):
            self.inflight = None  # lost; resend the latest target
            self.maybe_send()
        self.resync()
        self.run_hook()

    def run(self):
        self.open_socket()
        self.forget()
        while True:
            try:
                self.fd = open_hidraw(os.O_RDWR)
            except DeviceError:
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    self.poll(max(0, deadline - time.monotonic()))
                continue
            self.reset()
            self.next_poll = time.monotonic()  # read the flag right away
            try:
                while True:
                    self.poll(None)
            except OSError:
                pass  # device went away
            finally:
                os.close(self.fd)
                self.fd = None
            self.forget()


def watch():
    Daemon().run()


def send_command(words):
    """Hand a command to a running `watch`; False if none is listening."""
    import socket

    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        s.sendto(" ".join(words).encode(), socket_path())
        return True
    except OSError:
        return False
    finally:
        s.close()


# --- CLI ------------------------------------------------------------------


def notify(summary, body, urgency="low"):
    try:
        subprocess.run(
            [
                "notify-send",
                "--app-name=dx1ctl",
                "--urgency=" + urgency,
                "--hint=string:x-canonical-private-synchronous:dx1ctl",
                summary,
                body,
            ],
            check=False,
        )
    except FileNotFoundError:
        pass


def usage():
    sys.stderr.write(USAGE)
    return 2


def main(argv):
    flags = {a for a in argv if a.startswith("--")}
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        return usage()
    what, rest = args[0], args[1:]
    if len(rest) > 1:
        return usage()
    action = rest[0] if rest else "get"

    if what == "watch" and not rest and not flags:
        watch()
        return 0

    if what == "gain":
        if action not in ("get", "low", "high", "toggle"):
            return usage()
        if flags - {"--notify"}:
            return usage()
        try:
            result, note = gain(action)
        except (DeviceError, OSError) as e:
            sys.stderr.write("dx1ctl: %s\n" % e)
            if "--notify" in flags:
                notify("DX1 II gain", str(e), urgency="normal")
            return 1
        suffix = " (%s)" % note if note else ""
        print(result + suffix)
        if "--notify" in flags:
            notify("DX1 II gain", result.capitalize() + " gain" + suffix)
        return 0

    if what == "volume":
        if action not in ("get", "up", "down", "mute"):
            return usage()
        if flags - {"--porcelain"}:
            return usage()
        try:
            raw, muted = volume(action)
        except (DeviceError, OSError) as e:
            sys.stderr.write("dx1ctl: %s\n" % e)
            return 1
        if "--porcelain" in flags:
            print("%d %d" % (raw, muted))
        else:
            print(format_db(raw) + (" (muted)" if muted else ""))
        return 0

    return usage()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
