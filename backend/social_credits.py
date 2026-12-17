"""Read explicit music credits tied to one public YouTube or Instagram post."""
import asyncio
import json
import re
from typing import NamedTuple
from urllib.parse import parse_qs, quote, urljoin, urlsplit

import requests

from backend.config import APP_VERSION

MAX_PAGE = 4 * 1024 * 1024
DECODER = json.JSONDecoder()


class Target(NamedTuple):
    platform: str
    kind: str
    id: str


def social_target(url: str) -> Target | None:
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or parsed.username is not None or parsed.port is not None:
        return None
    host = (parsed.hostname or "").removeprefix("www.")
    path = parsed.path.rstrip("/")
    if host in ("youtu.be", "youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com"):
        kind = "watch"
        if host == "youtu.be":
            key = path.lstrip("/")
        elif path == "/watch":
            key = parse_qs(parsed.query).get("v", [""])[0]
        elif route := re.fullmatch(r"/(shorts|embed|live|v)/([^/]+)", path, re.I):
            kind, key = route[1].lower(), route[2]
        elif re.match(r"^/(?:@|channel/|c/|user/|playlist$)", path, re.I):
            raise ValueError("Share one video or Short from this page to identify its music.")
        else:
            return None
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", key):
            return Target("youtube", kind, key)
    if host in ("instagram.com", "m.instagram.com", "instagr.am"):
        post = re.fullmatch(r"/(share(?:/(?:reel|p))?|(?:[\w.]+/)?(?:reels?|tv|p))/([\w-]{5,32})",
                            path, re.I | re.ASCII)
        if post:
            kind = post[1].lower()
            if not kind.startswith("share"):
                kind = kind.split("/")[-1].replace("reels", "reel")
            return Target("instagram", kind, post[2])
        if re.fullmatch(r"/[\w.]+(?:/reels)?", path):
            raise ValueError("Share one post or Reel from this page to identify its music.")
    return None


def _credit(title, artist, album=None):
    if not isinstance(title, str) or not isinstance(artist, str):
        return None
    title = re.sub(r'(\[From "([^"]+)"\]) \(From "\2"\)$', r'\1', title.strip(), flags=re.I)
    artist = artist.strip()
    if not (0 < len(title) <= 300 and 0 < len(artist) <= 500):
        return None
    if re.match(r"^(original (audio|sound)|unknown|audio unavailable)\b", title, re.I):
        return None
    return {"title": title, "artist": artist, "album": album.strip()[:300] if isinstance(album, str) else ""}


def _initial(html, name):
    match = re.search(r"""(?:var\s+|window\[["'])""" + name + r"""(?:["']\])?\s*=\s*""", html)
    if match:
        try:
            data, _ = DECODER.raw_decode(html, match.end())
            if isinstance(data, dict):
                return data
        except (ValueError, RecursionError):
            pass
    return {}


def _get(item, *path):
    for key in path:
        if not isinstance(item, dict):
            return None
        item = item.get(key)
    return item


def _objects(root):
    stack = [root]
    while stack:
        value = stack.pop()
        if isinstance(value, list):
            stack.extend(value)
        elif isinstance(value, dict):
            yield value
            stack.extend(value.values())


