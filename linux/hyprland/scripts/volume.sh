# Volume keys and waybar scroll/middle-click for the default output.
#   volume up|down|mute
#
# When the default sink is the TOPPING DX1 II and dx1ctl is enabled
# (agindin.dx1ctl), this adjusts the DAC's own analog volume. It also pins
# PipeWire's volume for the DAC at 100% (unmuted), so the stream reaches the
# DAC unattenuated. Any other sink goes to swayosd as before.
# $dx1ctl comes from the preamble and is empty when the module is disabled.

action=${1:?usage: volume up|down|mute}

is_dx1() {
  [[ -n "$dx1ctl" ]] &&
    wpctl inspect @DEFAULT_AUDIO_SINK@ 2>/dev/null |
    grep -q 'node.name = "alsa_output.usb-TOPPING_DX1_II'
}

if ! is_dx1; then
  case "$action" in
  up) exec swayosd-client --output-volume raise --max-volume 100 ;;
  down) exec swayosd-client --output-volume lower ;;
  mute) exec swayosd-client --output-volume mute-toggle ;;
  *) echo "usage: volume up|down|mute" >&2 && exit 2 ;;
  esac
fi

wpctl set-volume @DEFAULT_AUDIO_SINK@ 1.0
wpctl set-mute @DEFAULT_AUDIO_SINK@ 0

if ! out=$("$dx1ctl" volume "$action" --porcelain 2>&1); then
  notify-send --app-name=dx1ctl --urgency=normal \
    --hint=string:x-canonical-private-synchronous:dx1ctl \
    "DX1 II volume" "$out"
  exit 1
fi

read -r raw muted <<<"$out"
text=$(awk -v r="$raw" 'BEGIN { printf "%.1f dB", r / 10 - 99 }')
icon=audio-volume-high-symbolic
if ((muted)); then
  icon=audio-volume-muted-symbolic
  text="$text (muted)"
fi
swayosd-client --custom-icon "$icon" \
  --custom-progress "$(awk -v r="$raw" 'BEGIN { print r / 990 }')" \
  --custom-progress-text "$text" >/dev/null 2>&1 || true
