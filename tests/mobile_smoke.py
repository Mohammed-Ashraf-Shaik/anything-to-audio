"""Run after building the mobile HTML. Browser tests make no external requests."""
import json
import os
from email.parser import BytesParser
from pathlib import Path
import subprocess
import tempfile
import unittest

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://anything-to-audio-am.vercel.app/"
SONG = {
    "success": True, "matched": True, "match_source": "acoustic_fingerprint",
    "song": {"title": "Test song", "artist": "Test artist", "lyrics": ["One", "Two"]},
}


class TestMobile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = (ROOT / "mobile/assets/bundled_html.js").read_text()
        cls.html = json.loads(js.split("BUNDLED_HTML = ", 1)[1].strip().rstrip(";"))
        cls.reader = json.loads(js.split("AUDIO_READER = ", 1)[1].splitlines()[0].rstrip(";"))
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH"),
            args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
        )

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.page = self.browser.new_page(
            viewport={"width": 360, "height": 740}, is_mobile=True, has_touch=True,
            reduced_motion="reduce",
        )
        self.page.set_default_timeout(8000)
        self.errors = []
        self.posts = []
        self.respond = lambda route: route.fulfill(json=SONG)
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.route("**/*", self.handle)
        self.page.goto(ORIGIN)
        expect(self.page.locator("#statusText")).to_have_text("Ready")

    def tearDown(self):
        self.page.close()
        self.assertEqual(self.errors, [])

    def handle(self, route):
        req = route.request
        if req.resource_type == "document":
            route.fulfill(body=self.html, content_type="text/html")
        elif req.url.endswith("/api/health"):
            route.fulfill(json={"status": "healthy", "ffmpeg_configured": True})
        elif req.method == "POST":
            self.posts.append(req)
            self.respond(route)
        else:
            route.abort()

    def post_file(self):
        request = self.posts[-1]
        headers = "Content-Type: " + request.headers["content-type"] + "\r\n\r\n"
        return BytesParser().parsebytes(headers.encode() + request.post_data_buffer).get_payload(0)

    def test_reel_excerpt_play_pause_resume_and_cleanup(self):
        import base64
        audio = subprocess.check_output([
            "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440",
            "-t", "4", "-f", "mp3", "pipe:1",
        ])
        clip = base64.b64encode(audio).decode()
        self.respond = lambda route: route.fulfill(json={**SONG, "source_clip": clip})
        self.page.fill("#urlInput", "https://www.instagram.com/reel/AbcdEfgh123/?bqrl=test")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#previewLabel")).to_have_text("Reel audio")
        self.assertTrue(self.posts[0].post_data_json["include_clip"])
        self.assertNotIn(clip, self.page.evaluate("localStorage.sonic_history"))
        self.assertTrue(self.page.evaluate("audioPreviewElement.paused"))
        self.page.click("#btnPlayPreview")
        self.page.wait_for_function("audioPreviewElement.currentTime > 0.15")
        expect(self.page.locator("#btnPlayPreview")).to_have_accessible_name("Pause audio")
        self.page.click("#btnPlayPreview")
        self.assertTrue(self.page.evaluate("audioPreviewElement.paused"))
        position = self.page.evaluate("audioPreviewElement.currentTime")
        self.page.click("#btnPlayPreview")
        self.page.wait_for_function("p => audioPreviewElement.currentTime > p+0.1", arg=position)
        self.page.evaluate("window.dispatchEvent(new Event('sonicam-background'))")
        self.assertTrue(self.page.evaluate("audioPreviewElement.paused"))
        self.page.click("#btnIdentifyAnother")
        self.assertIsNone(self.page.locator("#audioPreviewElement").get_attribute("src"))

    def test_expired_preview_replaced_after_tap(self):
        stream = ORIGIN + "preview-test.wav"
        audio = subprocess.check_output([
            "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=660",
            "-t", "4", "-f", "wav", "pipe:1",
        ])
        self.page.route(stream, lambda route: route.fulfill(body=audio, content_type="audio/wav"))
        self.page.route("**/api/preview?*", lambda route: route.fulfill(json={"streams": [stream]}))
        self.respond = lambda route: route.fulfill(json={
            **SONG, "song": {**SONG["song"], "preview_url": ORIGIN + "expired.mp3"}})
        self.page.fill("#urlInput", "Song Artist")
        self.page.click("#btnDetectUrl")
        self.page.click("#btnPlayPreview")
        self.page.wait_for_function("audioPreviewElement.currentTime > 0.1")
        self.assertEqual(self.page.evaluate("audioPreviewElement.src"), stream)

    def test_credit_lookup_cancel_pending_play(self):
        requests = []
        # Some WebViews fetch metadata despite preload="none". The stream
        # must be decodable whether or not a browser fetches it early.
        audio = subprocess.check_output([
            "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440",
            "-t", "4", "-f", "mp3", "pipe:1",
        ])
        self.page.route(ORIGIN + "verified.mp3", lambda r: r.fulfill(body=audio, content_type="audio/mpeg"))
        self.page.route("**/api/preview?*", lambda r: requests.append(r))
        self.respond = lambda r: r.fulfill(json={**SONG, "match_source": "content_id"})
        self.page.fill("#urlInput", "https://instagram.com/p/abcd1234/")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#previewLabel")).to_have_text("Finding preview…")
        self.page.evaluate("window.playEvents=0; audioPreviewElement.addEventListener('play', () => playEvents++)")
        self.page.click("#btnPlayPreview")
        self.page.click("#btnPlayPreview")
        requests[0].fulfill(json={"streams": [ORIGIN + "verified.mp3"]})
        expect(self.page.locator("#audioPreviewElement")).to_have_attribute("src", ORIGIN + "verified.mp3")
        self.assertTrue(self.page.evaluate("audioPreviewElement.paused"))
        expect(self.page.locator("#btnPlayPreview")).to_have_accessible_name("Play audio")
        self.assertEqual(self.page.evaluate("window.playEvents"), 0)

    def test_layout_and_link_detection(self):
        for width in [320, 390, 600, 800]:
            self.page.set_viewport_size({"width": width, "height": 780})
            expect(self.page.locator("#statusText")).to_be_visible()
            for target in ["#tabFileBtn", "#tabMicBtn", "#tabLinkBtn"]:
                self.page.click(target)
                self.assertTrue(self.page.evaluate("document.body.scrollWidth <= innerWidth"))
        for value, name in [
            ("shared https://www.snapchat.com/spotlight/abc", "Snapchat"),
            ("https://app.box.com/s/abc", "Web link"),
            ("a song by an artist", "Song or artist"),
            ("https://example.org/track.mp3?token=abc", "Direct Media Stream"),
        ]:
            self.page.fill("#urlInput", value)
            expect(self.page.locator("#detectedPlatformName")).to_have_text(name)
        self.page.fill("#urlInput", "Watch HTTPS://youtu.be/abcdefghijk.")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#resultSection")).to_be_visible()
        self.assertEqual(self.posts[0].post_data_json["url"], "https://youtu.be/abcdefghijk")

    def test_public_credits_skip_legacy_api(self):
        self.page.evaluate("""() => {
          window.calls = [];
          window.ReactNativeWebView = { postMessage(raw) {
            const {type, id, target} = JSON.parse(raw);
            if (type !== 'LOOKUP_SOCIAL') return;
            calls.push(target);
            window.dispatchEvent(new CustomEvent('sonicam-social', {
              detail: {id, song: {title: '🎶 Track', artist: 'Musician'}}
            }));
          }};
        }""")
        cases = [
            ("Watch https://youtube.com/shorts/abcdefghijk?si=share", "youtube", "shorts", "abcdefghijk"),
            ("https://m.youtube.com/watch?v=abcdefghijk&list=123", "youtube", "watch", "abcdefghijk"),
            ("https://www.instagram.com/user/reel/abc-123/?igsh=share", "instagram", "reel", "abc-123"),
            ("https://instagram.com/p/abc-123/", "instagram", "p", "abc-123"),
            ("https://instagram.com/share/reel/token123/", "instagram", "share/reel", "token123"),
        ]
        for url, platform, kind, key in cases:
            self.page.fill("#urlInput", url)
            self.page.click("#btnDetectUrl")
            expect(self.page.locator("#songTitle")).to_have_text("🎶 Track")
            expect(self.page.locator("#matchStatusText")).to_have_text("Suggested song")
            self.assertEqual(self.page.evaluate("calls.at(-1)"), {"platform": platform, "kind": kind, "id": key})
        self.assertFalse(self.posts)

    def test_instagram_original_audio_uses_only_clipped_sound(self):
        cdn = "https://video.example.cdninstagram.com/post.mp4?token=test"
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "public.mp4"
            subprocess.run([
                "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=96x96:r=5",
                "-f", "lavfi", "-i", "sine=frequency=440", "-t", "3", "-c:v", "mpeg4", "-c:a", "aac", str(video),
            ], check=True)
            self.page.route(cdn, lambda route: route.fulfill(
                body=video.read_bytes(), content_type="video/mp4", headers={"access-control-allow-origin": "*"}))
            self.page.evaluate("""([reader, cdn]) => {
              window.ReactNativeWebView = {postMessage(raw) {
                const {id, type, target} = JSON.parse(raw);
                if (type === 'LOAD_AUDIO_READER') {
                  const script = document.createElement('script');
                  script.textContent = reader;
                  document.head.appendChild(script);
                  script.remove();
                } else if (type === 'LOOKUP_SOCIAL') {
                  window.selectedSlide = target.index;
                  const detail = {id, song:{streams:[cdn], query:''}};
                  window.dispatchEvent(new CustomEvent('sonicam-social', {detail}));
                }
              }};
            }""", [self.reader, cdn])
            self.page.fill("#urlInput", "https://instagram.com/p/abc123/?img_index=2")
            self.page.click("#btnDetectUrl")
            expect(self.page.locator("#matchStatusText")).to_have_text("Audio match")
            self.assertEqual(self.page.evaluate("window.selectedSlide"), 2)
            self.assertEqual(len(self.posts), 1)
            self.assertTrue(self.posts[0].url.endswith("/api/recognize/file"))
            part = self.post_file()
            self.assertEqual(part.get_filename(), "clip.m4a")
            types = subprocess.check_output(
                ["ffprobe", "-loglevel", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", "-"],
                input=part.get_payload(decode=True))
            self.assertEqual(types.strip(), b"audio")
            expect(self.page.locator("#previewLabel")).to_have_text("Reel audio")
            self.assertTrue(self.page.evaluate("audioPreviewElement.src.startsWith('blob:')"))
            self.assertNotIn("blob:", self.page.evaluate("localStorage.sonic_history"))

    def test_instagram_caption_needs_catalog_confirmation(self):
        self.page.evaluate("""() => {
          window.ReactNativeWebView = {postMessage(raw) {
            const {id} = JSON.parse(raw);
            const detail = {id, song:{streams:[], query:'Snowman Sia'}};
            window.dispatchEvent(new CustomEvent('sonicam-social', {detail}));
          }};
        }""")
        self.page.route("https://itunes.apple.com/**", lambda route: route.fulfill(
            json={"results": [{"trackName": "Chandelier", "artistName": "Sia"},
                              {"trackName": "Snowman", "artistName": "Sia"}]},
            headers={"access-control-allow-origin": "*"}))
        self.page.fill("#urlInput", "https://instagram.com/reel/abc123/")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#songTitle")).to_have_text("Snowman")
        expect(self.page.locator("#matchStatusText")).to_have_text("Suggested song")
        self.assertFalse(self.posts)

    def test_cancel_social_lookup_and_fallback(self):
        self.page.evaluate("""() => {
          window.calls = [];
          window.ReactNativeWebView = {postMessage(raw) { calls.push(JSON.parse(raw)); }};
          window.reply = (id, song) => window.dispatchEvent(new CustomEvent('sonicam-social', {detail:{id, song}}));
        }""")
        self.page.fill("#urlInput", "https://youtu.be/abcdefghijk")
        self.page.click("#btnDetectUrl")
        self.page.click("#btnCancelPipeline")
        self.assertEqual(self.page.evaluate("calls.at(-1).type"), "CANCEL_SOCIAL")
        self.page.fill("#urlInput", "https://instagram.com/reel/abc123/")
        self.page.click("#btnDetectUrl")
        self.page.evaluate("reply(calls[0].id, {title:'Late', artist:'Ignored'})")
        expect(self.page.locator("#resultSection")).to_be_hidden()
        self.page.evaluate("reply(calls.at(-1).id, null)")
        expect(self.page.locator("#matchStatusText")).to_have_text("Audio match")
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0].post_data_json["url"], "https://instagram.com/reel/abc123/")

    def test_ignore_unverified_legacy_card(self):
        self.respond = lambda route: route.fulfill(json={**SONG, "match_source": "content_id",
                                                        "song": {"title": "A person", "artist": "Actor"}})
        self.page.fill("#urlInput", "https://youtube.com/shorts/abcdefghijk")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#notFoundSection")).to_be_visible()
        expect(self.page.locator("#resultSection")).to_be_hidden()
        self.page.click("#btnOpenHistory")
        expect(self.page.locator(".history-item")).to_have_count(0)

    def test_failover_history_and_back(self):
        def respond(route):
            if len(self.posts) == 1:
                route.fulfill(status=200, content_type="text/html", body="<html>Unavailable</html>")
            else:
                route.fulfill(json={**SONG, "match_source": "catalog_lookup"},
                              headers={"access-control-allow-origin": "*"})
        self.respond = respond
        self.page.fill("#urlInput", "artist - song")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#matchStatusText")).to_have_text("Suggested song")
        self.assertEqual(len(self.posts), 2)
        self.assertNotEqual(self.posts[0].url, self.posts[1].url)
        self.page.click("#btnOpenHistory")
        expect(self.page.locator(".history-item")).to_have_count(1)
        self.assertTrue(self.page.evaluate("window.sonicamBack()"))
        expect(self.page.locator("#historyDrawer")).to_be_hidden()
        self.page.reload()
        self.page.click("#btnOpenHistory")
        self.page.click(".history-item")
        expect(self.page.locator("#lyricsText")).to_have_text("One\nTwo")

    def test_preview_is_not_a_match_against_the_source(self):
        self.respond = lambda route: route.fulfill(json={
            **SONG, "source_info": {"fallback_song": SONG["song"]},
        })
        self.page.fill("#urlInput", "https://youtu.be/abcdefghijk")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#matchStatusText")).to_have_text("Suggested song")
        expect(self.page.locator("#matchSourceBadge")).to_have_text("CATALOG MATCH")

    def test_offline_recovery(self):
        self.page.context.set_offline(True)
        expect(self.page.locator("#statusText")).to_have_text("Offline")
        self.page.fill("#urlInput", "Test song")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#pipelineSection")).to_be_hidden()
        self.assertEqual(self.posts, [])
        self.page.context.set_offline(False)
        expect(self.page.locator("#statusText")).to_have_text("Ready")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#matchStatusText")).to_have_text("Audio match")

    def test_cancel_during_upload_preparation(self):
        self.page.evaluate("""() => {
          window.sonicamAudioClip = () => new Promise(r => window.finishClip = r);
        }""")
        self.page.click("#tabFileBtn")
        self.page.set_input_files("#fileInput", {"name": "file.mp4", "mimeType": "video/mp4", "buffer": b"x"*1024})
        self.page.click("#btnDetectFile")
        self.page.click("#btnCancelPipeline")
        self.page.click("#tabLinkBtn")
        self.page.fill("#urlInput", "New search")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#resultSection")).to_be_visible()
        self.page.evaluate("window.finishClip(null)")
        self.page.wait_for_timeout(100)
        self.assertEqual(len(self.posts), 1)
        expect(self.page.locator("#pipelineSection")).to_be_hidden()
        expect(self.page.locator("#songTitle")).to_have_text("Test song")

    def test_cancel_inflight_then_retry(self):
        self.page.evaluate("""() => {
          const original = window.fetch;
          window.fetch = (url, options) => {
            if (!url.includes('recognize')) return original(url, options);
            window.fetch = original;
            return new Promise((resolve, reject) => {
              options.signal.addEventListener('abort', () => {
                window.aborted = true;
                reject(new DOMException('Cancelled', 'AbortError'));
              });
            });
          };
        }""")
        self.page.fill("#urlInput", "Cancel me")
        self.page.click("#btnDetectUrl")
        self.page.click("#btnCancelPipeline")
        self.assertTrue(self.page.evaluate("window.aborted"))
        self.page.fill("#urlInput", "Try again")
        self.page.click("#btnDetectUrl")
        expect(self.page.locator("#songTitle")).to_have_text("Test song")
        self.assertEqual(len(self.posts), 1)

    def test_android_video_with_trailing_index(self):
        self.assertNotIn("EncodedPacketSink", self.html)
        self.assertTrue(self.page.evaluate("typeof window.sonicamAudioClip === 'undefined'"))
        self.page.evaluate("""reader => {
            window.ReactNativeWebView = { postMessage(message) {
                if (JSON.parse(message).type !== 'LOAD_AUDIO_READER') throw Error('Unexpected request');
                const script = document.createElement('script');
                script.textContent = reader;
                document.head.appendChild(script);
                script.remove();
            } };
        }""", self.reader)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "movie.mp4"
            subprocess.run([
                "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=96x96:r=5",
                "-f", "lavfi", "-i", "sine=frequency=440", "-t", "5",
                "-c:v", "mpeg4", "-c:a", "aac", str(path),
            ], check=True)
            # Place the MP4 index past the old 50 MiB read limit.
            data = path.read_bytes()
            offset = data.rindex(b"moov") - 4
            with path.open("wb") as f:
                f.write(data[:offset])
                size = 51 * 1024 * 1024
                f.write(size.to_bytes(4, "big") + b"free")
                f.seek(size - 8, 1)
                f.write(data[offset:])
            self.page.click("#tabFileBtn")
            self.page.set_input_files("#fileInput", path)
            self.page.click("#btnDetectFile")
            expect(self.page.locator("#resultSection")).to_be_visible()
            part = self.post_file()
            self.assertEqual(part.get_filename(), "clip.m4a")
            audio = part.get_payload(decode=True)
            self.assertLess(len(audio), 200000)
            codec = subprocess.check_output([
                "ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", "pipe:0",
            ], input=audio)
            self.assertEqual(codec.strip(), b"aac")

    def test_microphone_record_cancel_and_send(self):
        self.page.click("#tabMicBtn")
        self.page.click("#btnRecordMic")
        expect(self.page.locator("#micTimer")).to_be_visible()
        self.page.click("#tabLinkBtn")
        expect(self.page.locator("#micTimer")).to_be_hidden()
        self.assertEqual(self.posts, [])
        self.page.click("#tabMicBtn")
        self.page.click("#btnRecordMic")
        expect(self.page.locator("#micTimer")).to_be_visible()
        self.page.wait_for_timeout(2150)
        self.page.click("#btnRecordMic")
        expect(self.page.locator("#resultSection")).to_be_visible()
        self.assertEqual(len(self.posts), 1)
        part = self.post_file()
        self.assertEqual(part.get_param("name", header="content-disposition"), "audio_blob")
        self.assertGreater(len(part.get_payload(decode=True)), 500)

    def test_permission_dialog_and_background_recording_are_distinct(self):
        self.page.click("#tabMicBtn")
        self.page.evaluate("""() => {
          const getMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
          navigator.mediaDevices.getUserMedia = async (options) => {
            window.dispatchEvent(new Event('sonicam-background'));
            navigator.mediaDevices.getUserMedia = getMedia;
            throw new DOMException('', 'NotAllowedError');
          };
        }""")
        self.page.click("#btnRecordMic")
        expect(self.page.locator("#micStatusText")).to_contain_text("blocked")
        self.page.click("#btnRecordMic")
        expect(self.page.locator("#micTimer")).to_be_visible()
        self.page.evaluate("window.dispatchEvent(new Event('sonicam-background'))")
        expect(self.page.locator("#micTimer")).to_be_hidden()
        expect(self.page.locator("#micStatusText")).to_contain_text("cancelled")
        self.assertEqual(self.posts, [])

    def test_denied_permission_and_recorder_error(self):
        self.page.click("#tabMicBtn")
        self.page.evaluate("""() => {
          navigator.mediaDevices.getUserMedia = async () => {throw new DOMException('', 'NotAllowedError')};
        }""")
        self.page.click("#btnRecordMic")
        expect(self.page.locator("#micStatusText")).to_contain_text("blocked")
        self.page.evaluate("""() => {
          navigator.mediaDevices.getUserMedia = async () => ({getTracks: () => [{stop() { window.stopped = true; }}]});
          window.MediaRecorder = class { constructor() { throw new Error('No codec'); } };
        }""")
        self.page.click("#btnRecordMic")
        self.assertTrue(self.page.evaluate("window.stopped"))
        expect(self.page.locator("#btnRecordMic")).to_be_enabled()
        self.assertEqual(self.posts, [])


if __name__ == "__main__":
    unittest.main()
