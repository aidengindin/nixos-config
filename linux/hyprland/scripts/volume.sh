# Volume keys, waybar's volume module, and its scroll/middle-click.
#   volume up|down|mute   adjust the default output and show the OSD
#   volume status         waybar JSON for the default output
#   volume dx1-event      $DX1CTL_ON_CHANGE hook for `dx1ctl watch`
#
# When the default sink is the TOPPING DX1 II and dx1ctl is enabled
# (agindin.dx1ctl), this adjusts the DAC's own analog volume and shows it in
# dB. It also pins PipeWire's volume for the DAC at 100% (unmuted), so the
# stream reaches the DAC unattenuated. Any other sink goes through swayosd
# and shows a percentage, as before.
#
# For the DAC, up/down/mute are handed to the `dx1ctl watch` daemon over its
# socket and return at once. The daemon updates its target immediately,
# coalesces writes to the DAC, and calls back `volume dx1-event`, which
# refreshes waybar (RTMIN+13) and shows the OSD for key presses. The daemon
# keeps the volume in $XDG_RUNTIME_DIR/dx1ctl/volume, including knob and
# remote changes, and `status` reads that. Without the daemon, this falls
# back to running `dx1ctl volume` directly, which is slower.
# $dx1ctl comes from the preamble and is empty when the module is disabled.

action=${1:?usage: volume up|down|mute|status}
dx1_dir="${XDG_RUNTIME_DIR:-/run/user/$UID}/dx1ctl"
dx1_state="$dx1_dir/volume"

refresh() { pkill -RTMIN+13 -x waybar || true; }

is_dx1() {
  [[ -n "$dx1ctl" ]] &&
    wpctl inspect @DEFAULT_AUDIO_SINK@ 2>/dev/null |
    grep -q 'node.name = "alsa_output.usb-TOPPING_DX1_II'
}

db() { awk -v r="$1" 'BEGIN { printf "%.1f dB", r / 10 - 99 }'; }

icon_for() { # $1 = fraction 0..1, $2 = muted; waybar glyphs
  if (($2)); then
    echo "󰝟"
  else
    awk -v f="$1" 'BEGIN { print (f < 0.34 ? "󰕿" : f < 0.67 ? "󰖀" : "󰕾") }'
  fi
}

json() { # $1 = text, $2 = tooltip, $3 = class, $4 = percentage
  printf '{"text":"%s","tooltip":"%s","class":"%s","percentage":%d}\n' \
    "$1" "$2" "$3" "$4"
}

status() {
  local raw muted vol frac
  if is_dx1; then
    if ! read -r raw muted 2>/dev/null <"$dx1_state" ||
      [[ -z "${raw:-}" ]]; then
      read -r raw muted < <("$dx1ctl" volume get --porcelain 2>/dev/null) ||
        true
    fi
    if [[ -n "${raw:-}" ]]; then
      local suffix="" class="dx1"
      if ((muted)); then
        suffix=" (muted)"
        class="dx1 muted"
      fi
      frac=$(awk -v r="$raw" 'BEGIN { print r / 990 }')
      json "$(icon_for "$frac" "$muted") $(db "$raw")" \
        "DX1 II: $(db "$raw")$suffix" "$class" "$((raw * 100 / 990))"
      return
    fi
  fi
  # "Volume: 0.40" or "Volume: 0.40 [MUTED]"
  read -r _ vol muted < <(wpctl get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null) || true
  [[ -n "${vol:-}" ]] || {
    json "󰝟" "No output" "muted" 0
    return
  }
  local pct
  pct=$(awk -v v="$vol" 'BEGIN { printf "%d", v * 100 + 0.5 }')
  if [[ -n "${muted:-}" ]]; then
    json "$(icon_for 0 1)" "Muted ($pct%)" "muted" "$pct"
  else
    json "$(icon_for "$(awk -v p="$pct" 'BEGIN { print p / 100 }')" 0) $pct%" "$pct%" "" "$pct"
  fi
}

osd_db() { # $1 = raw 0-990, $2 = muted
  local text icon=sink-volume-high-symbolic # swayosd's own icon names
  text=$(db "$1")
  if (($2)); then
    icon=sink-volume-muted-symbolic
    text="$text (muted)"
  fi
  # "=" form: the text starts with "-", which would otherwise parse as a flag.
  swayosd-client --custom-icon "$icon" \
    --custom-progress "$(awk -v r="$1" 'BEGIN { print r / 990 }')" \
    "--custom-progress-text=$text" >/dev/null 2>&1 || true
}

case "$action" in
status)
  status
  exit 0
  ;;
dx1-event)
  refresh
  if [[ "${DX1CTL_EVENT:-}" == volume && "${DX1CTL_ORIGIN:-}" == command &&
    -n "${DX1CTL_VOLUME:-}" ]]; then
    osd_db "$DX1CTL_VOLUME" "${DX1CTL_MUTED:-0}"
  fi
  exit 0
  ;;
esac

if ! is_dx1; then
  case "$action" in
  up) swayosd-client --output-volume raise --max-volume 100 ;;
  down) swayosd-client --output-volume lower ;;
  mute) swayosd-client --output-volume mute-toggle ;;
  *) echo "usage: volume up|down|mute|status" >&2 && exit 2 ;;
  esac
  refresh
  exit 0
fi

# Keep PipeWire at 100% for the DAC, off the key-press critical path.
{
  wpctl set-volume @DEFAULT_AUDIO_SINK@ 1.0
  wpctl set-mute @DEFAULT_AUDIO_SINK@ 0
} >/dev/null 2>&1 &

if printf 'volume %s' "$action" |
  socat -u - "UNIX-SENDTO:$dx1_dir/socket" 2>/dev/null; then
  exit 0 # the daemon publishes and calls back dx1-event
fi

# No daemon: do it directly (slower; each step waits for the DAC).
if ! out=$("$dx1ctl" volume "$action" --porcelain 2>&1); then
  notify-send --app-name=dx1ctl --urgency=normal \
    --hint=string:x-canonical-private-synchronous:dx1ctl \
    "DX1 II volume" "$out"
  exit 1
fi
refresh
read -r raw muted <<<"$out"
osd_db "$raw" "$muted"
