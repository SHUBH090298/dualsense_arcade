# DualBeat Arcade

**Turn a PS5 DualSense controller into a neon arcade music machine.**
Smash buttons, wiggle the sticks, and it still sounds good. No music theory required.

![DualBeat Arcade HUD](docs/screenshot.png)

- **Every button is an instrument.** ✕ ○ □ △ play drums, bass, synths and lasers.
- **You can't play a wrong note.** The left stick plays melodies that are locked to the scale.
- **Bend the sound live.** The right stick sweeps filters and echoes, and L2 / R2 add reverb and drive as you squeeze.
- **6 sound banks × 6 performance modes**: Classic Beat, Lo-Fi Hip-Hop, House, Synth, Bass and Chaos.
- **Random Groove.** Click the right stick and it writes a fresh beat: boom bap, house, techno, trap, funk or breakbeat.
- **Record everything.** Every jam saves as a WAV, plus a replay file that plays it back exactly.
- **Zero audio files.** Every sound is synthesized from code in real time. No samples, no plugins, no internet.
- **Built-in interactive tutorial** that teaches every control.

Free and open source (MIT). Built with [Claude Code](https://claude.com/claude-code).

---

## Contents
- [Requirements](#requirements)
- [Install](#install)
- [Play](#play)
- [Controls](#controls)
- [Sound banks and modes](#sound-banks-and-modes)
- [Recording and replays](#recording-and-replays)
- [Making videos](#making-videos)
- [Troubleshooting](#troubleshooting)
- [How it works](#how-it-works)

---

## Requirements

| | |
|---|---|
| **OS** | **Linux** (tested on Ubuntu 22.04, X11, PulseAudio/PipeWire). Windows and macOS are **not supported yet**. |
| **Python** | 3.10 or newer |
| **Controller** | PS5 DualSense, ideally over USB. Bluetooth should work but is untested. No controller? The keyboard works too. |
| **Hardware** | Any recent laptop. It uses about 40% of one CPU core and no GPU. |

---

## Install

**1. Install git and Python** (skip anything you already have):
```bash
sudo apt install git python3 python3-venv
```

**2. Download DualBeat and install it:**
```bash
git clone https://github.com/SHUBH090298/dualsense_arcade.git
cd dualsense_arcade
./scripts/install.sh
```

The installer:
- needs no `sudo`;
- puts everything in a local `.venv` folder (only two packages: `pygame-ce` and `numpy`);
- runs a quick self-test at the end.

It's safe to run again any time.

**3. Plug in your DualSense** with a USB-C cable. Charge-only cables won't work, so use one that carries data.

To uninstall, delete the `dualsense_arcade` folder.

---

## Play

```bash
./scripts/launch.sh
```

Every launch asks **"Want a quick tutorial?"**. Press ✕ (or A) for yes, ○ (or S) for no. The tutorial has 16 short interactive lessons. Each one highlights the buttons to press and moves on when you've actually done it.

**Try the demo jam** to hear what it can do before touching anything:
```bash
./scripts/launch.sh --no-tutorial-prompt --replay examples/demo_jam.json
```

### Launch options
```bash
./scripts/launch.sh --fullscreen            # or press F11 any time
./scripts/launch.sh --viz                   # start in the Performance Visualizer
./scripts/launch.sh --size 1600x900         # window size (the layout scales)
./scripts/launch.sh --list-audio            # list sound outputs
./scripts/launch.sh --audio-device headphones
./scripts/launch.sh --block 512             # bigger audio buffer if you hear crackles (+5 ms latency)
./scripts/launch.sh --replay <file>.json    # play back a recorded jam
./scripts/launch.sh --tutorial              # jump straight into the tutorial
./scripts/launch.sh --no-tutorial-prompt    # skip the tutorial question
```

---

## Controls

| DualSense | Keyboard | Does |
|---|---|---|
| ✕ ○ □ △ | A S D F | Play the four instruments of the current bank |
| Left stick | – | **Scale Playground**: left/right picks notes, up/down changes octave. Hold a synth button and move the stick to make the note glide. In drum banks it tunes the kit. |
| Right stick | – | XY effects. The labels next to the XY pad show what each direction does in the current mode. |
| L2 / R2 | – | Reverb / drive, following how hard you squeeze |
| L1 / R1 | Q / E | Previous / next sound bank |
| D-pad ↑ ↓ | ↑ ↓ | Tempo ±2 BPM (hold to repeat) |
| D-pad ← → | ← → | Previous / next performance mode |
| OPTIONS | Space | Start / stop the groove |
| OPTIONS + D-pad ← → | [ ] | Change groove style |
| OPTIONS + D-pad ↑ ↓ | , . | Change key |
| R3 (click right stick) | G | **Random Groove** (press again for a new style) |
| L3 (click left stick) | K | Next scale |
| L3 + R3 together | Tab | Controller test and calibration |
| CREATE | R | Start / stop recording |
| PS | V | Switch between the Arcade HUD and the Performance Visualizer |
| – | P | Replay your last recording |
| – | H | Show all controls |
| – | F11, `-` `=`, Backspace, Esc | Fullscreen, volume, silence everything, quit |

---

## Sound banks and modes

**Sound banks** (L1 / R1):

| Bank | ✕ | ○ | □ | △ | Left stick |
|---|---|---|---|---|---|
| **Classic Beat** | Kick | Snare | Closed hat | Open hat | Tunes the kit |
| **Lo-Fi Hip-Hop** | Deep kick | Warm snare | Soft hat | Dusty keys chord | Notes, with vinyl crackle |
| **House** | Punch kick | Clap | Open hat | Conga | Tunes the kit |
| **Synth Arcade** | Synth bass | Mallet | Pad chord | Stab chord | Notes, live while held |
| **Bass Arcade** | Sub | Acid | Reese | Pluck | Notes, live while held |
| **Chaos Arcade** | Glitch kick | Laser | Robot | Arcade SFX | Random in-key pitch on every hit |

**Performance modes** (D-pad ← →):

| Mode | What changes |
|---|---|
| **Drum Arcade** | Free play. Right stick: low-pass ↔ high-pass, echo ↑, pulse ↓ |
| **Beat Builder** | Starts the groove so you can play on top |
| **Bass Arcade** | Bass bank. Right stick: dark ↔ bright, resonance ↑, tempo-synced wobble ↓ |
| **Synth Arcade** | Synth bank. Right stick: brightness, echo ↑, vibrato ↓ |
| **Chaos Mode** | Every hit mutates, with random glitches, bitcrush, echo storms and stutter |
| **DJ Mode** | DJ filter, echo throw ↑, beat repeat ↓, R2 = echo freeze |

**Grooves:** Hip-Hop, House, Techno, Trap (with hi-hat rolls) and Funk, plus Random Groove. Random grooves are structured, not noise: the kick lands on the 1, the snare on the backbeat, and bar 2 ends in a fill. A new groove waits for the next bar line, so the music never stumbles.

**Scales** (L3): minor pentatonic (the default; sounds good in any order), major pentatonic, blues, minor, major, dorian and hirajoshi.

---

## Recording and replays

Press **CREATE** (or R) to start recording, and again to stop. Each recording saves two files:

| File | What it is |
|---|---|
| `generated/recordings/dualbeat_<time>.wav` | The exact audio you heard, after effects |
| `generated/performances/dualbeat_<time>.json` | Every button press and stick movement |

Press **P** to replay your last recording, or launch with `--replay <file>.json`. The replay drives the app exactly as you played it, with the sound regenerated live and the on-screen controller moving.

---

## Making videos

1. Launch with `--fullscreen` (and `--viz` if you want the big audio-reactive visualizer instead of the HUD).
2. Record your jam with **CREATE**.
3. Start a screen recorder that captures **system audio**, for example OBS or SimpleScreenRecorder (choose the *"Monitor of …"* audio source). Then press **P**. You get a perfect take of the jam with synced audio, as many times as you like.
4. Or film the screen and controller with your phone, and replace the phone's audio with the WAV in your editor.

The controller keeps working while another window (like OBS) has focus.

---

## Troubleshooting

<details>
<summary><b>No sound, but the controller vibrates</b></summary>

A USB DualSense is also a sound card, and Linux often makes it the default output. DualBeat detects this and plays through your normal speakers instead; check the message at startup. To choose the output yourself, run `./scripts/launch.sh --list-audio` and then `--audio-device <name>`.
</details>

<details>
<summary><b>No sound at all</b></summary>

If a red `AUDIO FAILED` line appears at the bottom, check your system sound settings, or try `SDL_AUDIODRIVER=pulseaudio ./scripts/launch.sh` (or `pipewire` / `alsa`).
</details>

<details>
<summary><b>Crackles or clicks</b></summary>

The audio runs in its own process, so the visuals can't stall it. If you still hear clicks (for example with lots of browser tabs open), launch with `--block 512`.
</details>

<details>
<summary><b>It feels laggy</b></summary>

Use wired headphones or the laptop speakers. Bluetooth headphones add 100–250 ms of delay that no software can fix.
</details>

<details>
<summary><b>Controller not detected</b></summary>

Run `.venv/bin/python scripts/controller_test.py`. Try another USB-C cable (charge-only cables are the most common cause), and check `dmesg | tail` after plugging in.
</details>

<details>
<summary><b>Wrong buttons</b></summary>

Run `.venv/bin/python scripts/controller_test.py --check`. On a non-standard pad it writes a custom mapping that the app then uses.
</details>

<details>
<summary><b>Crash with <code>libGL error … iris</code> or <code>GLX BadValue</code></b></summary>

This is already handled: the app draws without OpenGL. If you still see it, make sure you launch through `./scripts/launch.sh`.
</details>

<details>
<summary><b><code>install.sh</code> says no usable Python</b></summary>

Run `sudo apt install python3-venv` and then run the installer again. Or point it at a specific Python: `PYTHON=/path/to/python3 ./scripts/install.sh`.
</details>

<details>
<summary><b>Bluetooth pairing</b></summary>

```
bluetoothctl → scan on → (hold CREATE + PS until the light bar flashes) → pair XX:.. → trust XX:.. → connect XX:..
```
</details>

**Known limitations**
- Linux only for now.
- The touchpad and mic-mute buttons aren't used.
- The light bar colour may not change.
- There's only a landscape layout. For vertical videos, crop or letterbox the HUD.

---

## How it works

Python + [pygame-ce](https://pyga.me/) + NumPy. Every drum, bass and synth sound is synthesized at startup or live, while you play: kicks are pitch-swept sine waves, snares are tones plus noise, and basses are detuned saw waves through filters.

- **Low latency.** About 16 ms from button press to speaker on a typical laptop. Input is polled at 250 Hz, and the audio buffer is 256 samples.
- **Glitch-free.** The audio engine runs in a **separate process**. In a single process, Python's GIL let heavy frames delay the audio and cause clicks. The UI sends tiny commands over a pipe and reads meters from shared memory.
- **Custom mixer.** Notes change pitch *while they play*, effects follow the sticks, and the exact output is recorded to WAV.
- **Sample-accurate sequencer.** It runs inside the audio callback, independent of the frame rate.

```
main.py                    window, 250 Hz input loop, 60 fps rendering
app/
  arcade.py                game logic: banks, modes, BPM, scales, grooves, recording, replay
  audio_engine.py          NumPy mixer, limiter, WAV tap
  audio_process.py         runs the engine in its own process
  controller.py            hot-plug, DualSense detection, dead zones
  controller_mapping.py    buttons, keyboard map, controls table
  effects.py               filters, ping-pong delay, plate reverb, drive, bitcrush, stutter
  instruments.py           the six sound banks and synth patches
  performance_modes.py     the six modes and stick/trigger effect routing
  scale_engine.py          Scale Playground: stick → in-key notes
  sequencer.py             step sequencer      beat_patterns.py / random_groove.py   grooves
  sound_generator.py       drum and SFX synthesis   voices.py   real-time synth voices
  recording.py             performance recorder/replayer, WAV writer
  tutorial.py              the interactive tutorial
  ui.py, visualizer.py     Arcade HUD, virtual DualSense, visual effects
scripts/                   install, launch, controller test, latency test
tests/                     offline test suite
examples/demo_jam.json     a recorded jam to replay
```

**Tests:**
```bash
.venv/bin/python -m tests.run_tests                      # offline test suite, about 10 s
.venv/bin/python scripts/controller_test.py --check      # check your physical controller
.venv/bin/python scripts/latency_test.py --quiet         # audio timing (plays quiet drums)
```

---

## License

[MIT](LICENSE). Use it, fork it, break it, make something weirder.
