# Chrome volume guard for PipeWire applications

## About

Temporary workaround for [OpenAI Codex Linux dictation bug #60537](https://github.com/openai/codex/issues/60537). When playback ends during dictation, WirePlumber can remember the reduced PipeWire gain. The next message alert or song can be nearly silent even with its volume slider at 100%. Remove the workaround once an upstream fix passes the lifecycle test and normal playback stays at its intended level without the service.

The existing `chrome-volume-guard.service` covers Chrome, Slack, Telegram Desktop and other application playback, including notification streams. It listens for the Codex capture stream in PipeWire and uses Linux pidfds to detect when the dictation helper exits. Once both are gone, it schedules one check after 40 ms. Starting another dictation cancels a pending check. There is no periodic volume scan.

The guard also checks a playback stream when PipeWire reports a matching gain, including at startup. This covers alerts that ended while the microphone was active. A closed stream becomes eligible when it reappears. A very short alert may finish before the correction takes effect.

Outside dictation the guard restores the hidden `Props.volume` multiplier to `1.0` when it matches repeated quartering, such as `0.25`, `0.0625` or `0.015625`. A zero multiplier is eligible only for Google Chrome and Chromium, where repeated reductions can round to zero. The guard cannot distinguish an intentional multiplier matching this pattern from a leftover reduction. Use the normal volume sliders for manual adjustments. The guard leaves channel levels, mute, hardware outputs, passive and virtual filters, microphones, Codex streams and the regression probe alone. It never edits the WirePlumber state file or Codex package.

The separate [PipeWire ducking experiment](experiments/pipewire-ducking/) measures playback at a virtual output and tests the effect of `softVolumes` on mute. It runs independently of the guard and is for isolated testing only.

## Install

Requires a Linux desktop already using PipeWire, WirePlumber and a systemd user session, Python 3.9+ with Linux pidfds, and `pw-dump`, `pw-cli`, `pw-cat`. Tested on Ubuntu 26.04.1 with Python 3.14.4, PipeWire 1.6.2, WirePlumber 0.5.13 and the Codex Linux package 26.1212.42035 under `/usr/lib/chatgpt`.

On Ubuntu, install any missing tools:

```bash
sudo apt install git python3 pipewire-bin
```

Run the following as your desktop user, without sudo:

```bash
git clone https://github.com/BarabanovV/chrome-volume-guard.git
cd chrome-volume-guard
mkdir -p "$HOME/.local/libexec" "$HOME/.config/systemd/user"
install -m 700 chrome-volume-guard.py chrome-volume-probe.py chrome_volume_audit.py "$HOME/.local/libexec/"
install -m 644 chrome-volume-guard.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now chrome-volume-guard.service
```

For updates, run `git pull --ff-only`, repeat the copy steps, then run `systemctl --user daemon-reload` and `systemctl --user restart chrome-volume-guard.service`.

## Check

```bash
systemctl --user is-active chrome-volume-guard.service
systemctl --user is-enabled chrome-volume-guard.service
python3 "$HOME/.local/libexec/chrome-volume-guard.py" --report
journalctl --user -u chrome-volume-guard.service -n 20 --no-pager
```

Expect `active` and `enabled`. Run `python3 -B -m unittest -v test_guard` in the checkout to check the policy without changing audio. Leave music playing, start and stop Codex dictation, and check that playback gets quieter while recording and returns to normal afterward. Try an alert in Slack and a voice message in Telegram. Repeat after stopping playback during dictation and starting it again afterward. Silent stream tests verify gain, channel levels and mute. Only listening can verify the actual alerts.

Private audit logs and version-scoped counters live in `~/.local/state/chrome-volume-guard/`. The service takes a snapshot at startup and on the next event after 24 hours. It can wait indefinitely between events. Logs take up to four files of 2 MiB each. Repairs cover all eligible applications. Diagnostic repairs are counted separately and the historical Chrome cycle counters still track only browsers. Repair categories use a fixed list and omit window titles, URLs and arbitrary application names. No audio is recorded. Inactivity alone does not establish an upstream fix. The service never stops or deletes itself.

Optional lifecycle diagnostic, while not dictating:

```bash
python3 "$HOME/.local/libexec/chrome-volume-probe.py"
```

It uses silent, unlinked test streams. `reproduced` means the defect remains; `clean` means this test did not reproduce it. `deferred` means dictation is active; `unsupported` means the helper interface could not be tested. Neither is evidence of a fix.

## Uninstall

Run as the same desktop user:

```bash
systemctl --user disable --now chrome-volume-guard.service
rm -f -- "$HOME/.config/systemd/user/chrome-volume-guard.service"
rm -f -- "$HOME/.local/libexec/chrome-volume-guard.py" "$HOME/.local/libexec/chrome-volume-probe.py" "$HOME/.local/libexec/chrome_volume_audit.py"
systemctl --user daemon-reload
```

Audit logs are retained. To delete only the logs and counters after uninstalling, run the following commands in Bash.

```bash
audit_dir="$HOME/.local/state/chrome-volume-guard"
rm -f -- "$audit_dir"/{events.jsonl,events.[123].jsonl,state.json,audit.lock}
```
