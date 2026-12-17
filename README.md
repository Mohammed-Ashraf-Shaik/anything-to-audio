---
title: SonicAM Universal Audio Recognition Engine
emoji: ☕
colorFrom: yellow
colorTo: red
sdk: docker
app_port: 7860
pinned: false
---

# SonicAM

Identify music from a recording, a file or a public link. You can also search by title and artist.

[Open the website](https://anything-to-audio-am.vercel.app/) · [Published Android releases](https://github.com/Mohammed-Ashraf-Shaik/anything-to-audio/releases) · [Report a problem](https://github.com/Mohammed-Ashraf-Shaik/anything-to-audio/issues)

## Using SonicAM

**SonicAM 1.3.2** shares the same recognition and playback code on the website and Android. Each installation has its own history. The interface is bundled with the app. Recognition needs an internet connection. Tap the status indicator at the top to check the connection again.

- **Link or search** accepts a public URL, shared text containing a link, or a song and artist. Share a single video, Short, Reel or post. A whole channel or profile can contain many songs. Private, restricted and expired links can fail. Try a clip you have permission to use.
- **Upload** accepts audio and video up to 100 MB. Common formats include MP3, WAV, M4A, FLAC, MP4, MOV and WebM. On Android, SonicAM tries to extract up to 45 seconds of audio from compatible videos and large files on your device. For unsupported codecs, sending the original file may require the larger upload server. If it is unavailable, try a clip under 4 MB.
- **Mic** requests access when you start listening. Play a clear part of the song, then tap again to submit. Switching tabs or leaving the app during recording discards the recording. If Android has blocked access, allow the microphone under the app's permissions. For browser recording, use HTTPS or localhost.

An **Audio match** comes from fingerprinting. A **Suggested song** can come from the title, tags, search or other metadata. No service can identify every recording. Background conversations, remixes and very short clips can reduce accuracy.

### Listening to a match

Tap Play or Pause in the result card. Playback never starts by itself. The player uses a matching catalog preview when one is available. For audio matches without a working preview it can replay the recognized clip from Instagram, the selected file or your microphone recording. The label identifies the source. The links below the player open music services for full songs.

## Data handling

For supported YouTube and Instagram links, Android first checks the public video or embed page on that platform for a music credit. It sends the media ID without tracking parameters and uses no account credentials. For an uncredited public Instagram video, it can read audio from the post and submit a clip of up to 45 seconds. An Instagram carousel link with an explicit slide number selects that slide. Otherwise the app can try up to three public videos. Explicit song credits in captions can be checked against the music catalog. When these sources are unavailable, the app tries the recognition service with the shared link. Other links, searches, selected media or extracted clips and submitted microphone recordings are sent to that service. The hosted app can retry on the other configured server. Recognition and enrichment use external music services. For recognized Instagram audio, the website can receive up to 30 seconds of the clip in the recognition response. The app can also replay a clip directly from device memory. Source clips and recordings are excluded from history. Preview searches send only the title and artist. Recent results are stored locally and can be cleared from History. Only upload content you are comfortable sharing with those services.

## Run the server

Use Python 3.12, FFmpeg and ffprobe. Install Tesseract for optional video text recognition. From the repository root, run

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 7860
```

Open [the local app](http://127.0.0.1:7860/) or check [server health](http://127.0.0.1:7860/api/health). Docker deployments also listen on port 7860 by default. The website uses its own origin. The Android backend origin is set in `mobile/build_bundle.py`.

## Test

Use Node.js 22 and the Python environment above. The mobile tests use Chromium, simulated recording devices, mock HTTP responses and locally generated media.

```sh
python -m pip install httpx playwright
python -m unittest discover -s tests
npm ci --prefix mobile --legacy-peer-deps
python mobile/build_bundle.py
python -m playwright install --with-deps chromium
python tests/mobile_smoke.py -v
```

## Build an Android preview

Install JDK 17 and the Android SDK. After installing the mobile dependencies, run the following in a clean checkout. Expo regenerates the native Android project, so keep customizations in the Expo configuration.

```sh
cd mobile
export SONICAM_VARIANT=preview
python3 build_bundle.py
npx expo prebuild --platform android --clean --no-install
cd android
NODE_ENV=production ./gradlew :app:assembleRelease -Pexpo.useLegacyPackaging=true
```

The standalone test APK is written to `mobile/android/app/build/outputs/apk/release/app-release.apk`. Rebuild the HTML bundle whenever the frontend changes. Check microphone permissions, file picking, backgrounding, cancellation and network recovery on the target phone before release.

The **Build Android APK** workflow creates preview artifacts for pull requests. Publishing requires manually running it on main with **publish** enabled. Configure GitHub Actions secrets `ANDROID_KEYSTORE_BASE64`, `ANDROID_STORE_PASSWORD`, `ANDROID_KEY_ALIAS` and `ANDROID_KEY_PASSWORD`. Keep signing material outside the repository. Before publishing, replace any previously exposed signing material and plan the upgrade path for existing installations.

## Credits

Developed by [Mohammad Ashraf Shaik](https://github.com/Mohammed-Ashraf-Shaik). SonicAM uses [Shazamio](https://github.com/dotX12/Shazamio), [yt-dlp](https://github.com/yt-dlp/yt-dlp) and FFmpeg. The mobile bundle includes unmodified [Mediabunny 1.66.8 source](https://www.npmjs.com/package/mediabunny/v/1.66.8) distributed under the [Mozilla Public License 2.0](https://www.mozilla.org/MPL/2.0/).

SonicAM is licensed under the MIT License.
