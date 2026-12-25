# Whisper Route for Omarchy

Whisper Route switches Superwhisper to an offline model when you lose internet access or run out of Cloud words. When Cloud is available again, Whisper Route switches back.

<img src="preview.png" width="360" alt="Superwhisper with Cloud as the preferred mode and Offline Lite as the backup">

## Install with Git

Install Superwhisper for Linux and download **Offline Lite** or **Offline** in Superwhisper settings.

Run the first command and choose **No** when Omarchy asks to enable the plugin. The next two commands replace the original panel so you see only one Superwhisper icon.

```bash
omarchy plugin add https://github.com/pcetner/omarchy-whisper-route.git
omarchy plugin disable superwhisper.panel
omarchy plugin enable pcetner.whisper-route --before omarchy.audio
```

## Choose your modes

1. Click the Superwhisper icon and open **Processing → Switch automatically**.
2. Choose **Preferred** and **Backup**, then select **Turn on automatic switching**.

Cloud sends audio to Superwhisper. To keep audio on your device, select **Offline** or **Offline Lite** directly under **Processing**.

Keep **History** on so Whisper Route can retry failed Cloud dictations offline. After recovery, click **Copy text** in the notification.

[Other installation options, updates and removal](GUIDE.md) · [License](LICENSE) · [Superwhisper credits](LICENSE.superwhisper)
