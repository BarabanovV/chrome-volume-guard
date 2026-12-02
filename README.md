# Chrome volume guard

Temporary workaround for [OpenAI Codex Linux dictation bug #60537](https://github.com/openai/codex/issues/60537). A playback stream closed during dictation can retain a reduced PipeWire gain, making Chrome quiet even when its volume slider shows 100%. This workaround is intended to be removed after an upstream fix is available and verified; no fix date is confirmed.

The systemd user service watches PipeWire events and dictation-helper exits. Outside dictation, it restores residual quarter-gain values to `1.0` for Google Chrome and Chromium. Channel-volume sliders, mute and system output levels remain unchanged. Intentional dictation ducking is preserved. Recovery assumes the intended scalar is `1.0`; intentional non-unity scalar settings are outside its scope.

The observer uses an event subscription, with one daily audit snapshot. Private, size-limited JSONL logs and version-scoped counters are stored in `~/.local/state/chrome-volume-guard/`. Synthetic repairs are counted separately. `--report` reports evidence; inactivity alone never means the bug is fixed, and the service never stops or deletes itself.

Files:

- `chrome-volume-guard.py`: observer and read-only `--report`.
- `chrome_volume_audit.py`: bounded journal, version tracking and retirement assessment.
- `chrome-volume-probe.py`: optional lifecycle diagnostic using silent, unlinked probe streams. It does not patch Codex, defers during dictation, and reports unsupported helper versions without assuming a fix.
- `chrome-volume-guard.service`: systemd user unit.

Tested on Ubuntu 26.04 with PipeWire and WirePlumber. Requires Python 3.9+, Linux pidfds, `pw-dump`, `pw-cli`, `pw-cat` and systemd. The unit expects the scripts under `~/.local/libexec/`. Software versions are collected with `dpkg-query` when available.
