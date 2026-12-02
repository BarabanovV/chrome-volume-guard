# Chrome volume guard

## About

Temporary workaround for [OpenAI Codex Linux dictation bug #60537](https://github.com/openai/codex/issues/60537). A playback stream closed during dictation can retain a reduced PipeWire gain, making Chrome quiet even when its volume slider shows 100%. This workaround is intended to be removed after an upstream fix is available and verified; no fix date is confirmed.

The systemd user service watches PipeWire events and dictation-helper exits. Outside dictation, it restores residual quarter-gain values to `1.0` for Google Chrome and Chromium. It preserves channel-volume sliders, mute, system output levels and intentional dictation ducking. Recovery assumes the intended scalar is `1.0`; intentional non-unity scalar settings are outside its scope. Codex package files are not changed.

## Install

Requires a Linux desktop already using PipeWire, WirePlumber and a systemd user session, Python 3.9+ with Linux pidfds, and `pw-dump`, `pw-cli`, `pw-cat`. Tested with **Python 3.14.4 on Ubuntu 26.04**, using the official Codex Linux package layout under `/usr/lib/chatgpt`. Other Python versions have not been verified; use a currently supported runtime from your distribution.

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

Expect `active` and `enabled`. For an end-to-end check, leave Chrome audio playing, start and stop Codex dictation: playback should be quieter during recording and return to normal afterward.

The observer is event-driven, with one daily snapshot. Private audit logs and version-scoped counters are in `~/.local/state/chrome-volume-guard/`; logs are bounded to four files of 2 MiB each. Synthetic repairs are counted separately. No audio is recorded. Inactivity alone does not establish an upstream fix, and the service never stops or deletes itself.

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

Audit logs are retained. Optionally delete them when no longer needed:

```bash
rm -rf -- "$HOME/.local/state/chrome-volume-guard"
```
