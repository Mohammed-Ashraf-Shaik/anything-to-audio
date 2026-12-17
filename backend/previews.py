"""Find a stream for an already identified song without changing its identity."""
import asyncio
import base64
from pathlib import Path
import re
from urllib.parse import urlsplit

import aiohttp

from backend.config import FFMPEG_PATH
from backend.media_processor import MediaProcessor, catalog_tokens


def _title(value):
    # Keep version qualifiers such as slowed, live and remix. These are
    # distinct recordings, even when the artist and base title match.
    return re.sub(r'[\[(]\s*(?:from\s+|feat\.?\s+|ft\.?\s+)[^)\]]*[)\]]',
                  ' ', value, flags=re.I).strip()


def _artist(value):
    return re.split(r'\s*(?:,| & | x |\bfeat\.? |\bft\.? |\s+\()', value, 1, flags=re.I)[0].strip()


def same_recording(title, artist, candidate, performer):
    if not all(isinstance(x, str) and x.strip() for x in (title, artist, candidate, performer)):
        return False
    expected = catalog_tokens(_title(title))
    primary = catalog_tokens(_artist(artist))
    return bool(expected and expected == catalog_tokens(_title(candidate))
                and primary and primary == catalog_tokens(_artist(performer)))


async def _search(session, title, artist, country):
    query = f"{_title(title)} {_artist(artist)}".strip()
    if country:
        url = "https://itunes.apple.com/search"
        params = {"term": query, "entity": "song", "country": country, "limit": 8}
    else:
        url = "https://api.deezer.com/search"
        params = {"q": query, "limit": 8}
    try:
        async with session.get(url, params=params, allow_redirects=False) as response:
            if response.status != 200:
                return []
            data = await response.json(content_type=None)
        matches = []
        for item in data.get("results" if country else "data", []):
            if country:
                name, singer, stream = item.get("trackName"), item.get("artistName"), item.get("previewUrl")
            else:
                name, singer, stream = item.get("title"), (item.get("artist") or {}).get("name"), item.get("preview")
            if not isinstance(stream, str) or not same_recording(title, artist, name, singer):
                continue
            parsed = urlsplit(stream)
            if parsed.scheme == "https" and (parsed.hostname or "").endswith(
                    (".mzstatic.com", ".itunes.apple.com", ".dzcdn.net", ".deezer.com")):
                matches.append(stream)
        return matches
    except (aiohttp.ClientError, asyncio.TimeoutError, AttributeError, TypeError, ValueError):
        return []


async def find_previews(title: str, artist: str) -> list[str]:
    if not _title(title) or not _artist(artist) or artist.lower() in ("unknown artist", "unknown"):
        return []
    async with aiohttp.ClientSession(trust_env=True, timeout=aiohttp.ClientTimeout(total=5)) as session:
        # Check both storefronts concurrently. Avoid an extra service when
        # Apple already offers a verified stream.
        results = await asyncio.gather(*(_search(session, title, artist, region) for region in ("IN", "US")))
        streams = list(dict.fromkeys(url for batch in results for url in batch))
        return streams[:3] or (await _search(session, title, artist, None))[:3]


async def source_excerpt(path: Path) -> str | None:
    """A short in-memory sample of the recognized Reel. Never retain the file."""
    try:
        code, content, _ = await MediaProcessor._run_subprocess([
            FFMPEG_PATH or "ffmpeg", "-v", "error", "-nostdin", "-i", str(path),
            "-t", "30", "-vn", "-map_metadata", "-1", "-ac", "1", "-ar", "44100",
            "-b:a", "96k", "-f", "mp3", "pipe:1"
        ], timeout=5)
        if code == 0 and 512 < len(content) <= 400_000:
            return base64.b64encode(content).decode("ascii")
    except (RuntimeError, OSError):
        pass
    return None
