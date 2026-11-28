import os
import re
import json
import asyncio
import urllib.parse
import urllib.request
import logging
from pathlib import Path
from typing import Dict, Any, Optional, List

# Import config first so FFmpeg is on PATH before pydub / shazamio initialize
from backend.config import FFMPEG_PATH, SHAZAM_TIMEOUT_SECONDS
from backend.media_processor import MediaProcessor
from shazamio import Shazam

logger = logging.getLogger("SonicAM.Recognizer")

GENERIC_FILENAME_RE = re.compile(
    r'^(?:(?:img|vid|mov|video|audio|recording|record|voice|note|memo|clip|sample|test|track|song|sound|'
    r'screen|whatsapp|ptt|ambient|mic|untitled|download|new|copy|final|mix|edit|'
    r'snapchat|instagram|tiktok|reel|short|pxl|dcim|file|media|upload|\d+)[\s_-]*)+$',
    re.IGNORECASE,
)


def _extract_provider_links(hub: Dict[str, Any], search_query: str) -> Dict[str, Optional[str]]:
    """Extract direct streaming URLs from Shazam hub providers when available, falling back to search links."""
    spotify_url = None
    apple_music_url = None

    for opt in hub.get("options", []):
        for act in opt.get("actions", []):
            act_type = act.get("type", "")
            uri = act.get("uri") or ""
            if act_type == "applemusicopen" and uri:
                apple_music_url = uri
            elif "spotify" in uri.lower() and uri.startswith("http"):
                spotify_url = uri

    for prov in hub.get("providers", []):
        prov_type = (prov.get("type") or "").lower()
        for act in prov.get("actions", []):
            uri = act.get("uri") or ""
            if not uri:
                continue
            if "spotify" in prov_type or "spotify" in uri.lower():
                if uri.startswith("spotify:track:"):
                    track_id = uri.split("spotify:track:")[-1].split("?")[0]
                    spotify_url = f"https://open.spotify.com/track/{track_id}"
                elif uri.startswith("http"):
                    spotify_url = uri

    return {
        "spotify": spotify_url or f"https://open.spotify.com/search/{search_query}",
        "apple_music": apple_music_url or f"https://music.apple.com/us/search?term={search_query}",
        "youtube_music": f"https://music.youtube.com/search?q={search_query}",
    }


def _tokens_overlap(query: str, candidate_text: str) -> bool:
    """Verify at least one meaningful keyword from the search query appears in the catalog match."""
    stop = {"the", "and", "for", "with", "from", "feat", "ft", "song", "music", "audio", "video", "official"}
    q_tokens = {t for t in re.findall(r'[a-z0-9]{2,}', query.lower()) if t not in stop}
    if not q_tokens:
        return True
    c_lower = candidate_text.lower()
    return any(tok in c_lower for tok in q_tokens)


