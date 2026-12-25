# Whisper Route setup

Whisper Route uses Omarchy’s built-in bar, NetworkManager, Python 3 and the `python-gobject` package. The recovery notification uses `notify-send` and `wl-copy`. We tested Omarchy 4.6.1-1 with Superwhisper for Linux 1.4.1.

If your bar has no audio icon, replace `--before omarchy.audio` with `--section right` in the commands below and in the [Git instructions](README.md#install-with-git).

## Install from a download

Download [whisper-route-0.5.0.zip](https://github.com/pcetner/omarchy-whisper-route/releases/download/v0.5.0/whisper-route-0.5.0.zip). Run these commands from the download folder for a first installation.

```bash
mkdir -p ~/.config/omarchy/plugins
unzip -n whisper-route-0.5.0.zip -d ~/.config/omarchy/plugins
omarchy plugin validate ~/.config/omarchy/plugins/pcetner.whisper-route
omarchy-shell shell rescanPlugins
omarchy plugin disable superwhisper.panel
omarchy plugin enable pcetner.whisper-route --before omarchy.audio
```

Then [choose your modes](README.md#choose-your-modes).

## Update or remove

For installations through Git, run `omarchy plugin update pcetner.whisper-route`.

To restore the original Superwhisper panel and remove Whisper Route, run these commands. Superwhisper keeps the last selected mode.

```bash
omarchy plugin disable pcetner.whisper-route
omarchy plugin enable superwhisper.panel --before omarchy.audio
omarchy plugin remove pcetner.whisper-route
```

## How recovery works

Whisper Route checks for internet access and remaining Cloud words between dictations. If no selected mode is available, Superwhisper keeps the current mode. Check the panel before speaking.

After a Cloud failure, Whisper Route looks for one matching recording in the ten most recent History entries. Superwhisper retries the recording once with a compatible offline model. You can copy the result from History even after the notification closes.

Recovery requires saved audio. A new dictation or a restart can interrupt recovery. Whisper Route never pastes recovered text automatically.

## Save power

To unload offline models after one minute of inactivity, run both commands.

```bash
superwhisper general set voiceModelActiveDelay 60
superwhisper general set linux.autoUnloadModels true
```
