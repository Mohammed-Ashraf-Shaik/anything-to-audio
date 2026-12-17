"""Read explicit music credits tied to one public YouTube or Instagram post."""
import asyncio
import json
import re
from functools import partial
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
    index: int | None = None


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
        path = re.sub(r"/embed(?:/captioned)?$", "", path)
        post = re.fullmatch(r"/(share(?:/(?:reel|p))?|(?:[\w.]+/)?(?:reels?|tv|p))/([\w-]{5,32})",
                            path, re.I | re.ASCII)
        if post:
            kind = post[1].lower()
            if not kind.startswith("share"):
                kind = kind.split("/")[-1].replace("reels", "reel")
            raw = parse_qs(parsed.query).get("img_index", [""])[0]
            index = int(raw) if re.fullmatch(r"[1-9]|1[0-9]|20", raw) else None
            return Target("instagram", kind, post[2], index)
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


def _song_hint(media):
    edges = _get(media, "edge_media_to_caption", "edges")
    if not isinstance(edges, list) or not edges:
        return ""
    caption = _get(edges[0], "node", "text")
    if not isinstance(caption, str):
        return ""
    match = re.search(r"(?:^|\n)\s*(?:(?:song|music|track|audio|bgm|soundtrack)"
                      r"(?:\s+(?:name|credit|credits))?\s*[:=-]|[🎵🎶🎧♫]\s*[:=-]?)\s*([^\n#@]{3,140})",
                      caption, re.I)
    cue = match[1].strip() if match else ""
    return "" if re.search(r"https?:|original (?:sound|audio)|^unknown\b", cue, re.I) else cue


def _instagram_source(media, index):
    edges = _get(media, "edge_sidecar_to_children", "edges")
    slides = [_get(edge, "node") for edge in edges] if isinstance(edges, list) else []
    if index and slides and not 1 <= index <= len(slides):
        return None
    selected = slides[index - 1] if slides and index else None
    for item in ([selected, media] if selected else [media]):
        tag = _get(item, "clips_music_attribution_info")
        if _get(tag, "should_mute_audio") or _get(tag, "uses_original_audio"):
            continue
        asset = (_get(item, "clips_metadata", "music_info", "music_asset_info")
                 or _get(item, "music_metadata", "music_info", "music_asset_info"))
        song = (_credit(_get(tag, "song_name"), _get(tag, "artist_name"))
                or _credit(_get(asset, "title"), _get(asset, "display_artist")))
        if song:
            return song
    streams = []
    for item in ([selected] if selected else [media, *slides]):
        if _get(item, "clips_music_attribution_info", "should_mute_audio"):
            continue
        url = _get(item, "video_url")
        if (isinstance(url, str) and len(url) <= 8192
                and re.match(r"https://(?:[\w-]+\.)+(?:cdninstagram\.com|fbcdn\.net)/", url, re.I | re.ASCII)):
            streams.append(url)
        if len(streams) == 3:
            break
    query = _song_hint(media)
    return {"streams": streams, "query": query} if streams or query else None


def instagram_credit(html: str, media_id: str, index=None) -> dict | None:
    for field in re.finditer(r'"contextJSON"\s*:\s*(?=")', html):
        try:
            encoded, _ = DECODER.raw_decode(html, field.end())
            data = json.loads(encoded)
        except (ValueError, RecursionError):
            continue
        media = _get(data, "gql_data", "shortcode_media") or _get(data, "gql_data", "xdt_shortcode_media")
        if _get(media, "shortcode") != media_id:
            continue
        return _instagram_source(media, index)
    return None


def credit_result(target: Target, song: dict, source="content_id"):
    query = quote(song["title"] + " " + song["artist"], safe="")
    return {
        "direct_result": True,
        "resolved_song": {
            "success": True, "matched": True, "match_source": source,
            "source_info": {"credit_media_id": target.id, "platform": target.platform},
            "song": {**song, "match_source": source, "links": {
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
        alternate = base + "embed/" if target.kind == "p" else f"https://www.instagram.com/p/{target.id}/embed/captioned/"
        pages = [base] if target.kind.startswith("share") else [base + "embed/captioned/", alternate]
        parse = partial(instagram_credit, index=target.index)

    for url in pages:
        try:
            with requests.get(url, headers=headers, timeout=(6, 8), allow_redirects=False, stream=True) as response:
                if target.kind.startswith("share") and response.is_redirect:
                    dest = social_target(urljoin(url, response.headers["Location"]))
                    if dest and dest.platform == "instagram" and not dest.kind.startswith("share"):
                        return _lookup(dest._replace(index=dest.index or target.index), headers)
                    return None
                if response.status_code != 200:
                    continue
                body = bytearray()
                for chunk in response.iter_content(65536):
                    body.extend(chunk)
                    if len(body) > MAX_PAGE:
                        break
                if len(body) <= MAX_PAGE and (song := parse(body.decode("utf-8", "replace"), target.id)):
                    return credit_result(target, song) if "title" in song else song
        except (requests.RequestException, ValueError):
            continue
    return None


async def resolve_credit(target: Target, headers: dict) -> dict | None:
    try:
        return await asyncio.wait_for(asyncio.to_thread(_lookup, target, headers), timeout=14)
    except asyncio.TimeoutError:
        return None