def youtube_credit(html: str, media_id: str) -> dict | None:
    data = _initial(html, "ytInitialData")
    watch = _get(data, "currentVideoEndpoint", "watchEndpoint", "videoId")
    player = _get(_initial(html, "ytInitialPlayerResponse"), "videoDetails", "videoId")
    if not (watch or player) or any(key and key != media_id for key in (watch, player)):
        return None

    # The Shorts sequence can include a different, prefetched video's music.
    for node in _objects(_get(data, "overlay", "reelPlayerOverlayRenderer")):
        if _get(node, "iconImage", "clientResource", "imageName") == "MUSIC_NOTE_SYMBOL":
            label = _get(node, "titleFormatted", "content")
            if isinstance(label, str):
                title, _, artist = label.partition(" · ")
                if song := _credit(title, artist):
                    return song

    # A square card may describe an actor or product. Only use the Music
    # section, deferring to audio when the page lists several tracks.
    for node in _objects(data.get("engagementPanels")):
        section = node.get("horizontalCardListRenderer")
        if _get(section, "header", "richListHeaderRenderer", "title", "simpleText") != "Music":
            continue
        cards = section.get("cards")
        if isinstance(cards, list) and len(cards) == 1:
            card = _get(cards[0], "videoAttributeViewModel")
            song = _credit(_get(card, "title"), _get(card, "subtitle"), _get(card, "secondarySubtitle", "content"))
            sources = _get(card, "image", "sources")
            if song and isinstance(sources, list) and sources:
                art = _get(sources[0], "url")
                if isinstance(art, str) and re.match(r"https://(?:yt3\.googleusercontent\.com|i\.ytimg\.com)/", art, re.I):
                    song["cover_art"] = art
            return song
    return None


def instagram_credit(html: str, media_id: str) -> dict | None:
    for field in re.finditer(r'"contextJSON"\s*:\s*(?=")', html):
        try:
            encoded, _ = DECODER.raw_decode(html, field.end())
            data = json.loads(encoded)
        except (ValueError, RecursionError):
            continue
        media = _get(data, "gql_data", "shortcode_media") or _get(data, "gql_data", "xdt_shortcode_media")
        if _get(media, "shortcode") != media_id:
            continue
        tag = media.get("clips_music_attribution_info")
        if _get(tag, "should_mute_audio") or _get(tag, "uses_original_audio"):
            return None
        asset = _get(media, "clips_metadata", "music_info", "music_asset_info")
        return (_credit(_get(tag, "song_name"), _get(tag, "artist_name"))
                or _credit(_get(asset, "title"), _get(asset, "display_artist")))
    return None


def credit_result(target: Target, song: dict):
    query = quote(song["title"] + " " + song["artist"], safe="")
    return {
        "direct_result": True,
        "resolved_song": {
            "success": True, "matched": True, "match_source": "content_id",
            "source_info": {"credit_media_id": target.id, "platform": target.platform},
            "song": {**song, "match_source": "content_id", "links": {
                "spotify": "https://open.spotify.com/search/" + query,
                "apple_music": "https://music.apple.com/us/search?term=" + query,
                "youtube_music": "https://music.youtube.com/search?q=" + query,
            }},
        },
    }


def _lookup(target, headers):
    # Build HTTPS endpoints from validated IDs. Never follow arbitrary redirects.
    if target.platform == "youtube":
        pages = ["https://www.youtube.com/watch?v=" + target.id]
        if target.kind == "shorts":
            pages.append("https://www.youtube.com/shorts/" + target.id)
        parse = youtube_credit
    else:
        headers = {"User-Agent": f"SonicAM/{APP_VERSION}", "Accept": "text/html"}
        base = f"https://www.instagram.com/{target.kind}/{target.id}/"
        pages = [base] if target.kind.startswith("share") else [base + "embed/captioned/", base + "embed/"]
        parse = instagram_credit

    for url in pages:
        try:
            with requests.get(url, headers=headers, timeout=(6, 8), allow_redirects=False, stream=True) as response:
                if target.kind.startswith("share") and response.is_redirect:
                    dest = social_target(urljoin(url, response.headers["Location"]))
                    if dest and dest.platform == "instagram" and not dest.kind.startswith("share"):
                        return _lookup(dest, headers)
                    return None
                if response.status_code != 200:
                    continue
                body = bytearray()
                for chunk in response.iter_content(65536):
                    body.extend(chunk)
                    if len(body) > MAX_PAGE:
                        break
                if len(body) <= MAX_PAGE and (song := parse(body.decode("utf-8", "replace"), target.id)):
                    return credit_result(target, song)
        except (requests.RequestException, ValueError):
            continue
    return None


async def resolve_credit(target: Target, headers: dict) -> dict | None:
    try:
        return await asyncio.wait_for(asyncio.to_thread(_lookup, target, headers), timeout=14)
    except asyncio.TimeoutError:
        return None
