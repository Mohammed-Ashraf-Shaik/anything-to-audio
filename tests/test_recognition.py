"""Regression tests use real multipart requests and local FFmpeg, with no catalog network calls."""
import asyncio
import io
import subprocess
import unittest
from pathlib import Path
import wave
from unittest.mock import AsyncMock, patch

import httpx

from backend.config import FFMPEG_PATH, TEMP_DIR
from backend.main import app, recognizer
from backend.media_processor import MediaProcessor
from backend.recognizer import SongRecognizer


class TestSearch(unittest.TestCase):
    def test_domain_and_signed_media_links(self):
        for url in (
            "https://cdn.example.com/Song_(mix).flac?s=abc%20x&ref=id&empty=",
            "https://cdn.example.com/movie.MTS?si=abc%2Fdef#part",
            "https://cdn.example.com/recording.amr",
        ):
            self.assertEqual(MediaProcessor.normalize_video_url(url), (url, True, None))
        unrelated = "https://example.org/blog/youtube.com/shorts/123"
        self.assertEqual(MediaProcessor.normalize_video_url(unrelated), (unrelated, False, None))

    def test_unicode_titles_and_artist_matches(self):
        for name in ("మెలోడీ", "रात", "青空", "حبيبي"):
            self.assertEqual(MediaProcessor._score_catalog_hit(name, "Random song", "Artist"), 0)
            self.assertGreater(MediaProcessor._score_catalog_hit(name, name, "Artist"), 0)
            self.assertTrue(SongRecognizer._is_matching_catalog_enrichment(
                name, "Artist", {"title": name, "artist": "Artist"}
            ))
        self.assertGreater(MediaProcessor._score_catalog_hit("BALANCAR", "Balançar", ""), 0)
        self.assertEqual(MediaProcessor._score_catalog_hit("Snowman Sia", "Chandelier", "Sia"), 0)


class TestApi(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        self.before = set(TEMP_DIR.glob("sonic_*"))

    async def asyncTearDown(self):
        self.assertFalse(set(TEMP_DIR.glob("sonic_*")) - self.before, "Leaked temporary files")

    async def test_title_and_artist_query_not_split(self):
        with patch.object(MediaProcessor, "search_catalog_by_candidates", new=AsyncMock(return_value=None)) as lookup:
            for query in ("Adele - Hello", "505", "నా పాట"):
                resp = await self.client.post("/api/recognize/url", json={"url": query})
                self.assertEqual(resp.status_code, 200)
                self.assertFalse(resp.json()["matched"])
                lookup.assert_awaited_with([query], require_response=True)

    async def test_catalog_outage_is_distinct_from_empty_results(self):
        for replies, status in [
            ([TimeoutError(), io.BytesIO(b'{"error": "busy"}')], 503),
            ([TimeoutError(), io.BytesIO(b'{"data": []}')], 200),
            ([io.BytesIO(b'{"results": []}'), TimeoutError()], 200),
        ]:
            with patch("urllib.request.urlopen", side_effect=replies) as fetch:
                resp = await self.client.post("/api/recognize/url", json={"url": "7"})
                self.assertEqual(fetch.call_count, 2)
                self.assertEqual(resp.status_code, status)
                if status == 200:
                    self.assertFalse(resp.json()["matched"])

    async def test_fingerprint_client_respects_host_network_configuration(self):
        for bypass in (False, True):
            with patch("urllib.request.getproxies", return_value={"https": "http://example.org:3128"}), \
                 patch("urllib.request.proxy_bypass", return_value=bypass):
                client = SongRecognizer()
                with patch.object(client.shazam, "recognize", new=AsyncMock(return_value={})) as call:
                    await client._recognize_single_window(Path("test.wav"))
                    call.assert_awaited_once_with("test.wav", proxy=None if bypass else "http://example.org:3128")

    async def test_youtube_metadata_is_not_its_own_audio_match(self):
        hit = {"title": "Song", "artist": "Artist", "album": "", "genre": "Music",
               "release_year": "2020", "preview_url": "https://example.org/s.mp3",
               "cover_art": "", "apple_music": ""}
        with patch("urllib.request.urlopen", side_effect=[OSError(), io.BytesIO(b'{"title":"Song - Artist"}')]), \
             patch.object(MediaProcessor, "search_catalog_by_candidates", new=AsyncMock(return_value=hit)), \
             patch.object(MediaProcessor, "extract_audio_from_stream", new=AsyncMock()) as extract:
            result = await MediaProcessor.resolve_youtube_fallback("https://youtu.be/abcdefghijk")
            extract.assert_not_awaited()
            self.assertEqual(result["resolved_song"]["match_source"], "catalog_lookup")

    async def test_service_failure_is_retryable(self):
        with patch.object(MediaProcessor, "validate_public_url_async", new=AsyncMock()), \
             patch.object(MediaProcessor, "extract_audio_from_url", new=AsyncMock(return_value=(None, {}))), \
             patch.object(recognizer, "recognize_audio_file", new=AsyncMock(return_value={"success": False})):
            resp = await self.client.post("/api/recognize/url", json={"url": "Watch HTTPS://example.org/media.mp3"})
            self.assertEqual(resp.status_code, 503)

    async def test_bad_uploads(self):
        for name, content, status in [
            ("empty.mp3", b"", 422), ("invalid.wav", b"invalid" * 500, 422),
            ("unsupported.txt", b"text", 400),
        ]:
            resp = await self.client.post("/api/recognize/file", files={"file": (name, content, "text/plain")})
            self.assertEqual(resp.status_code, status)
            self.assertNotIn(str(TEMP_DIR), resp.text)

    async def test_android_file_and_mic_uploads(self):
        # A phone file provider may omit the file extension.
        data = io.BytesIO()
        with wave.open(data, "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(b"\x01\x00" * 64000)
        webm = subprocess.check_output([
            FFMPEG_PATH, "-loglevel", "error", "-i", "pipe:0", "-c:a", "libopus", "-f", "webm", "pipe:1",
        ], input=data.getvalue())
        fake = {"track": {"title": "Test track", "hub": None, "images": None,
                          "sections": None, "subtitle": None}, "matches": [{"offset": "NaN"}]}
        with patch.object(recognizer.shazam, "recognize", new=AsyncMock(return_value=fake)), \
             patch.object(MediaProcessor, "search_catalog_by_candidates", new=AsyncMock(return_value=None)):
            for route, key, media, mime in [
                ("file", "file", data.getvalue(), "audio/x-wav"),
                ("mic", "audio_blob", webm, "audio/webm;codecs=opus"),
            ]:
                resp = await self.client.post("/api/recognize/" + route, files={key: ("recording", media, mime)})
                self.assertEqual(resp.status_code, 200, resp.text)
                self.assertTrue(resp.json()["matched"])
                self.assertIsNone(resp.json()["song"]["offset_seconds"])

    async def test_timeout_cleans_partial_output(self):
        source = MediaProcessor.generate_temp_path("mp4")
        try:
            async def interrupted(cmd):
                Path(cmd[-1]).write_bytes(b"partial WAV")
                raise asyncio.CancelledError()
            with patch.object(MediaProcessor, "_run_subprocess", side_effect=interrupted):
                with self.assertRaises(asyncio.CancelledError):
                    await MediaProcessor.extract_audio_from_file(source)
        finally:
            MediaProcessor.cleanup_file(source)
