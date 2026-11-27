#!/usr/bin/env bash
# Stop (or allow) the DualSense acting as a sound card / speaker.
#   ./scripts/controller_audio.sh off   -> all sound goes to the laptop speakers (default)
#   ./scripts/controller_audio.sh on    -> the controller's speaker/jack works again
# PulseAudio remembers the card profile, so "off" survives replugging and reboots.
# Rumble is unaffected (it goes over HID, not audio).
set -euo pipefail
mode="${1:-off}"
card=$(pactl list cards short | awk '/DualSense|Wireless_Controller/ {print $2; exit}')
speakers=$(pactl list sinks short | awk '/pci-.*_sink/ && !/hw_sofhdadsp_[0-9]+__sink/ {print $2; exit}')

if [ "$mode" = "off" ]; then
  if [ -n "$speakers" ]; then
    pactl set-default-sink "$speakers"
    for s in $(pactl list sink-inputs short | awk '{print $1}'); do
      pactl move-sink-input "$s" "$speakers" 2>/dev/null || true
    done
  fi
  [ -n "$card" ] && pactl set-card-profile "$card" off
  echo "Controller audio OFF. Default output: ${speakers:-unchanged}"
elif [ "$mode" = "on" ]; then
  [ -z "$card" ] && { echo "DualSense not connected."; exit 1; }
  pactl set-card-profile "$card" output:analog-surround-40+input:iec958-stereo
  echo "Controller audio ON (system default unchanged)."
else
  echo "usage: $0 [off|on]"; exit 2
fi
