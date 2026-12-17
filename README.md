<p align="center">
  <img src="docs/logo.png" width="180" alt="Afterglow logo: a glowing mushroom lamp on a wooden table">
</p>

<h1 align="center">Afterglow</h1>

<p align="center">
  <b>Download for Mac:</b>
  <a href="https://github.com/sayyka/afterglow/releases/download/v1.2.0/Afterglow-1.2.0-Apple-silicon.dmg">Apple silicon (M1 and newer)</a>
  or
  <a href="https://github.com/sayyka/afterglow/releases/download/v1.2.0/Afterglow-1.2.0-Intel.dmg">Intel</a>
</p>

A Mac app that makes your smart light follow the music in the room. It listens through the Mac's microphone, so it works with any speaker and any music service.

![Afterglow in Beat mode with lyrics, and on a happy and a chill song](docs/afterglow.png)

- **Beat:** the beat sets the brightness, and the singer takes over when the drums drop out. Brighter sounds shift the color within a palette (Warm, Dusk, Cool or Rainbow).
- **Song:** names the track, judges its mood, and sets a color for happy, energetic, chill or sad. It can also move with the music: the color flows like a slow gradient through nearby shades and swells softly with the beat. If it guesses wrong, pick the right mood and it remembers that for the song.
- **Lyrics:** press the microphone button in either mode. Lines follow the song where timings exist, and Focus fills the window with them.

Press the power button (or the lamp) to start and stop, and drag the slider for brightness. When you stop or quit, your real light goes back to how it was.

## Supported lights

The light must be able to change color and be on the same network as the Mac.

| Brand | Setup | Checked on |
| --- | --- | --- |
| TP-Link Kasa | None for most; some ask for your TP-Link login | A real bulb |
| TP-Link Tapo | TP-Link login | Simulated only |
| Philips Hue | Press the bridge's button once | Simulated only |
| LIFX | None | Simulated only |
| WiZ | Turn on local communication in the WiZ app | Simulated only |
| Govee | Turn on LAN Control in the Govee Home app (selected models) | Simulated only |
| Yeelight | Turn on LAN Control in the Yeelight app | Simulated only |
| Nanoleaf | Hold the power button once | Simulated only |
| WLED | None | Simulated only |
| AiDot (Linkind, OREiN, Winees and others) | Sign in to AiDot once | Simulated only |
| Anything in Home Assistant | Address and access token | Simulated only |

"Simulated only" means it passes tests against a stand-in that speaks the brand's protocol, but nobody has reported trying it on the real thing. If you have one, please open an issue and say how it went.

Brands that only work through their own cloud, such as most Tuya and Smart Life lights, can't be reached directly. If Home Assistant can control yours, Afterglow can use it through that.

## Install

You need macOS 14 or later.

1. Download the disk image for your Mac from the [Releases page](https://github.com/sayyka/afterglow/releases/latest): **Apple-silicon** for M1 and newer, **Intel** for older Macs.
2. Open it and drag Afterglow into Applications.
3. Open Afterglow. The first time, macOS will say it can't check the app, because it isn't notarized by Apple. Close that message, go to System Settings > Privacy & Security, scroll down and click **Open Anyway**. Only do this if you downloaded it from this project's own page.
4. Allow **Microphone** (to hear the music) and **Local Network** (to reach the light). It needs both.

### Or build it yourself

This skips the warning in step 3. You need Python 3.11 or newer (`brew install python@3.12`). In Terminal, from this folder:

```bash
bash build.sh          # builds, checks and installs the app on this Mac
bash build.sh --dmg    # makes a disk image in the dist folder instead
```

## If something isn't right

| What you see | What to do |
| --- | --- |
| No lights found | Turn Afterglow on in System Settings > Privacy & Security > Local Network, then reopen it. If it still isn't there, open Settings, choose **Don't see your light?** and pick its brand. Afterglow shows the step that brand needs and tries again. |
| The microphone is silent | Turn Afterglow on in System Settings > Privacy & Security > Microphone. |
| The light flickers with no music | Lower Sensitivity in Settings. |
| The light barely reacts | Raise Sensitivity, or move the Mac nearer the speaker. |
| The light turns back on after you switch it off elsewhere | Stop Afterglow first. |

A log of songs, scores and errors is kept at `~/Library/Application Support/Afterglow/afterglow.log`. Rebuilding the app can make macOS ask for permissions again.

## How the mood is decided

Each song gets two scores. *Feeling* (sad to happy) comes mostly from its lyrics, then major or minor key, then genre. *Energy* (calm to intense) comes from punch, bass and tempo, then genre. Volume is ignored. It is an estimate, and it only reads English lyrics; other songs are judged by sound and genre.

## Privacy

Recordings never leave the Mac. In Song mode, or when lyrics are on, an audio fingerprint goes to Shazam, and the song's title and artist go to [LRCLIB](https://lrclib.net) to find lyrics. The cover picture is downloaded from the link Shazam returns. Beat mode with lyrics off sends nothing to the internet. Logins and pairing keys are kept in the Mac's Keychain. Signing in to AiDot sends your email and password to AiDot once to fetch your lights' keys; only the keys are saved, and after that the light is controlled over your own network.

Song naming uses the unofficial `shazamio` library, so it could stop working if Shazam changes. The app then judges by sound alone.

## Development

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python run.py
PYTHONPATH=.:tests .venv/bin/pytest tests    # uses pretend lights and a pretend microphone
```

To add a brand, write a module in `afterglow/lights/` with a `find` function and a `Light` class, and list it in `afterglow/lights/__init__.py`. `wled.py` is the shortest one to copy.

The window's source is `design/window.html`. After editing it, run `python design/pack.py` to pack it, with its icons, font and lamp pictures, into `afterglow/ui/index.html`. The lamp is a Blender render (`design/lamp_scene.py`) with the evening light and the lamp's own light saved separately, so the app can recolor it live.

To release a version, change the number in `afterglow/__init__.py`, `Afterglow.spec` and the download links at the top of this file, then push a matching tag such as `v1.1.0`. GitHub builds both disk images and puts them on a draft release for you to check and publish. A disk image made on your own Mac with Homebrew's Python may only open on your macOS version or newer, so share the ones GitHub builds.

## Credits

Icons by [Phosphor](https://phosphoricons.com) (MIT). Typeface: [Mona Sans](https://github.com/github/mona-sans) (OFL). The AiDot protocol comes from AiDot's own [python-aidot](https://github.com/Aidot-Development-Team/python-aidot) library (MIT). Afterglow is not affiliated with any of the brands above.

## License

Afterglow's code is under the [MIT License](LICENSE), copyright 2026 Sachin Kawa.

The downloadable app also contains other people's libraries. One of them, [python-kasa](https://github.com/python-kasa/python-kasa), is under the GPL v3 or later, so the packaged app as a whole is distributed under the GPL v3. All the licenses are inside the app, at `Contents/Resources/Licenses.txt`.