class SongRecognizer:
    def __init__(self):
        self.shazam = Shazam()

    async def _recognize_single_window(self, audio_path: Path) -> Dict[str, Any]:
        """Run bounded-timeout Shazam recognition on a single audio file."""
        return await asyncio.wait_for(
            self.shazam.recognize(str(audio_path)),
            timeout=SHAZAM_TIMEOUT_SECONDS,
        )

    async def recognize_audio_file(
        self,
        file_path: Optional[Path],
        source_info: Optional[Dict[str, Any]] = None,
        allow_metadata_fallback: bool = True,
    ) -> Dict[str, Any]:
        """
        Recognize song from an audio file using multi-window Shazam acoustic landmark fingerprinting.
        Probes strategic windows across longer clips so spoken/silent intros don't defeat matching.
        """
        if not file_path or not file_path.exists():
            if allow_metadata_fallback:
                resolved = await self.resolve_song_from_metadata(source_info, allow_filename_guess=False)
                if resolved:
                    return resolved
            return self._build_not_found_response(source_info)

        logger.info(f"Starting acoustic fingerprint analysis on: {file_path}")
        recognition_result: Dict[str, Any] = {}
        matched_window_offset = 0.0

        try:
            recognition_result = await self._recognize_single_window(file_path)
            track = recognition_result.get("track")

            # Multi-window probing on WAVs > 15s when intro window doesn't match (e.g., dialogue/intro beat)
            if (not track or not track.get("title")) and file_path.suffix.lower() == ".wav":
                duration = MediaProcessor.get_wav_duration(file_path)
                probe_starts: List[float] = []
                if duration >= 32:
                    probe_starts = [14.0, 26.0]
                elif duration >= 17:
                    probe_starts = [max(6.0, round(duration * 0.42, 1))]

                for offset_s in probe_starts:
                    slice_wav = MediaProcessor.slice_wav_window(file_path, offset_s, duration_seconds=14.0)
                    if not slice_wav:
                        continue
                    try:
                        logger.info(f"Intro window unmatched; probing acoustic window at {offset_s}s...")
                        alt_res = await self._recognize_single_window(slice_wav)
                        if alt_res.get("track") and alt_res["track"].get("title"):
                            recognition_result = alt_res
                            matched_window_offset = offset_s
                            break
                    except Exception as win_err:
                        logger.debug(f"Secondary window at {offset_s}s error: {win_err}")
                    finally:
                        MediaProcessor.cleanup_file(slice_wav)

        except Exception as e:
            logger.error(f"Shazam recognition call failed: {e}")
            if allow_metadata_fallback:
                resolved = await self.resolve_song_from_metadata(source_info, allow_filename_guess=False)
                if resolved:
                    return resolved
            return self._build_error_response(f"Recognition engine error: {str(e)}", source_info)

        track = recognition_result.get("track")
        matches = recognition_result.get("matches", [])

        if not track or not track.get("title"):
            logger.info("No landmark matches found in global catalog.")
            if allow_metadata_fallback:
                resolved = await self.resolve_song_from_metadata(source_info, allow_filename_guess=False)
                if resolved:
                    return resolved
            return self._build_not_found_response(source_info)

        # Parse verified acoustic match details
        title = track.get("title", "Unknown Title")
        artist = track.get("subtitle", "Unknown Artist")

        images = track.get("images", {})
        cover_art = images.get("coverarthq") or images.get("coverart") or images.get("background")
        if not cover_art and source_info and source_info.get("source_thumbnail"):
            cover_art = source_info.get("source_thumbnail")

        preview_url = None
        hub = track.get("hub", {})
        for action in hub.get("actions", []):
            if action.get("type") == "uri" and action.get("uri"):
                preview_url = action.get("uri")
                break

        album = "Unknown Album"
        label = "Unknown Label"
        release_year = None
        lyrics_lines: List[str] = []

        for sec in track.get("sections", []):
            sec_type = sec.get("type")
            if sec_type == "SONG":
                for item in sec.get("metadata", []):
                    title_name = item.get("title", "").lower()
                    text_val = item.get("text", "")
                    if "album" in title_name:
                        album = text_val
                    elif "label" in title_name:
                        label = text_val
                    elif "released" in title_name:
                        release_year = text_val
            elif sec_type == "LYRICS":
                lyrics_lines = sec.get("text", [])

        genres_data = track.get("genres") or {}
        genre = genres_data.get("primary") or "Music"

        search_query = urllib.parse.quote(f"{title} {artist}")
        provider_links = _extract_provider_links(hub, search_query)
        shazam_url = track.get("url")

        offset_seconds = None
        if matches:
            raw_offset = matches[0].get("offset")
            if raw_offset is not None:
                try:
                    offset_seconds = round(float(raw_offset), 1)
                except (TypeError, ValueError):
                    offset_seconds = None
        if offset_seconds is None and matched_window_offset > 0:
            offset_seconds = round(matched_window_offset, 1)

        return {
            "success": True,
            "matched": True,
            "match_source": "acoustic_fingerprint",
            "song": {
                "title": title,
                "artist": artist,
                "album": album,
                "label": label,
                "release_year": release_year,
                "genre": genre,
                "cover_art": cover_art,
                "preview_url": preview_url,
                "lyrics": lyrics_lines,
                "has_lyrics": len(lyrics_lines) > 0,
                "offset_seconds": offset_seconds,
                "match_source": "acoustic_fingerprint",
                "links": {
                    "shazam": shazam_url,
                    **provider_links,
                },
            },
            "source_info": source_info or {},
        }

    async def resolve_song_from_metadata(
        self,
        source_info: Optional[Dict[str, Any]],
        allow_filename_guess: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        Resolve a song from explicit search queries, Content ID tags, or link titles using iTunes catalog.
        Refuses to fabricate matches from generic local filenames (e.g., recording_01.wav, IMG_1234.mp4).
        """
        if not source_info:
            return None

        if isinstance(source_info.get("fallback_song"), dict):
            song_obj = dict(source_info["fallback_song"])
            match_src = song_obj.get("match_source", "catalog_lookup")
            return {
                "success": True,
                "matched": True,
                "match_source": match_src,
                "song": song_obj,
                "source_info": source_info,
            }

        raw_title = source_info.get("source_track") or source_info.get("source_title")
        raw_artist = source_info.get("source_artist") or source_info.get("source_uploader")
        thumbnail = source_info.get("source_thumbnail")

        if not raw_title and allow_filename_guess and source_info.get("filename"):
            fname = os.path.splitext(source_info["filename"])[0]
            candidate_fname = re.sub(r'[-_.]+', ' ', fname).strip()
            if candidate_fname and not GENERIC_FILENAME_RE.match(candidate_fname):
                raw_title = candidate_fname

        if not raw_title:
            return None

        clean_title = re.sub(r'\[.*?\]|\(.*?\)', '', str(raw_title))
        for noise in (
            'Official Music Video', 'Official Video', 'Music Video', 'Official Audio',
            'Lyric Video', 'Lyrics', '4K Remaster', 'Remastered', 'Visualizer',
            'HD', '4K', 'Full Song', 'Audio', 'Video', 'HQ',
        ):
            clean_title = re.sub(rf'\b{re.escape(noise)}\b', '', clean_title, flags=re.IGNORECASE)
        clean_title = re.sub(r'[\"\'\|\#]', '', clean_title)
        clean_title = re.sub(r'\s{2,}', ' ', clean_title).strip()

        if re.match(r'^https?://', clean_title, re.IGNORECASE) or len(clean_title) < 2:
            return None

        if GENERIC_FILENAME_RE.match(clean_title):
            return None

        candidates = []
        if raw_artist and str(raw_artist).lower() not in clean_title.lower() and not re.match(r'^https?://', str(raw_artist), re.IGNORECASE):
            candidates.append(f"{clean_title} {raw_artist}".strip())
        candidates.append(clean_title)

        parts = re.split(r'\s*[-—:|]\s*', str(raw_title))
        if len(parts) >= 2:
            p0 = re.sub(r'\[.*?\]|\(.*?\)', '', parts[0]).strip()
            p1 = re.sub(r'\[.*?\]|\(.*?\)', '', parts[1]).strip()
            if p0 and p1 and not re.match(r'^https?://', p0, re.IGNORECASE) and not re.match(r'^https?://', p1, re.IGNORECASE):
                candidates.append(f"{p0} {p1}".strip())
                candidates.append(f"{p1} {p0}".strip())

        loop = asyncio.get_running_loop()

        def _search_itunes():
            for query in candidates:
                if not query or len(query) < 2 or re.match(r'^https?://', query, re.IGNORECASE):
                    continue
                try:
                    url = f"https://itunes.apple.com/search?term={urllib.parse.quote(query)}&entity=song&limit=3"
                    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        data = json.loads(resp.read().decode())
                        for item in data.get("results", []):
                            candidate_label = f"{item.get('trackName', '')} {item.get('artistName', '')}"
                            if _tokens_overlap(query, candidate_label):
                                return item
                except Exception as e:
                    logger.debug(f"iTunes lookup error for '{query}': {e}")
            return None

        itunes_item = await loop.run_in_executor(None, _search_itunes)
        has_content_id = bool(source_info.get("source_track") and source_info.get("source_artist"))
        match_source = "content_id" if has_content_id else "catalog_lookup"

        if itunes_item:
            title = itunes_item.get("trackName") or clean_title
            artist = itunes_item.get("artistName") or (raw_artist or "Artist")
            album = itunes_item.get("collectionName") or "Single Release"
            preview_url = itunes_item.get("previewUrl")
            cover_art = (itunes_item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb") or thumbnail
            release_year = (itunes_item.get("releaseDate") or "")[:4]
            genre = itunes_item.get("primaryGenreName") or "Music"
            apple_music = itunes_item.get("trackViewUrl")
        elif has_content_id:
            title = source_info["source_track"]
            artist = source_info["source_artist"]
            album = source_info.get("source_album") or "Single Release"
            preview_url = None
            cover_art = thumbnail
            release_year = None
            genre = "Music"
            apple_music = None
        else:
            return None

        search_query = urllib.parse.quote(f"{title} {artist}")
        if not apple_music:
            apple_music = f"https://music.apple.com/us/search?term={search_query}"

        song_dict = {
            "title": title,
            "artist": artist,
            "album": album,
            "label": "Music Catalog",
            "release_year": release_year,
            "genre": genre,
            "cover_art": cover_art,
            "preview_url": preview_url,
            "lyrics": [],
            "has_lyrics": False,
            "offset_seconds": None,
            "match_source": match_source,
            "links": {
                "shazam": None,
                "spotify": f"https://open.spotify.com/search/{search_query}",
                "apple_music": apple_music,
                "youtube_music": f"https://music.youtube.com/search?q={search_query}",
            },
        }

        return {
            "success": True,
            "matched": True,
            "match_source": match_source,
            "song": song_dict,
            "source_info": source_info,
        }

    def _build_not_found_response(self, source_info: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Graceful response when acoustic fingerprint has no direct database match."""
        info = source_info or {}
        fallback_track = None
        if info.get("embedded_title"):
            fallback_track = {
                "title": info["embedded_title"],
                "artist": info.get("embedded_artist") or "Unknown Artist",
            }
        return {
            "success": True,
            "matched": False,
            "message": "No commercial song recognized from this audio segment. Ensure the audio contains clear music rather than speech or silence.",
            "fallback_track": fallback_track,
            "source_info": info,
        }

    def _build_error_response(self, error_message: str, source_info: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        return {
            "success": False,
            "matched": False,
            "error": error_message,
            "message": error_message,
            "source_info": source_info or {},
        }
