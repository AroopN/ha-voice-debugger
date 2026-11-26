# Home Assistant Voice Debugger

Use this app after an Assist command is missed or misunderstood. It plays back the recordings Home Assistant wrote while processing your voice command and shows recent trace details when a match is available.

## Install

1. In Home Assistant OS, go to **Settings → Apps → Install app**.
2. Open the menu, choose **Repositories**, and add the URL of the repository that contains this app. For local development, copy the entire `voice_debugger` directory into the local apps share and check for updates in the app store.
3. Install **Home Assistant Voice Debugger**, select **Start**, then select **Open Web UI**. Use a Home Assistant administrator account.

This experimental preview targets Home Assistant OS on amd64 and aarch64. It has been checked on a live amd64 system with Core 2026.10.4, including an ESPHome voice satellite with on-device wake word detection. Wake audio from wake-word detection in Home Assistant and aarch64 installs have not been checked on a live system yet. The app has no configuration options. The implementation uses the recording layout and trace fields in Home Assistant Core 2026.10 and 2026.11. [Home Assistant app repository guide](https://contributors.home-assistant.io/apps/guides/repository/)

## Record a reproduction

1. Add the following to Home Assistant's `configuration.yaml`. If an `assist_pipeline` section already exists, add only the `debug_recording_dir` entry under it.

   ```yaml
   assist_pipeline:
     debug_recording_dir: /share/assist-voice-debug
   ```

2. Check your configuration and restart Home Assistant Core. Home Assistant creates the directory.
3. Reproduce the problem with an Assist device. Wait for the run to finish.
4. Open **Voice Debugger**, reload the run list, and select the newest recording for that device. Play the speech-to-text audio and read the transcript when it’s available.

Home Assistant writes the wake audio only when wake detection runs on Home Assistant. A command from a browser or app may have no device associated with it. A device identifies the recording source. A room label may differ. [Assist debug recording documentation](https://www.home-assistant.io/integrations/assist_pipeline/#debug-recordings)

## Stop recording and clean up

Remove `debug_recording_dir` from `configuration.yaml` and restart Home Assistant Core. Then remove individual recordings or the entire `assist-voice-debug` folder from Home Assistant’s shared directory using your usual file management tool. This leaves Home Assistant’s in-memory traces and any backups in place.

Home Assistant can capture private background speech while listening for a server-side wake word. It keeps writing these files while recording is enabled. The viewer has no automatic purge. Use a short recording window and delete captured audio when you finish.

## Troubleshooting

| What you see | What to check |
| --- | --- |
| No recordings | Confirm the exact path in YAML, restart Home Assistant Core, and reproduce a command through Assist. Reload after the run finishes. |
| Wake audio missing | Play the speech-to-text clip if present. An on-device wake engine does not create a server-side wake recording. |
| Audio is available but the transcript is missing | The trace may have expired, Assist may have produced no transcript, or several recent traces may match. Home Assistant stores a small in-memory trace history per pipeline. Try one command and reload soon after it finishes. |
| A satellite run has audio that stops early and no transcript | The satellite lost its connection to Home Assistant during the run, often because of a weak Wi-Fi signal. The viewer shows the partial audio as recorded. Check the satellite's signal strength and try again. |
| The speaker name is missing | The app shows a device identifier when it can’t get a name. A run without a registered device can still have audio. |

## Access and privacy

The app serves its interface through Home Assistant Ingress without exposing a separate host port. Its Supervisor credential can access the Home Assistant Core API as an administrator. The app uses it to read Assist traces and device names. It makes no cloud calls and does not ask Home Assistant to repeat a command. Assist itself still follows your existing voice provider settings.

The app mounts the Home Assistant share read-only and reads debug recordings under `/share/assist-voice-debug`. Clean up those recordings manually after disabling debug recording.

Report issues through the project’s GitHub repository. Include the Core version and a description. Leave tokens, device identifiers, transcripts, and private recordings out of the report. [MIT License](../LICENSE)
