import io
import wave
import math
import struct
import asyncio
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backend.config import FFMPEG_PATH, TEMP_DIR
from backend.media_processor import MediaProcessor, _split_ranked_title_segments
from backend.recognizer import SongRecognizer, GENERIC_FILENAME_RE, _extract_provider_links
from backend.main import app


def _make_sine_wav_bytes(duration_sec: float = 3.0, rate: int = 44100, freq: float = 440.0) -> bytes:
    """Create a valid uncompressed PCM WAV buffer for testing."""
    buf = io.BytesIO()
    nframes = int(duration_sec * rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        frames = bytearray()
        for i in range(nframes):
            val = int(12000 * math.sin(2 * math.pi * freq * i / rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


class TestMediaProcessor(unittest.TestCase):
    def test_normalize_preserves_facebook_video_id_and_strips_tracking(self):
        url = "https://www.facebook.com/watch/?v=1234567890&fbclid=IwAR0xyz&utm_source=share"
        clean, is_direct, platform = MediaProcessor.normalize_video_url(url)
        self.assertEqual(platform, "facebook")
        self.assertFalse(is_direct)
        self.assertIn("v=1234567890", clean)
        self.assertNotIn("fbclid", clean)
        self.assertNotIn("utm_source", clean)

    def test_normalize_case_insensitive_youtube_mobile_and_shorts(self):
        clean_music, _, plat1 = MediaProcessor.normalize_video_url("https://MUSIC.YOUTUBE.COM/watch?v=dQw4w9WgXcQ&si=track123")
        self.assertEqual(plat1, "youtube")
        self.assertEqual(clean_music, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

        clean_short, _, plat2 = MediaProcessor.normalize_video_url("https://youtube.com/shorts/dQw4w9WgXcQ?feature=share")
        self.assertEqual(plat2, "youtube")
        self.assertEqual(clean_short, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    def test_ssrf_blocks_private_loopback_and_non_http(self):
        bad_urls = [
            "http://127.0.0.1:8000/secret",
            "http://localhost/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/internal",
            "http://192.168.1.1/router",
            "file:///etc/passwd",
            "ftp://example.com/file.mp3",
        ]
        for bad in bad_urls:
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad}"):
                MediaProcessor.validate_public_url(bad)

    def test_json_ld_and_embed_normalization_for_websites(self):
        sample_html = """
        <html>
          <head>
            <title>My Music Blog Post</title>
            <script type="application/ld+json">
              {
                "@context": "https://schema.org",
                "@type": "MusicRecording",
                "name": "Snowman",
                "byArtist": {"@type": "MusicGroup", "name": "Sia"},
                "audio": {"@type": "AudioObject", "contentUrl": "https://cdn.example.com/snowman.mp3"}
              }
            </script>
          </head>
          <body>
            <iframe src="https://www.youtube-nocookie.com/embed/gset79KMmt0?autoplay=1"></iframe>
          </body>
        </html>
        """
        streams, embeds, hint = MediaProcessor._extract_json_ld_media(sample_html)
        self.assertIn("https://cdn.example.com/snowman.mp3", streams)
        self.assertEqual(hint, {"title": "Snowman", "artist": "Sia"})

        self.assertEqual(
            MediaProcessor._normalize_embed_url("//www.youtube-nocookie.com/embed/gset79KMmt0?autoplay=1", "https://blog.example.com"),
            "https://www.youtube.com/watch?v=gset79KMmt0",
        )
        self.assertEqual(
            MediaProcessor._normalize_embed_url(
                "https://w.soundcloud.com/player/?url=https%3A//soundcloud.com/artist/track&auto_play=false",
                "https://blog.example.com",
            ),
            "https://soundcloud.com/artist/track",
        )
        self.assertEqual(
            MediaProcessor._normalize_embed_url("https://open.spotify.com/embed/track/7qiZfU4dY1lWllzX7mPBI3", "https://blog.example.com"),
            "https://open.spotify.com/track/7qiZfU4dY1lWllzX7mPBI3",
        )

    def test_music_service_platform_hints_and_root_guard(self):
        _, _, p_sp = MediaProcessor.normalize_video_url("https://open.spotify.com/track/7qiZfU4dY1lWllzX7mPBI3?si=xyz")
        _, _, p_am = MediaProcessor.normalize_video_url("https://music.apple.com/us/album/shape-of-you/1193701079?i=1193701392")
        _, _, p_dz = MediaProcessor.normalize_video_url("https://www.deezer.com/en/track/3135556")
        _, is_hls, _ = MediaProcessor.normalize_video_url("https://cdn.example.com/stream/playlist.m3u8")
        self.assertEqual(p_sp, "spotify")
        self.assertEqual(p_am, "apple_music")
        self.assertEqual(p_dz, "deezer")
        self.assertTrue(is_hls)

        self.assertIsNone(asyncio.run(MediaProcessor.resolve_music_service_url("https://open.spotify.com/", "spotify")))

    def test_wav_duration_and_slicing(self):
        wav_path = MediaProcessor.generate_temp_path("wav")
        try:
            wav_path.write_bytes(_make_sine_wav_bytes(duration_sec=20.0))
            dur = MediaProcessor.get_wav_duration(wav_path)
            self.assertAlmostEqual(dur, 20.0, delta=0.1)

            sliced = MediaProcessor.slice_wav_window(wav_path, start_seconds=8.0, duration_seconds=6.0)
            self.assertIsNotNone(sliced)
            try:
                self.assertAlmostEqual(MediaProcessor.get_wav_duration(sliced), 6.0, delta=0.1)
            finally:
                MediaProcessor.cleanup_file(sliced)

            # Out-of-bounds window returns None gracefully
            self.assertIsNone(MediaProcessor.slice_wav_window(wav_path, start_seconds=19.5, duration_seconds=5.0))
        finally:
            MediaProcessor.cleanup_file(wav_path)


class TestSongRecognizer(unittest.TestCase):
    def test_generic_filename_rejected_from_guessing(self):
        for name in ("WhatsApp Audio 2026", "IMG_4521", "recording_01", "sample upload", "ambient_mic", "Screen Recording 2026"):
            self.assertIsNotNone(GENERIC_FILENAME_RE.match(name), f"Should reject generic name: {name}")
        for real_query in ("Snowman Sia", "Catch Me toephank", "I Wanna Be Yours"):
            self.assertIsNone(GENERIC_FILENAME_RE.match(real_query), f"Should allow real song query: {real_query}")

    def test_no_false_positive_on_filename_when_unmatched(self):
        async def _run():
            rec = SongRecognizer()
            wav_path = MediaProcessor.generate_temp_path("wav")
            wav_path.write_bytes(_make_sine_wav_bytes(duration_sec=4.0))
            try:
                with patch.object(rec.shazam, "recognize", new=AsyncMock(return_value={"matches": []})):
                    res = await rec.recognize_audio_file(
                        wav_path,
                        source_info={"filename": "Love Story.mp3"},
                        allow_metadata_fallback=False,
                    )
                    self.assertTrue(res["success"])
                    self.assertFalse(res["matched"])
            finally:
                MediaProcessor.cleanup_file(wav_path)

        asyncio.run(_run())

    def test_multi_window_probe_matches_on_second_window(self):
        async def _run():
            rec = SongRecognizer()
            wav_path = MediaProcessor.generate_temp_path("wav")
            wav_path.write_bytes(_make_sine_wav_bytes(duration_sec=34.0))
            fake_track = {
                "track": {
                    "title": "Test Track",
                    "subtitle": "Test Artist",
                    "genres": {"primary": None},
                    "hub": {"actions": [], "options": [], "providers": []},
                    "sections": [],
                },
                "matches": [{"offset": 15.2}],
            }
            calls = []

            async def _mock_recognize(path, proxy=None):
                calls.append(path)
                if len(calls) == 1:
                    return {"matches": []}
                return fake_track

            try:
                with patch.object(rec.shazam, "recognize", side_effect=_mock_recognize), \
                     patch.object(MediaProcessor, "search_catalog_by_candidates", new=AsyncMock(return_value=None)):
                    res = await rec.recognize_audio_file(wav_path, allow_metadata_fallback=False)
                    self.assertTrue(res["matched"])
                    self.assertEqual(res["song"]["title"], "Test Track")
                    self.assertEqual(res["song"]["genre"], "Music")
                    self.assertEqual(res["match_source"], "acoustic_fingerprint")
                    self.assertEqual(len(calls), 2)
            finally:
                MediaProcessor.cleanup_file(wav_path)

        asyncio.run(_run())


class TestFastAPIEndpoints(unittest.TestCase):
    def test_health_and_validation_via_asgi(self):
        async def _run():
            from backend.main import health_check, recognize_url, recognize_file, UrlRecognizeRequest
            from fastapi import HTTPException, UploadFile

            health = await health_check()
            self.assertEqual(health["status"], "healthy")
            self.assertTrue(health["ffmpeg_configured"])
            self.assertIsInstance(FFMPEG_PATH, str)

            # Empty URL should raise 400
            with self.assertRaises(HTTPException) as ctx1:
                await recognize_url(UrlRecognizeRequest(url="   "))
            self.assertEqual(ctx1.exception.status_code, 400)

            # SSRF URL should raise 400
            with self.assertRaises(HTTPException) as ctx2:
                await recognize_url(UrlRecognizeRequest(url="http://127.0.0.1:8000/api/health"))
            self.assertEqual(ctx2.exception.status_code, 400)

            # Unsupported extension should raise 400
            bad_upload = UploadFile(file=io.BytesIO(b"hello"), filename="malware.exe")
            with self.assertRaises(HTTPException) as ctx3:
                await recognize_file(file=bad_upload)
            self.assertEqual(ctx3.exception.status_code, 400)

        asyncio.run(_run())


class TestAdvancedMultiSignal(unittest.TestCase):
    def test_split_ranked_title_segments_prioritizes_song_segment(self):
        title = "Viral Voice Watermark Like KAMI For FREE Tutorial | FUNK BALANÇAR #phonk #brazilianfunk #funk"
        segments = _split_ranked_title_segments(title)
        self.assertGreaterEqual(len(segments), 2)
        self.assertIn("FUNK BALANÇAR", segments)
        self.assertEqual(segments[0], "FUNK BALANÇAR")

    def test_extract_description_candidates(self):
        description = (
            "Check out this voice effect tutorial!\n"
            "Song: FUNK BALANÇAR\n"
            "Track: Anitor - FUNK BALANÇAR (Slowed)\n"
            "Subscribe for more presets https://example.com"
        )
        candidates = MediaProcessor.extract_description_candidates(description)
        self.assertTrue(
            any("FUNK BALANÇAR" in c for c in candidates),
            f"Expected FUNK BALANÇAR in {candidates}",
        )

    def test_extract_url_candidates(self):
        url = "https://example.com/watch/Daft-Punk-Around-The-World?song=Harder%20Better%20Faster%20Stronger"
        candidates = MediaProcessor.extract_url_candidates(url)
        joined = " | ".join(c.lower() for c in candidates)
        self.assertIn("around the world", joined)
        self.assertIn("harder better faster stronger", joined)

    def test_acoustic_rescue_variants_and_recognizer_priority(self):
        async def _run():
            wav_path = TEMP_DIR / "test_rescue_source.wav"
            wav_path.write_bytes(_make_sine_wav_bytes(duration_sec=10.0))
            variants = []
            try:
                variants = await MediaProcessor.create_acoustic_rescue_variants(wav_path)
                self.assertGreaterEqual(len(variants), 1)
                labels = [label for label, _ in variants]
                for label, path in variants:
                    self.assertTrue(path.exists(), f"Missing rescue variant {label}: {path}")
                    self.assertGreater(path.stat().st_size, 44)
                self.assertTrue(
                    any("speed_restore" in lbl or "vocal_suppress" in lbl for lbl in labels),
                    f"Unexpected rescue labels: {labels}",
                )

                # Primary returns empty; first acoustic rescue variant hits (10s clip skips multi-window slicing).
                hit_payload = {
                    "track": {
                        "title": "Catch Me",
                        "subtitle": "toephank",
                        "hub": {"actions": []},
                        "sections": [],
                    }
                }
                call_counter = {"n": 0}

                async def _mock_recognize(_self, _path, *args, **kwargs):
                    call_counter["n"] += 1
                    if call_counter["n"] >= 2:
                        return hit_payload
                    return {}

                recognizer = SongRecognizer()
                with patch("shazamio.Shazam.recognize", new=_mock_recognize), \
                     patch.object(MediaProcessor, "search_catalog_by_candidates", new=AsyncMock(return_value=None)):
                    result = await recognizer.recognize_audio_file(
                        wav_path,
                        source_info={
                            "source_title": "Generic Tutorial | Unused Fallback",
                            "original_filename": "clip.mp4",
                        },
                    )

                self.assertTrue(result["matched"])
                self.assertEqual(result["match_source"], "acoustic_fingerprint")
                self.assertEqual(result["match_variant"], labels[0])
                self.assertEqual(result["song"]["title"], "Catch Me")
                self.assertEqual(result["song"]["artist"], "toephank")
                self.assertGreaterEqual(call_counter["n"], 2)
            finally:
                for _, path in variants:
                    MediaProcessor.cleanup_file(path)
                MediaProcessor.cleanup_file(wav_path)

        asyncio.run(_run())

    def test_snapchat_domain_boundary_and_title_ranking(self):
        snap_url = "https://www.snapchat.com/@lo-fiking/spotlight/W7_EDlXWTBiXAEEniNoMPwAAYY210amF6aXV3AZ2QOggbAZ2QOggHAAAAAQ"
        clean, is_direct, plat = MediaProcessor.normalize_video_url(snap_url)
        self.assertFalse(is_direct)
        self.assertEqual(plat, "snapchat")
        self.assertEqual(MediaProcessor.normalize_video_url("https://t.co/abc123")[2], "twitter")
        self.assertIsNone(MediaProcessor.normalize_video_url("https://app.box.com/s/123")[2])

        snap_title = (
            "16.8K likes, 54 comments, and 4.9K shares | Akh Meri Hass Deve | "
            "Nit Khair Manga | #lyricsreels #musicshorts#SongEdit | "
            "LO-FI KING (@lo-fiking) | Posted Apr 15, 2026 | Spotlight (1)"
        )
        segments = _split_ranked_title_segments(snap_title)
        self.assertGreaterEqual(len(segments), 2)
        self.assertEqual(segments[0], "Nit Khair Manga")
        self.assertFalse(any(s.lower().startswith("spotlight") for s in segments))
        self.assertFalse(any("likes" in s.lower() or s.lower().startswith("posted ") for s in segments))

    def test_acoustic_enrichment_fills_missing_preview_without_overwriting_track(self):
        links = _extract_provider_links(
            {
                "options": [
                    {
                        "actions": [
                            {"type": "applemusicopen", "uri": "https://music.apple.com/subscribe?mttnagencyid=s2n"},
                        ]
                    }
                ],
                "providers": [],
            },
            "Nit%20Khair%20Manga",
        )
        self.assertNotIn("/subscribe", links["apple_music"])
        self.assertIn("/search?term=", links["apple_music"])

        async def _run():
            rec = SongRecognizer()
            wav_path = TEMP_DIR / "test_enrich_source.wav"
            wav_path.write_bytes(_make_sine_wav_bytes(duration_sec=5.0))
            shazam_hit = {
                "track": {
                    "title": "Nit Khair Manga",
                    "subtitle": "Rahat Fateh Ali Khan",
                    "hub": {
                        "actions": [],
                        "options": [
                            {"actions": [{"type": "applemusicopen", "uri": "https://music.apple.com/subscribe?mttn=1"}]}
                        ],
                        "providers": [],
                    },
                    "sections": [],
                },
                "matches": [{"offset": 15.1}],
            }
            cat_hit = {
                "title": 'Nit Khair Manga (from "Raid")',
                "artist": "Rahat Fateh Ali Khan",
                "album": "Top 20 - Romantic Songs 2018",
                "preview_url": "https://audio-ssl.itunes.apple.com/preview.m4a",
                "cover_art": "https://is1-ssl.mzstatic.com/cover/600x600bb.jpg",
                "release_year": "2018",
                "genre": "Bollywood",
                "apple_music": "https://music.apple.com/us/album/nit-khair-manga/1447879287?i=1447879394",
            }
            try:
                with patch.object(rec.shazam, "recognize", new=AsyncMock(return_value=shazam_hit)), \
                     patch.object(MediaProcessor, "search_catalog_by_candidates", new=AsyncMock(return_value=cat_hit)):
                    res = await rec.recognize_audio_file(wav_path)
                self.assertTrue(res["matched"])
                self.assertEqual(res["song"]["title"], "Nit Khair Manga")
                self.assertEqual(res["song"]["artist"], "Rahat Fateh Ali Khan")
                self.assertEqual(res["song"]["album"], "Top 20 - Romantic Songs 2018")
                self.assertEqual(res["song"]["release_year"], "2018")
                self.assertEqual(res["song"]["preview_url"], "https://audio-ssl.itunes.apple.com/preview.m4a")
                self.assertEqual(res["song"]["links"]["apple_music"], "https://music.apple.com/us/album/nit-khair-manga/1447879287?i=1447879394")
            finally:
                MediaProcessor.cleanup_file(wav_path)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
