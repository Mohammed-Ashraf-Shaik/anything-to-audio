"""Small synthetic equivalents of platform responses, shared with the Android parser."""
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.main import app
from backend.media_processor import MediaProcessor
from backend.social_credits import Target, instagram_credit, social_target, youtube_credit

ROOT = Path(__file__).resolve().parents[1]
VIDEO = "abcdefghijk"
REEL = "Reel_ID-12"


def watch(cards, section="Music"):
    data = {
        "currentVideoEndpoint": {"watchEndpoint": {"videoId": VIDEO}},
        "engagementPanels": [
            {"videoAttributesSectionViewModel": {"headerTitle": "People mentioned", "cards": [{
                "videoAttributeViewModel": {"imageStyle": "VIDEO_ATTRIBUTE_IMAGE_STYLE_SQUARE",
                                            "title": "A person", "subtitle": "Actor"},
            }]}},
            {"horizontalCardListRenderer": {
                "header": {"richListHeaderRenderer": {"title": {"simpleText": section}}},
                "cards": [{"videoAttributeViewModel": {"title": name, "subtitle": "Artist"}} for name in cards],
            }},
        ],
    }
    return "<script>var ytInitialData = " + json.dumps(data) + ";</script>"


def short(label):
    player = {"videoDetails": {"videoId": VIDEO}}
    button = {"titleFormatted": {"content": label}, "iconImage": {"clientResource": {"imageName": "MUSIC_NOTE_SYMBOL"}}}
    data = {"overlay": {"reelPlayerOverlayRenderer": {"buttonViewModel": button}}}
    return ('<script>var ytInitialReelWatchSequenceResponse = {"title":"Unrelated track"};</script>'
            '<script>var ytInitialPlayerResponse = ' + json.dumps(player) + ';</script>'
            '<script>var ytInitialData = ' + json.dumps(data) + ';</script>')


def instagram(**overrides):
    tag = {"song_name": 'A "song"', "artist_name": "Låpsley", **overrides}
    media = {"shortcode": REEL, "clips_music_attribution_info": tag}
    return json.dumps({"contextJSON": json.dumps({"gql_data": {"shortcode_media": media}})})


