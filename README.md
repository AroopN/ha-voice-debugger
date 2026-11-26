# Home Assistant Voice Debugger

> **Experimental preview.** Installed and checked on Home Assistant OS 18.3 (amd64) with Core 2026.10.4, with runs that have no device and with an ESPHome voice satellite (ReSpeaker Lite, wake word detected on the device). Playback, device names, transcripts, errors and ambiguous runs behaved as described below. Not yet checked on a live system: wake audio from wake-word detection in Home Assistant, and installs on aarch64 (CI builds the image). Reports from those setups are welcome.

![Voice Debugger showing three demo runs, the selected run's transcript, and its audio player](docs/screenshot.png)

**Hear what Assist actually heard.** After a bad voice command, play the audio Home Assistant captured and check the transcript beside it. See which voice device recorded it and whether Home Assistant reported an error.

The viewer reads the debug recordings Assist already knows how to make. It runs on your Home Assistant host and needs no separate account or speech service.

## Try it

### Preview with synthetic recordings

With Python 3.12 or later, run from this checkout. The demo listens on your own computer and uses generated audio fixtures.

```sh
cd voice_debugger
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m voice_debugger --demo
```

Open [http://127.0.0.1:8099](http://127.0.0.1:8099) and choose a sample run.

### Connect to Home Assistant

The app targets Home Assistant OS on amd64 and aarch64, with Assist recording and trace behavior from Home Assistant Core 2026.10 and 2026.11. Add this repository to the Home Assistant app store to install it, or copy the `voice_debugger` folder into the local apps directory for testing. Follow the [Home Assistant setup guide](voice_debugger/DOCS.md).

The app mounts the share read-only and uses Home Assistant’s administrator-level Core API access to read recent traces and device names.

**Record only while debugging.** Home Assistant can capture background conversations when it detects the wake word on the server. Stop recording and clear the debug folder once you’re done.

## What you can inspect

- **Audio** for speech-to-text and, when Home Assistant detects the trigger itself, wake-word detection.
- **Device and pipeline** from the recording, with the Home Assistant device name when available.
- **Transcript or reported error** when a recent trace can be uniquely inferred. Assist does not give recordings and traces a shared ID, so the viewer labels the inferred match and leaves ambiguous or expired ones unmatched.

## Development

Install the demo dependencies above, then run from the repository root.

```sh
PYTHONPATH=voice_debugger python -m unittest discover -s tests -v
```

For a bug report, describe the Home Assistant Core version, device type, expected behavior, and actual behavior. Share synthetic test data or redacted output. Keep recordings and transcripts private unless everyone captured agrees to share them.

Released under the [MIT License](LICENSE). Independent community project.
