# Volume keys, waybar's volume module, and its scroll/middle-click.
#   volume up|down|mute   adjust the default output and show the OSD
#   volume status         waybar JSON for the default output
#
# When the default sink is the TOPPING DX1 II and dx1ctl is enabled
# (agindin.dx1ctl), this adjusts the DAC's own analog volume and shows it in
# dB. It also pins PipeWire's volume for the DAC at 100% (unmuted), so the
# stream reaches the DAC unattenuated. Any other sink goes through swayosd
# and shows a percentage, as before.
#
# `dx1ctl watch` keeps the DAC's volume in $XDG_RUNTIME_DIR/dx1ctl/volume,
# including knob and remote changes, and signals waybar (RTMIN+13) when it
# changes. `status` reads that file and falls back to asking the DAC.
# $dx1ctl comes from the preamble and is empty when the module is disabled.

action=${1:?usage: volume up|down|mute|status}
dx1_state="${XDG_RUNTIME_DIR:-/run/user/$UID}/dx1ctl/volume"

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

if [[ "$action" == status ]]; then
  status
  exit 0
fi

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

wpctl set-volume @DEFAULT_AUDIO_SINK@ 1.0
wpctl set-mute @DEFAULT_AUDIO_SINK@ 0

if ! out=$("$dx1ctl" volume "$action" --porcelain 2>&1); then
  notify-send --app-name=dx1ctl --urgency=normal \
    --hint=string:x-canonical-private-synchronous:dx1ctl \
    "DX1 II volume" "$out"
  exit 1
fi
refresh

read -r raw muted <<<"$out"
text=$(db "$raw")
icon=sink-volume-high-symbolic # swayosd's own icon names
if ((muted)); then
  icon=sink-volume-muted-symbolic
  text="$text (muted)"
fi
# "=" form: the text starts with "-", which would otherwise parse as a flag.
swayosd-client --custom-icon "$icon" \
  --custom-progress "$(awk -v r="$raw" 'BEGIN { print r / 990 }')" \
  "--custom-progress-text=$text" >/dev/null 2>&1 || true
