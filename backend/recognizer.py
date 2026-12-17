import os
import re
import asyncio
import math
import urllib.parse
import urllib.request
import logging
from pathlib import Path
from typing import Dict, Any, Optional, List

# Import config first so FFmpeg is on PATH before pydub / shazamio initialize
from backend.config import SHAZAM_TIMEOUT_SECONDS
from backend.media_processor import MediaProcessor, _clean_video_title, _split_ranked_title_segments, catalog_tokens
from backend.previews import same_recording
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

    for opt in hub.get("options") or []:
        for act in opt.get("actions") or []:
            act_type = act.get("type", "")
            uri = act.get("uri") or ""
            if act_type == "applemusicopen" and uri and ("/album/" in uri or "/song/" in uri):
                apple_music_url = uri
            elif "spotify" in uri.lower() and uri.startswith("http"):
                spotify_url = uri

    for prov in hub.get("providers") or []:
        prov_type = (prov.get("type") or "").lower()
        for act in prov.get("actions") or []:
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


class SongRecognizer:
    def __init__(self):
        self.shazam = Shazam()
        # Shazamio's HTTP client ignores environment proxies by default.
        self.proxy = (None if urllib.request.proxy_bypass("amp.shazam.com")
                      else urllib.request.getproxies().get("https"))

    async def _recognize_single_window(self, audio_path: Path) -> Dict[str, Any]:
        """Run bounded-timeout Shazam recognition on a single audio file."""
        # Split the existing time budget between two attempts so a stuck
        # connection does not discard an otherwise usable fingerprint.
        for attempt in range(2):
            try:
                result = await asyncio.wait_for(
                    self.shazam.recognize(str(audio_path), proxy=self.proxy),
                    timeout=SHAZAM_TIMEOUT_SECONDS / 2,
                )
                break
            except (TimeoutError, ConnectionError):
                if attempt:
                    raise
        if not isinstance(result, dict):
            raise RuntimeError("No recognition response")
        return result

    async def recognize_audio_file(
        self,
        file_path: Optional[Path],
        source_info: Optional[Dict[str, Any]] = None,
        allow_metadata_fallback: bool = True,
    ) -> Dict[str, Any]:
        """
        Primary Recognition Pipeline (Acoustic First):
        1. Standard Shazam acoustic landmark fingerprinting on the primary clip.
        2. Multi-window scanning across longer audio (14s, 26s, 38s) to skip intros/speech.
        3. FFmpeg acoustic signal rescue variants (center-vocal suppression + slowed/sped-up pitch-tempo recovery).
        4. If all acoustic methods miss and allow_metadata_fallback=True, resolve from multi-signal
           metadata (Content ID, video descriptions, ranked title segments, URL slugs, chapters, and OCR text).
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
        matched_variant = "standard"

        try:
            recognition_result = await self._recognize_single_window(file_path)
            track = recognition_result.get("track")

            # Multi-window probing on WAVs > 15s when intro window doesn't match (e.g., dialogue/intro beat)
            if (not track or not track.get("title")) and file_path.suffix.lower() == ".wav":
                duration = MediaProcessor.get_wav_duration(file_path)
                probe_starts: List[float] = []
                if duration >= 40:
                    probe_starts = [14.0, 26.0, 36.0]
                elif duration >= 32:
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
                            track = alt_res.get("track")
                            break
                    except Exception as win_err:
                        logger.debug(f"Secondary window at {offset_s}s error: {win_err}")
                    finally:
                        MediaProcessor.cleanup_file(slice_wav)

            # Acoustic Signal Rescue: vocal suppression & slowed/sped-up pitch-tempo compensation
            if (not track or not track.get("title")) and file_path.suffix.lower() == ".wav":
                variants = await MediaProcessor.create_acoustic_rescue_variants(file_path)
                try:
                    for v_label, v_path in variants:
                        try:
                            logger.info(f"Trying acoustic signal rescue variant: {v_label}")
                            v_res = await self._recognize_single_window(v_path)
                            if v_res.get("track") and v_res["track"].get("title"):
                                recognition_result = v_res
                                track = v_res.get("track")
                                matched_variant = v_label
                                break
                        except Exception as v_err:
                            logger.debug(f"Rescue variant {v_label} note: {v_err}")
                finally:
                    for _, v_path in variants:
                        MediaProcessor.cleanup_file(v_path)

        except Exception as e:
            logger.error(f"Shazam recognition call failed: {e}")
            if allow_metadata_fallback:
                resolved = await self.resolve_song_from_metadata(source_info, allow_filename_guess=False)
                if resolved:
                    return resolved
            return self._build_error_response("Music recognition is temporarily unavailable. Please try again.", source_info)

        track = recognition_result.get("track")
        matches = recognition_result.get("matches", [])

        if not track or not track.get("title"):
            logger.info("No landmark matches found across standard & rescue acoustic passes.")
            if allow_metadata_fallback:
                resolved = await self.resolve_song_from_metadata(source_info, allow_filename_guess=False)
                if resolved:
                    return resolved
            return self._build_not_found_response(source_info)

        # Parse verified acoustic match details
        title = track.get("title", "Unknown Title")
        artist = track.get("subtitle") or "Unknown Artist"

        images = track.get("images") or {}
        cover_art = images.get("coverarthq") or images.get("coverart") or images.get("background")
        if not cover_art and source_info and source_info.get("source_thumbnail"):
            cover_art = source_info.get("source_thumbnail")

        preview_url = None
        hub = track.get("hub") or {}
        for action in hub.get("actions") or []:
            if action.get("type") == "uri" and (action.get("uri") or "").startswith("https://"):
                preview_url = action.get("uri")
                break

        album = "Unknown Album"
        label = "Unknown Label"
        release_year = None
        lyrics_lines: List[str] = []

        for sec in track.get("sections") or []:
            sec_type = sec.get("type")
            if sec_type == "SONG":
                for item in sec.get("metadata") or []:
                    title_name = (item.get("title") or "").lower()
                    text_val = item.get("text", "")
                    if "album" in title_name:
                        album = text_val
                    elif "label" in title_name:
                        label = text_val
                    elif "released" in title_name:
                        release_year = text_val
            elif sec_type == "LYRICS":
                lines = sec.get("text") or []
                lyrics_lines = lines.splitlines() if isinstance(lines, str) else [line for line in lines if isinstance(line, str)]

        genres_data = track.get("genres") or {}
        genre = genres_data.get("primary") or "Music"

        search_query = urllib.parse.quote(f"{title} {artist}")
        provider_links = _extract_provider_links(hub, search_query)
        shazam_url = track.get("url")

        # Enrich missing preview_url / album metadata / Apple link via catalog lookup without changing acoustic title/artist
        needs_enrichment = (
            not preview_url
            or album == "Unknown Album"
            or not release_year
            or "/search?" in (provider_links.get("apple_music") or "")
        )
        if needs_enrichment and title and title != "Unknown Title":
            try:
                cat_hit = await asyncio.wait_for(
                    MediaProcessor.search_catalog_by_candidates([f"{title} {artist}".strip()]), timeout=4
                )
                if cat_hit and self._is_matching_catalog_enrichment(title, artist, cat_hit):
                    if same_recording(title, artist, cat_hit.get("title"), cat_hit.get("artist")):
                        preview_url = preview_url or cat_hit.get("preview_url")
                    if album == "Unknown Album" and cat_hit.get("album"):
                        album = cat_hit["album"]
                    release_year = release_year or cat_hit.get("release_year")
                    if not cover_art and cat_hit.get("cover_art"):
                        cover_art = cat_hit["cover_art"]
                    if "/search?" in (provider_links.get("apple_music") or "") and cat_hit.get("apple_music"):
                        provider_links["apple_music"] = cat_hit["apple_music"]
            except Exception as enrich_err:
                logger.debug(f"Catalog enrichment skipped: {enrich_err}")

        offset_seconds = None
        if matches and isinstance(matches[0], dict):
            raw_offset = matches[0].get("offset")
            if raw_offset is not None:
                try:
                    value = float(raw_offset)
                    offset_seconds = round(value, 1) if math.isfinite(value) and value >= 0 else None
                except (TypeError, ValueError):
                    offset_seconds = None
        if offset_seconds is None and matched_window_offset > 0:
            offset_seconds = round(matched_window_offset, 1)

        return {
            "success": True,
            "matched": True,
            "match_source": "acoustic_fingerprint",
            "match_variant": matched_variant,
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

    @staticmethod
    def _is_matching_catalog_enrichment(acoustic_title: str, acoustic_artist: str, hit: Dict[str, Any]) -> bool:
        """Verify a catalog record closely matches the Shazam-verified title and artist before enriching fields."""
        def _tokens(val: str) -> set:
            return catalog_tokens(re.sub(r'\([^)]*\)|\[[^\]]*\]', ' ', val or ""))

        t_ac = _tokens(acoustic_title)
        t_hit = _tokens(hit.get("title", ""))
        if not t_ac or not t_hit:
            return False
        title_overlap = len(t_ac & t_hit) / len(t_ac)
        if title_overlap < 0.75:
            return False

        a_ac = _tokens(acoustic_artist)
        a_hit = _tokens(hit.get("artist", ""))
        if a_ac and a_hit:
            return len(a_ac & a_hit) >= 1 and (len(a_ac & a_hit) / min(len(a_ac), len(a_hit))) >= 0.5
        return True

    async def resolve_song_from_metadata(
        self,
        source_info: Optional[Dict[str, Any]],
        allow_filename_guess: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        Multi-signal fallback resolver when all acoustic methods fail:
        Combines Content ID tags, video/page descriptions, ranked title segments, chapters,
        URL slugs, and video/thumbnail OCR text, verifying every candidate against iTunes & Deezer.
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

        raw_title = source_info.get("source_track") or source_info.get("source_title") or ""
        raw_artist = source_info.get("source_artist") or source_info.get("source_uploader") or ""
        thumbnail = source_info.get("source_thumbnail")
        description = source_info.get("source_description") or ""
        webpage_url = source_info.get("webpage_url") or ""
        chapters = source_info.get("source_chapters") or []
        ocr_texts = source_info.get("ocr_texts") or []

        if not raw_title and allow_filename_guess and source_info.get("filename"):
            fname = os.path.splitext(source_info["filename"])[0]
            candidate_fname = re.sub(r'[-_.]+', ' ', fname).strip()
            if candidate_fname and not GENERIC_FILENAME_RE.match(candidate_fname):
                raw_title = candidate_fname

        candidates: List[str] = []
        # Preserve explicit searches, including numeric titles and "Artist - Title".
        if source_info.get("query"):
            candidates.append(source_info["query"])
        has_content_id = bool(source_info.get("source_track") and source_info.get("source_artist"))
        if has_content_id:
            candidates.append(f"{source_info['source_track']} {source_info['source_artist']}".strip())
            candidates.append(source_info["source_track"])

        # 1. Description cues ('Song:', 'Music:', 'Track:', '🎵', 'Artist - Song')
        if description:
            candidates.extend(MediaProcessor.extract_description_candidates(description))

        # 2. Chapters
        for ch in chapters:
            cleaned_ch = _clean_video_title(str(ch), keep_separators=False)
            if 3 <= len(cleaned_ch) <= 70 and cleaned_ch.lower() not in ("intro", "outro", "tutorial"):
                candidates.append(cleaned_ch)

        # 3. Title segments (prioritizing concise song phrases over tutorial prefixes)
        if raw_title and not source_info.get("query"):
            clean_title = _clean_video_title(str(raw_title), keep_separators=False)
            if not re.match(r'^https?://', clean_title, re.IGNORECASE) and not GENERIC_FILENAME_RE.match(clean_title):
                candidates.extend(_split_ranked_title_segments(str(raw_title)))
                if raw_artist and str(raw_artist).lower() not in clean_title.lower() and not re.match(r'^https?://', str(raw_artist), re.IGNORECASE):
                    candidates.append(f"{clean_title} {raw_artist}".strip())
                candidates.append(clean_title)

        # 4. URL slug & query hints
        if webpage_url:
            candidates.extend(MediaProcessor.extract_url_candidates(webpage_url))

        # 5. Pre-extracted video OCR text (if provided)
        for txt in ocr_texts:
            cleaned_ocr = _clean_video_title(str(txt), keep_separators=False)
            if len(cleaned_ocr) >= 3 and not GENERIC_FILENAME_RE.match(cleaned_ocr):
                candidates.append(cleaned_ocr)

        catalog_hit = await MediaProcessor.search_catalog_by_candidates(
            candidates, require_response=bool(source_info.get("query"))
        )

        # 6. Lazy Thumbnail OCR ONLY if earlier text/description/title/URL signals yielded nothing
        if not catalog_hit and thumbnail and not ocr_texts:
            lazy_ocr = await MediaProcessor.extract_video_text_candidates(thumbnail_url=thumbnail)
            if lazy_ocr:
                catalog_hit = await MediaProcessor.search_catalog_by_candidates(lazy_ocr)

        match_source = "content_id" if has_content_id else "catalog_lookup"

        if catalog_hit:
            title = catalog_hit["title"]
            artist = catalog_hit["artist"]
            album = catalog_hit["album"] or "Single Release"
            preview_url = catalog_hit["preview_url"]
            cover_art = catalog_hit["cover_art"] or thumbnail
            release_year = catalog_hit["release_year"]
            genre = catalog_hit["genre"]
            apple_music = catalog_hit["apple_music"]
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
        elif info.get("ocr_texts"):
            fallback_track = {
                "title": info["ocr_texts"][0],
                "artist": "Detected Video Text",
            }
        return {
            "success": True,
            "matched": False,
            "message": ("No matching release found. Try a title and artist together." if info.get("query") else
                        "No song recognized. Try a clip where the music is clearer."),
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
