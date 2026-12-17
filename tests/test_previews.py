"""Playback must agree with the source and stay separate from history."""
import base64
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.config import FFMPEG_PATH
from backend.main import app, recognizer
from backend.media_processor import MediaProcessor
from backend.previews import find_previews, same_recording, source_excerpt


class Playback(unittest.IsolatedAsyncioTestCase):
    def test_match_requires_primary_artist_and_version(self):
        self.assertTrue(same_recording('Track [From "Movie"]', "Artist, Guest",
                                       'Track (feat. Other) [From "Movie"]', "Artist & Guest"))
        for title, artist in [("Track", "Artist"), ("Track (Slowed)", "Other"),
                              ("Track (Slowed + Reverb)", "Artist"), ("Other", "Artist")]:
            self.assertFalse(same_recording("Track (Slowed)", "Artist & Guest", title, artist))

    async def test_recover_when_storefront_is_empty(self):
        expected = "https://audio-ssl.itunes.apple.com/audio.m4a"
        with patch("backend.previews._search", new=AsyncMock(side_effect=[[], [expected, expected]])) as lookup:
            self.assertEqual(await find_previews("Title", "Artist"), [expected])
            self.assertEqual(lookup.await_count, 2)
        with patch("backend.previews._search", new=AsyncMock(side_effect=[[], [], [expected]])):
            self.assertEqual(await find_previews("Title", "Artist"), [expected])

    async def test_retry_only_a_stalled_connection(self):
        with patch.object(recognizer.shazam, "recognize", new=AsyncMock(side_effect=[TimeoutError(), {}])) as call:
            self.assertEqual(await recognizer._recognize_single_window(Path("clip.wav")), {})
            self.assertEqual(call.await_count, 2)

    async def test_short_decodable_excerpt(self):
        with tempfile.TemporaryDirectory() as directory:
            wav = Path(directory) / "sound.wav"
            subprocess.run([FFMPEG_PATH, "-v", "error", "-f", "lavfi", "-i", "sine", "-t", "33", str(wav)],
                           check=True)
            data = base64.b64decode(await source_excerpt(wav), validate=True)
            self.assertLess(len(data), 400000)
            raw = subprocess.check_output([FFMPEG_PATH, "-v", "error", "-i", "-", "-ac", "1", "-ar", "8000",
                                           "-f", "s16le", "pipe:1"], input=data)
            self.assertAlmostEqual(len(raw) / 16000, 30, delta=.15)

    async def test_clip_is_opt_in_and_only_for_fingerprinted_instagram(self):
        for requested, source, match in [(False, "instagram", True), (True, "youtube", True),
                                         (True, "instagram", False), (True, "instagram", True)]:
            result = {"success": True, "matched": match, "match_source": "acoustic_fingerprint",
                      "song": {"title": "Track", "artist": "Singer"}}
            with patch.object(MediaProcessor, "validate_public_url_async", new=AsyncMock()), \
                 patch.object(MediaProcessor, "extract_audio_from_url",
                              new=AsyncMock(return_value=(Path("clip.wav"), {"platform": source}))), \
                 patch.object(MediaProcessor, "cleanup_file"), \
                 patch.object(recognizer, "recognize_audio_file", new=AsyncMock(return_value=result)), \
                 patch("backend.main.source_excerpt", new=AsyncMock(return_value="sample")):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                    response = await client.post("/api/recognize/url", json={
                        "url": "https://instagram.com/reel/Abcd1234/", "include_clip": requested,
                    })
            self.assertEqual(response.status_code, 200)
            self.assertEqual("source_clip" in response.json(), requested and source == "instagram" and match)
            self.assertNotIn("source_clip", response.json()["song"])