class TestCreditParsers(unittest.TestCase):
    def test_shared_cases_in_python_and_native_javascript(self):
        cases = [
            ("youtube", watch(['Track [From "Album"] (From "Album")']), VIDEO, ['Track [From "Album"]', "Artist"]),
            ("youtube", watch(["Wrong"], "People mentioned"), VIDEO, None),
            ("youtube", watch(["Wrong"]), "other_clip1", None),
            ("youtube", watch(["One", "Two"]), VIDEO, None),
            ("youtube", short("నా పాట · Artist"), VIDEO, ["నా పాట", "Artist"]),
            ("youtube", short("Original sound · User"), VIDEO, None),
            ("youtube", short("Song · Artist"), "other_clip1", None),
            ("instagram", instagram(), REEL, ['A "song"', "Låpsley"]),
            ("instagram", instagram(should_mute_audio=True), REEL, None),
            ("instagram", instagram(uses_original_audio=True), REEL, None),
            ("instagram", instagram(), "other", None),
            ("instagram", '{"contextJSON":"invalid"}', REEL, None),
        ]
        for platform, html, key, expected in cases:
            parse = youtube_credit if platform == "youtube" else instagram_credit
            song = parse(html, key)
            self.assertEqual([song["title"], song["artist"]] if song else None, expected)
        code = """
        const assert = require('node:assert/strict');
        const native = require('./mobile/social-credits');
        for (const [platform, html, key, expected] of JSON.parse(require('fs').readFileSync(0))) {
          const song = native[platform + 'Credit'](html, key);
          assert.deepEqual(song && [song.title, song.artist], expected);
        }
        """
        subprocess.run(["node", "-e", code], cwd=ROOT, text=True, input=json.dumps(cases), check=True)

    def test_original_audio_and_carousel_selection(self):
        first = "https://scontent.example.cdninstagram.com/first.mp4?sig=A%2FB"
        second = "https://video.example.fbcdn.net/second.mp4"
        unsafe = "https://scontent.cdninstagram.com.example.org/other.mp4"
        media = {
            "shortcode": REEL,
            "clips_music_attribution_info": {"song_name": "Original audio", "artist_name": "Creator",
                                             "uses_original_audio": True},
            "edge_sidecar_to_children": {"edges": [{"node": {"video_url": url}} for url in [first, second, unsafe]]},
            "edge_media_to_caption": {"edges": [{"node": {"text": "My video\nSong: Snowman - Sia #music"}}]},
        }
        html = json.dumps({"contextJSON": json.dumps({"gql_data": {"shortcode_media": media}})})
        self.assertEqual(social_target("https://instagram.com/p/Reel_ID-12/embed/?img_index=2").index, 2)
        cases = [(None, [first, second]), (2, [second]), (3, [])]
        for index, streams in cases:
            self.assertEqual(instagram_credit(html, REEL, index), {"streams": streams, "query": "Snowman - Sia"})
        code = """
        const assert = require('node:assert/strict');
        const native = require('./mobile/social-credits');
        const [html, key, cases] = JSON.parse(require('fs').readFileSync(0));
        for (const [index, streams] of cases) {
          assert.deepEqual(native.instagramCredit(html, key, index), {streams, query:'Snowman - Sia'});
        }
        """
        subprocess.run(["node", "-e", code], cwd=ROOT, text=True, input=json.dumps([html, REEL, cases]), check=True)

    def test_public_link_forms_and_host_boundaries(self):
        for url in ("https://youtu.be/abcdefghijk?si=foo", "https://music.youtube.com/watch?list=x&v=abcdefghijk",
                    "https://m.youtube.com/shorts/abcdefghijk", "https://www.youtube-nocookie.com/embed/abcdefghijk"):
            self.assertEqual(social_target(url).id, VIDEO)
        for url in ("https://www.instagram.com/user/reel/Reel_ID-12/?igsh=x", "https://instagr.am/reels/Reel_ID-12/"):
            self.assertEqual(social_target(url), Target("instagram", "reel", REEL))
        for url in ("https://instagram.com.example.org/p/Reel_ID-12/", "https://x@youtu.be/abcdefghijk",
                    "https://example.org/?v=abcdefghijk", "https://youtube.com/shorts/abc%2Fdef123"):
            self.assertIsNone(social_target(url))
        with self.assertRaises(ValueError):
            social_target("https://www.youtube.com/@channel/shorts")


class TestSocialAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        validate = patch.object(MediaProcessor, "validate_public_url_async", new=AsyncMock())
        validate.start()
        self.addCleanup(validate.stop)

    async def test_exact_music_before_download(self):
        with patch("backend.social_credits.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.iter_content.return_value = [watch(["Correct"]).encode()]
            result = await self.client.post("/api/recognize/url", json={"url": "https://youtube.com/shorts/abcdefghijk?si=test"})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["song"]["title"], "Correct")
            self.assertEqual(result.json()["source_info"]["credit_media_id"], VIDEO)
            self.assertEqual(get.call_args.args[0], "https://www.youtube.com/watch?v=abcdefghijk")
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    async def test_share_redirect_uses_only_valid_instagram_id(self):
        with patch("backend.social_credits.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.is_redirect = True
            response.headers = {"Location": "https://www.instagram.com/reel/Reel_ID-12/?igsh=test"}
            response.status_code = 200
            response.iter_content.return_value = [instagram().encode()]
            result = await self.client.post("/api/recognize/url", json={"url": "https://instagram.com/share/reel/abc123/"})
            self.assertEqual(result.json()["song"]["artist"], "Låpsley")
            self.assertEqual(get.call_args.args[0], "https://www.instagram.com/reel/Reel_ID-12/embed/captioned/")

    async def test_people_card_cannot_override_music_in_fallback(self):
        with patch("urllib.request.urlopen", return_value=io.BytesIO(watch(["Song"]).encode())), \
             patch.object(MediaProcessor, "search_catalog_by_candidates", new=AsyncMock()) as search:
            result = await MediaProcessor.resolve_youtube_fallback("https://youtu.be/abcdefghijk")
            search.assert_not_awaited()
            self.assertEqual(result["resolved_song"]["song"]["title"], "Song")
