# PipeWire dictation ducking experiment

## About

This is a regression test for [openai/codex#60537](https://github.com/openai/codex/issues/60537). Can we attenuate audio by 12 dB during dictation while keeping the user's gain on subsequent streams?

The test starts a private PipeWire server, WirePlumber's `policy` profile, pipewire-pulse, a private D-Bus session and a stereo null sink under a temporary home. A single libpulse client plays a synthetic 1 kHz tone. A monitor reads PCM from the test sink. No microphone, hardware audio profile, desktop app, systemd service or guard is required. The experiment starts no background service outside the test. Environment isolation is intended for trusted system packages and ordinary desktop configurations. It provides no security boundary against malicious code.

The prototype only handles the running `GainLab` test stream. It writes one quarter of the current channel levels to `Props.softVolumes`. It never writes `volume`, `channelVolumes`, `mute` or `softMute`. On release it checks the live node ID, serial and last soft levels before copying the current channel levels to the soft controls. This restores the measured signal. It does not guarantee that the internal processing mode matches the initial mode.

**For isolated testing only.** Do not replace the desktop helper or run the prototype on a regular audio server. Once an upstream build passes the same tests and normal playback stays at the intended level without the guard, retire the workaround.

Tested on Ubuntu 26.04.1 LTS x86-64, Python 3.14.4, PipeWire and pipewire-pulse 1.6.2, WirePlumber 0.5.13 and libpulse 17.0. The optional comparison used the installed Linux `chatgpt` package 26.1212.42035.

## Install

Use an existing system with the versions above. Check the dependencies as a regular user.

```sh
dpkg-query -W git python3 dbus-daemon pipewire-bin pipewire-pulse wireplumber libpulse0
```

If any are missing, use a disposable Ubuntu test machine. Installing an audio stack may change the desktop's audio configuration. The following administrative command is only for that test machine.

```sh
sudo apt install git python3 dbus-daemon pipewire-bin pipewire-pulse wireplumber libpulse0
```

Run the following as a regular user. If you already have this repository, start in its root and run only the `cd` command for the experiment.

```sh
git clone --depth 1 https://github.com/BarabanovV/chrome-volume-guard.git
cd chrome-volume-guard
cd experiments/pipewire-ducking
```

The test runs from the checkout. It needs no additional Python packages, system installation, guard service or autostart.

## Check

```sh
python3 -B compare.py
python3 -B checks.py
```

The first command prints ten JSON records, five controls and five prototype trials. The second prints three PASS lines and one set of raw PipeWire observations without the prototype. Failures raise an exception and return a nonzero exit status. Check that the terminal reports no timeout, unexpected exit, failed measurement or write budget error.

For a three-run comparison with the bundled helper on a machine that already has it installed, use the following command.

```sh
python3 -B compare.py --bundled --repeat 3
```

This runs 45 trials and prints one JSON record per trial. Each mode and repetition uses a new private session. Before each trial the test sets the initial gain and verifies it on a fresh stream. The optional command runs a byte-for-byte temporary copy of `/usr/lib/chatgpt/resources/native/dictation-ducking` only if its SHA-256 is `6a8517562755ee33554c6d5571ba8febfadd188d87b12047a4c70cf230f86186`. No vendor code is included. Review a new build independently before testing it.

Each measurement is `[Props.volume, left amplitude, right amplitude]`. The channels are the final 100 ms of a 250 ms or longer observation, normalized by the input sine's RMS. The test allows 1% relative error or 0.000001 absolute error. It checks mute, both channel levels, PCM and the persistent scalar independently. The bundled helper's restart outcomes are observations. Its known failures do not cause the test to exit with an error.

| Case | Playback sequence | Expected next gain |
| --- | --- | --- |
| `live` | Keep playback alive across helper exit | Initial |
| `stop` | Stop playback before helper exit | Initial |
| `replace` | Stop playback, restart it before exit, keep the replacement alive across exit | Initial |
| `alert` | Open and close a short stream entirely while the helper is active | Initial |

The helper starts with an open stdin pipe. Closing stdin simulates ending dictation. At an initial scalar of 0.5, the control should stay at `[0.5, 0.5, 0.5]`. The prototype should reach `[0.5, 0.125, 0.125]` during attenuation and return to `[0.5, 0.5, 0.5]` on release or reopening. The alert case also runs at unity. The expected PCM amplitudes are 0.25 during attenuation and 1.0 on reopening.

### Observed results

All five cases reproduced the same results in three runs each. The controls retained the initial value. The following table compares the amplitude on a fresh stream after helper exit.

| Case | Initial | Bundled helper | Prototype |
| --- | ---: | ---: | ---: |
| `live` | 0.5 | 0.5 | 0.5 |
| `stop` | 0.5 | 0.125 | 0.5 |
| `replace` | 0.5 | 1.0 | 0.5 |
| `alert` | 0.5 | 0.25 | 0.5 |
| `alert` | 1.0 | 0.25 | 1.0 |

The final raw observation deliberately bypasses the prototype on the private null sink. With `mute=true` and `softMute=false`, directly setting soft levels to 0.1 and 0.2 at a scalar of 0.5 produced 0.05 and 0.10 while mute still read true. Rewriting `mute=false` on an already unmuted stream returned the signal to 0.2 and 0.4 despite unchanged soft levels. These observations can differ between versions.

During additional restart tests, the bundled comparison sometimes printed `no global` and `unknown resource` as a stream disappeared. In those trials the next stream still measured 1.0 from a baseline of 0.5. The messages alone do not identify the cause.

### Boundaries

- The mixer checks cover different channel levels, manual scalar changes, mute, unmute, repeated use, stdin EOF, SIGTERM and a second soft-volume controller. Rewriting an unchanged mute or channel value can switch off attenuation with unchanged reported soft levels. The prototype observes parameter events and ignores an expected echo of its own write. Each short fixture has a 16-write limit to catch feedback loops.
- This is a steady-state measurement. It cannot verify the first samples of an alert, transient mute safety, crash recovery, concurrent controllers, pause and resume, or other audio backends. Writing soft levels on a normally muted stream can produce sound. The prototype skips muted streams. A read and a later `pw-cli` write are separate operations and can race.
- The prototype cannot establish exclusive ownership of the soft controls. It skips detectable foreign effects. A production implementation should use a scoped attenuation mechanism with reliable cleanup when the controller goes away.
- The tests do not start ChatGPT, Chrome, Slack or Telegram. They exercise the helper and an independent experiment on a synthetic stream with one WirePlumber restore key.

## Uninstall

Wait for the commands to finish or press Ctrl+C in the test terminal. The test owns its child processes and temporary directory. They are cleaned up on normal exit and handled exceptions. There is no service to disable or installed application file to restore. Keep the source or remove only your disposable test copy. Results redirected to your own files remain there.
