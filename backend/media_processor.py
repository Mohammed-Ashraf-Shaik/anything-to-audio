import os
import re
import html
import json
import time
import uuid
import wave
import shutil
import socket
import asyncio
import logging
import ipaddress
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, List

import yt_dlp
from backend.config import (
    FFMPEG_PATH,
    FFPROBE_PATH,
    TEMP_DIR,
    TEMP_MAX_AGE_SECONDS,
    FFMPEG_TIMEOUT_SECONDS,
)

logger = logging.getLogger("SonicAM.MediaProcessor")

# Declarative platform matching table (domain patterns -> platform hint)
PLATFORM_HINTS: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("youtube.com", "youtu.be"), "youtube"),
    (("instagram.com", "instagr.am"), "instagram"),
    (("tiktok.com",), "tiktok"),
    (("twitter.com", "x.com", "t.co"), "twitter"),
    (("facebook.com", "fb.watch", "fb.com"), "facebook"),
    (("threads.net",), "threads"),
    (("snapchat.com",), "snapchat"),
    (("linkedin.com",), "linkedin"),
    (("pinterest.com", "pin.it"), "pinterest"),
    (("tumblr.com",), "tumblr"),
    (("twitch.tv",), "twitch"),
    (("vimeo.com",), "vimeo"),
    (("rumble.com",), "rumble"),
    (("kick.com",), "kick"),
    (("dailymotion.com", "dai.ly"), "dailymotion"),
    (("bilibili.com", "b23.tv"), "bilibili"),
    (("kuaishou.com", "kwai.com"), "kuaishou"),
    (("soundcloud.com", "snd.sc"), "soundcloud"),
    (("open.spotify.com", "spotify.link", "spotify.com"), "spotify"),
    (("music.apple.com", "itunes.apple.com"), "apple_music"),
    (("deezer.com", "deezer.page.link"), "deezer"),
    (("shazam.com",), "shazam"),
    (("bandcamp.com",), "bandcamp"),
    (("mixcloud.com",), "mixcloud"),
    (("audiomack.com",), "audiomack"),
    (("reddit.com", "redd.it", "v.redd.it"), "reddit"),
    (("telegram.org", "t.me", "telegram.me"), "telegram"),
    (("discord.com", "discord.gg", "discordapp.com", "discordapp.net"), "discord"),
    (("whatsapp.com", "wa.me"), "whatsapp"),
    (("bsky.app", "bsky.social"), "bluesky"),
    (("mastodon", "mstdn"), "mastodon"),
    (("lemmy",), "lemmy"),
    (("pixelfed",), "pixelfed"),
    (("weibo.com", "weibo.cn"), "weibo"),
    (("xiaohongshu.com", "xhslink.com"), "xiaohongshu"),
    (("douyin.com", "iesdouyin.com"), "douyin"),
    (("vk.com", "vkontakte.ru"), "vk"),
    (("ok.ru", "odnoklassniki.ru"), "okru"),
    (("sharechat.com",), "sharechat"),
    (("mojapp.in",), "moj"),
    (("myjosh.in",), "josh"),
    (("github.com", "raw.githubusercontent.com"), "github"),
)

TRACKING_QUERY_PARAMS = {
    "si", "fbclid", "igshid", "igsh", "mibextid", "sfnsn", "ref", "ref_src",
    "ref_url", "feature", "pp", "s", "share_id", "_t", "_r",
    "is_from_webapp", "sender_device", "rdid", "share_url",
}

DIRECT_MEDIA_EXTENSIONS = (
    ".mp4", ".webm", ".mov", ".m4v", ".mkv", ".avi",
    ".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".m3u8",
)

NOISE_TITLE_TAGS = (
    "Official Music Video", "Official Video", "Official Audio", "Music Video",
    "Lyric Video", "Lyrics", "4K Remaster", "Remastered", "Visualizer",
    "Full Song", "Audio", "Video", "HQ", "HD", "4K", "Shorts", "Short", "Topic",
    "Ultra Slowed", "Super Slowed", "Slowed + Reverb", "Slowed & Reverb", "Slowed", "Sped Up",
    "How To Make", "For Free", "Tutorial", "Voice Watermark", "Watermark",
)

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def _unescape_json_fragment(raw: str) -> str:
    """Safely unescape a JSON string fragment captured via regex."""
    if not raw:
        return ""
    try:
        return json.loads(f'"{raw}"')
    except Exception:
        return html.unescape(raw)


def _clean_video_title(raw_title: str, keep_separators: bool = True) -> str:
    """Strip common video suffixes, brackets, and hashtags while optionally preserving title separators."""
    cleaned = re.sub(r'#\w+', '', raw_title)
    cleaned = re.sub(r'[\(\[\{].*?[\)\]\}]', '', cleaned)
    for noise in NOISE_TITLE_TAGS:
        cleaned = re.sub(rf'\b{re.escape(noise)}\b', '', cleaned, flags=re.IGNORECASE)
    if keep_separators:
        cleaned = re.sub(r'["\'#]+', '', cleaned)
    else:
        cleaned = re.sub(r'["\'#|]+', '', cleaned)
    return re.sub(r'\s{2,}', ' ', cleaned).strip()


def _host_matches_domain(hostname: str, pattern: str) -> bool:
    """Match hostname strictly on domain-label boundaries to avoid substring collisions like snapcha[t.co]m."""
    if not hostname or not pattern:
        return False
    if "." in pattern:
        return hostname == pattern or hostname.endswith(f".{pattern}")
    return any(label.startswith(pattern) for label in hostname.split("."))


_SOCIAL_NOISE_SEGMENT_RE = re.compile(
    r'^(?:spotlight|watch(?:\s+on\s+\w+)?|tiktok|instagram(?:\s+reels?)?|reels?|'
    r'youtube\s+shorts?|facebook\s+watch|snapchat|posted\s+.*|'
    r'\d+(?:\.\d+)?[kmb]?\s+(?:likes?|views?|comments?|shares?|plays?).*)$',
    re.IGNORECASE,
)


def _split_ranked_title_segments(raw_title: str) -> List[str]:
    """
    Split titles like 'How To Make Viral Beat Tutorial | FUNK BALANÇAR #phonk'
    or Snapchat Spotlight metadata lines into cleaned candidate queries, filtering
    social UI noise and prioritizing concise song-like segments.
    """
    tutorial_words = re.compile(
        r'\b(?:tutorial|how to|viral|watermark|free|making|cook(?:ing)?|fl\s*studio|like)\b',
        re.IGNORECASE,
    )
    ranked: List[Tuple[bool, int, str]] = []
    seen = set()

    for raw_part in re.split(r'\s*[\|—:]\s*|\s+-\s+', raw_title):
        has_handle = bool(re.search(r'(?:^|\s|\()@[A-Za-z0-9_.-]+', raw_part))
        seg = _clean_video_title(re.sub(r'@[A-Za-z0-9_.-]+', '', raw_part), keep_separators=False).strip(" -—:|")
        if len(seg) < 2:
            continue
        if _SOCIAL_NOISE_SEGMENT_RE.match(seg) or re.search(r'\b\d+(?:\.\d+)?[kmb]?\s+(?:likes?|comments?|shares?|views?)\b', seg, re.IGNORECASE):
            continue
        key = seg.lower()
        if key in seen:
            continue
        seen.add(key)
        is_secondary = has_handle or bool(tutorial_words.search(seg))
        ranked.append((is_secondary, len(seg), seg))

    if len(ranked) >= 2:
        ranked.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in ranked]


def _is_disallowed_ip(ip_str: str) -> bool:
    """Return True if an IP address belongs to loopback, private, link-local, or reserved ranges."""
    try:
        ip_obj = ipaddress.ip_address(ip_str)
        return (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        )
    except ValueError:
        return True


class MediaProcessor:
    @staticmethod
    def generate_temp_path(extension: str = "wav") -> Path:
        """Generate unique temporary file path."""
        filename = f"sonic_{uuid.uuid4().hex[:12]}.{extension.lstrip('.')}"
        return TEMP_DIR / filename

    @classmethod
    def cleanup_file(cls, filepath: Optional[Path]) -> None:
        """Safely remove a temporary file."""
        if filepath and filepath.exists():
            try:
                filepath.unlink(missing_ok=True)
            except Exception as e:
                logger.warning(f"Could not delete temp file {filepath}: {e}")

    @classmethod
    def cleanup_stem_files(cls, stem: str, keep: Optional[Path] = None) -> None:
        """Remove all temporary files sharing a stem except the optional target file."""
        if not stem or not TEMP_DIR.exists():
            return
        for candidate in TEMP_DIR.glob(f"{stem}*"):
            if keep and candidate == keep:
                continue
            if candidate.is_file():
                cls.cleanup_file(candidate)

    @classmethod
    def cleanup_stale_temp_files(cls, max_age_seconds: int = TEMP_MAX_AGE_SECONDS) -> int:
        """Sweep orphaned temporary media files older than max_age_seconds."""
        if not TEMP_DIR.exists():
            return 0
        now = time.time()
        removed = 0
        for item in TEMP_DIR.iterdir():
            if not item.is_file():
                continue
            try:
                if item.name.startswith("sonic_") and (now - item.stat().st_mtime) > max_age_seconds:
                    item.unlink(missing_ok=True)
                    removed += 1
            except Exception as e:
                logger.debug(f"Stale temp cleanup note for {item}: {e}")
        if removed:
            logger.info(f"Cleaned {removed} stale temporary files from {TEMP_DIR}")
        return removed

    @staticmethod
    def validate_public_url(url: str) -> str:
        """
        Validate that a URL uses HTTP(S) and does not point to loopback, private,
        link-local, or cloud metadata addresses (SSRF protection).
        """
        parsed = urllib.parse.urlparse(url.strip())
        if parsed.scheme.lower() not in ("http", "https"):
            raise ValueError("Only HTTP and HTTPS media links are supported.")
        hostname = (parsed.hostname or "").strip().lower()
        if not hostname:
            raise ValueError("Invalid URL: missing hostname.")

        if hostname in ("localhost", "localhost.localdomain") or hostname.endswith((".local", ".internal", ".localhost")):
            raise ValueError("Local or internal network URLs are not permitted.")

        # Direct IP literal check
        try:
            ipaddress.ip_address(hostname)
            if _is_disallowed_ip(hostname):
                raise ValueError("Private, loopback, or metadata IP addresses are not permitted.")
            return url
        except ValueError as err:
            if "not permitted" in str(err):
                raise

        # Resolve DNS records and reject internal/private targets
        try:
            addr_infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            for info in addr_infos:
                ip_addr = info[4][0].split("%")[0]
                if _is_disallowed_ip(ip_addr):
                    raise ValueError("URL resolves to a private or restricted network address.")
        except socket.gaierror:
            # Let downstream HTTP/extractor handle unreachable external domains gracefully
            pass

        return url

    @classmethod
    async def validate_public_url_async(cls, url: str) -> str:
        """Async wrapper for SSRF-safe public URL validation."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, cls.validate_public_url, url)

    @staticmethod
    async def _run_subprocess(cmd: List[str], timeout: int = FFMPEG_TIMEOUT_SECONDS) -> Tuple[int, bytes, bytes]:
        """Run an async subprocess with bounded timeout and guaranteed cleanup on hang."""
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
            return process.returncode, stdout, stderr
        except asyncio.TimeoutError:
            try:
                process.kill()
                await process.communicate()
            except Exception:
                pass
            raise RuntimeError(f"Media processing timed out after {timeout}s.")

    @classmethod
    async def probe_media_metadata(cls, input_path: Path) -> Dict[str, Any]:
        """Extract embedded container tags (title, artist, album, duration) via ffprobe if available."""
        if not FFPROBE_PATH or not input_path.exists():
            return {}
        cmd = [
            FFPROBE_PATH,
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            str(input_path),
        ]
        try:
            code, stdout, _ = await cls._run_subprocess(cmd, timeout=10)
            if code != 0 or not stdout:
                return {}
            info = json.loads(stdout.decode(errors="replace"))
            fmt = info.get("format", {})
            tags = {str(k).lower(): str(v).strip() for k, v in (fmt.get("tags") or {}).items() if v}
            duration_raw = fmt.get("duration")
            return {
                "embedded_title": tags.get("title"),
                "embedded_artist": tags.get("artist") or tags.get("album_artist") or tags.get("performer"),
                "embedded_album": tags.get("album"),
                "duration": float(duration_raw) if duration_raw else None,
            }
        except Exception as e:
            logger.debug(f"Metadata probe skipped for {input_path.name}: {e}")
            return {}

    @staticmethod
    def get_wav_duration(wav_path: Path) -> float:
        """Fast stdlib WAV duration lookup in seconds."""
        try:
            with wave.open(str(wav_path), "rb") as wf:
                rate = wf.getframerate()
                frames = wf.getnframes()
                return frames / float(rate) if rate > 0 else 0.0
        except Exception:
            return 0.0

    @classmethod
    def slice_wav_window(cls, wav_path: Path, start_seconds: float, duration_seconds: float = 14.0) -> Optional[Path]:
        """
        Zero-dependency sub-clip extraction from an existing PCM WAV using stdlib wave.
        Enables multi-window acoustic fingerprinting in milliseconds without re-invoking FFmpeg.
        """
        if not wav_path.exists():
            return None
        try:
            with wave.open(str(wav_path), "rb") as wf:
                rate = wf.getframerate()
                total_frames = wf.getnframes()
                if rate <= 0 or total_frames <= 0:
                    return None
                total_dur = total_frames / float(rate)
                if start_seconds >= max(0.0, total_dur - 2.5):
                    return None

                start_frame = max(0, int(start_seconds * rate))
                frames_to_read = min(int(duration_seconds * rate), total_frames - start_frame)
                if frames_to_read < rate * 2:
                    return None

                wf.setpos(start_frame)
                raw_frames = wf.readframes(frames_to_read)

                slice_path = cls.generate_temp_path("wav")
                with wave.open(str(slice_path), "wb") as out_wf:
                    out_wf.setnchannels(wf.getnchannels())
                    out_wf.setsampwidth(wf.getsampwidth())
                    out_wf.setframerate(rate)
                    out_wf.writeframes(raw_frames)
                return slice_path
        except Exception as e:
            logger.debug(f"WAV window slice failed at {start_seconds}s: {e}")
            return None

    @classmethod
    async def extract_audio_from_file(
        cls,
        input_path: Path,
        start_time: int = 0,
        duration: int = 45,
    ) -> Path:
        """
        Extract audio from any video/audio file into normalized 44.1kHz 16-bit WAV.
        Works with MP4, MKV, MOV, WEBM, MP3, M4A, FLAC, OGG, etc.
        """
        output_wav = cls.generate_temp_path("wav")
        ffmpeg_bin = FFMPEG_PATH or "ffmpeg"

        cmd1 = [
            ffmpeg_bin,
            "-y",
            "-ss", str(start_time),
            "-i", str(input_path),
            "-map", "0:a:0?",
            "-t", str(duration),
            "-vn",
            "-acodec", "pcm_s16le",
            "-ar", "44100",
            "-ac", "2",
            str(output_wav),
        ]

        logger.info(f"Extracting audio using FFmpeg: {' '.join(cmd1)}")
        returncode, _, stderr = await cls._run_subprocess(cmd1)
        err_msg = stderr.decode(errors="replace")

        no_audio_markers = (
            "does not contain any stream",
            "matches no streams",
            "no audio stream",
            "output file #0 does not contain any stream",
        )
        if returncode != 0 and any(s in err_msg.lower() for s in no_audio_markers):
            cls.cleanup_file(output_wav)
            raise ValueError("This video file does not contain an audio track. Please upload a video with sound.")

        # Fallback attempt: output seek without -map if fast seek failed
        if returncode != 0 or not output_wav.exists() or output_wav.stat().st_size <= 44:
            logger.warning(f"Fast seek extraction failed (code {returncode}), attempting output seek fallback...")
            cls.cleanup_file(output_wav)
            cmd2 = [
                ffmpeg_bin,
                "-y",
                "-i", str(input_path),
                "-ss", str(start_time),
                "-t", str(duration),
                "-vn",
                "-acodec", "pcm_s16le",
                "-ar", "44100",
                "-ac", "2",
                str(output_wav),
            ]
            returncode, _, stderr = await cls._run_subprocess(cmd2)
            err_msg = stderr.decode(errors="replace")

        if returncode != 0:
            cls.cleanup_file(output_wav)
            if any(s in err_msg.lower() for s in no_audio_markers):
                raise ValueError("This video file does not contain an audio track. Please upload a video with sound.")
            raise RuntimeError(f"Audio extraction failed: {err_msg[-300:]}")

        if not output_wav.exists() or output_wav.stat().st_size <= 44:
            cls.cleanup_file(output_wav)
            raise RuntimeError("FFmpeg generated empty audio output from uploaded media.")

        logger.info(f"Audio extracted successfully to {output_wav} ({output_wav.stat().st_size} bytes)")
        return output_wav

    @staticmethod
    def normalize_video_url(raw_url: str) -> Tuple[str, bool, Optional[str]]:
        """
        Normalize video URLs from different platforms (Shorts, youtu.be, mobile shares),
        strip tracking parameters safely without destroying video IDs, and detect direct media streams.
        Returns (clean_url, is_direct_media, platform_hint).
        """
        clean_match = re.search(r'https?://[^\s<>"\')\]]+', raw_url)
        clean_url = clean_match.group(0).rstrip('.,;:') if clean_match else raw_url.strip()

        parsed = urllib.parse.urlparse(clean_url)
        host_lower = (parsed.hostname or "").lower()
        platform_hint = None
        for domains, hint in PLATFORM_HINTS:
            if any(_host_matches_domain(host_lower, d) for d in domains):
                platform_hint = hint
                break

        # Case-insensitive normalization of YouTube mobile/music subdomains
        if parsed.netloc:
            netloc_lower = parsed.netloc.lower()
            if netloc_lower in ("music.youtube.com", "m.youtube.com"):
                parsed = parsed._replace(netloc="www.youtube.com")
                clean_url = urllib.parse.urlunparse(parsed)

        # YouTube Shorts, youtu.be, embed, live -> canonical watch URL
        shorts_match = re.search(r'(?:https?://)?(?:www\.|m\.)?youtube\.com/shorts/([a-zA-Z0-9_-]+)', clean_url, re.IGNORECASE)
        if shorts_match:
            clean_url = f"https://www.youtube.com/watch?v={shorts_match.group(1)}"
        else:
            youtu_match = re.search(r'(?:https?://)?youtu\.be/([a-zA-Z0-9_-]+)', clean_url, re.IGNORECASE)
            if youtu_match:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(clean_url).query)
                t_param = f"&t={qs['t'][0]}" if "t" in qs else ""
                clean_url = f"https://www.youtube.com/watch?v={youtu_match.group(1)}{t_param}"
            else:
                embed_or_live = re.search(r'youtube\.com/(?:embed|live)/([a-zA-Z0-9_-]+)', clean_url, re.IGNORECASE)
                if embed_or_live:
                    clean_url = f"https://www.youtube.com/watch?v={embed_or_live.group(1)}"

        # Strip ONLY tracking query parameters while preserving essential resource params (e.g. Facebook ?v=...)
        parsed_clean = urllib.parse.urlparse(clean_url)
        if parsed_clean.query:
            params = urllib.parse.parse_qsl(parsed_clean.query, keep_blank_values=False)
            filtered = [
                (k, v) for k, v in params
                if k.lower() not in TRACKING_QUERY_PARAMS and not k.lower().startswith("utm_")
            ]
            clean_url = urllib.parse.urlunparse(
                parsed_clean._replace(query=urllib.parse.urlencode(filtered))
            )

        url_path = clean_url.split("?")[0].lower()
        is_direct = url_path.endswith(DIRECT_MEDIA_EXTENSIONS)

        return clean_url, is_direct, platform_hint

    @classmethod
    async def extract_audio_from_stream(
        cls,
        stream_url: str,
        start_time: int = 0,
        duration: int = 45,
        headers: Optional[Dict[str, str]] = None,
    ) -> Path:
        """
        Directly stream and slice audio from a remote media or stream URL into normalized 44.1kHz WAV.
        Retries cleanly without reconnect/fast-seek flags for HLS/fragmented streams.
        """
        await cls.validate_public_url_async(stream_url)
        ffmpeg_bin = FFMPEG_PATH or "ffmpeg"

        def _build_cmd(output_wav: Path, use_reconnect: bool, fast_seek: bool) -> List[str]:
            cmd = [ffmpeg_bin, "-y"]
            if headers:
                header_str = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
                cmd.extend(["-headers", header_str])
            if use_reconnect and stream_url.startswith(("http://", "https://")) and ".m3u8" not in stream_url.lower():
                cmd.extend(["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"])
            if fast_seek and start_time > 0:
                cmd.extend(["-ss", str(start_time)])
            cmd.extend(["-i", str(stream_url)])
            if not fast_seek and start_time > 0:
                cmd.extend(["-ss", str(start_time)])
            cmd.extend([
                "-t", str(duration),
                "-vn",
                "-acodec", "pcm_s16le",
                "-ar", "44100",
                "-ac", "2",
                str(output_wav),
            ])
            return cmd

        attempts = [(True, True), (False, False)]
        last_err = ""
        for use_reconnect, fast_seek in attempts:
            output_wav = cls.generate_temp_path("wav")
            ffmpeg_cmd = _build_cmd(output_wav, use_reconnect, fast_seek)
            logger.info(f"Direct stream demuxing via FFmpeg (reconnect={use_reconnect}): {' '.join(ffmpeg_cmd[:6])}...")
            try:
                returncode, _, stderr = await cls._run_subprocess(ffmpeg_cmd)
                if returncode == 0 and output_wav.exists() and output_wav.stat().st_size > 44:
                    return output_wav
                last_err = stderr.decode(errors="replace")
            except Exception as exc:
                last_err = str(exc)
            cls.cleanup_file(output_wav)

        logger.error(f"FFmpeg stream demuxing failed: {last_err[-400:]}")
        raise RuntimeError(f"FFmpeg stream extraction failed: {last_err[-200:]}")

    @staticmethod
    def _score_catalog_hit(query: str, track_name: str, artist_name: str) -> int:
        """Score how well a catalog result matches the query; returns 0 if unrelated."""
        stop = {"the", "and", "for", "with", "from", "feat", "ft", "song", "music", "audio", "video", "official", "slowed", "reverb"}
        q_tokens = {t for t in re.findall(r'[a-z0-9]{2,}', query.lower()) if t not in stop}
        if not q_tokens:
            return 1
        target = f"{track_name} {artist_name}".lower()
        t_tokens = set(re.findall(r'[a-z0-9]{2,}', target))
        overlap = len(q_tokens & t_tokens)
        if overlap == 0:
            # Allow ASCII-folded accent match (e.g., BALANCAR vs BALANÇAR)
            import unicodedata
            norm_q = {unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode() for t in q_tokens}
            norm_t = unicodedata.normalize("NFKD", target).encode("ascii", "ignore").decode()
            if not any(nt and nt in norm_t for nt in norm_q):
                return 0
            overlap = 1
        # Require at least half of short query tokens (or >=2 for longer queries) to prevent random hits
        min_req = 1 if len(q_tokens) <= 2 else max(2, len(q_tokens) // 2)
        if overlap < min_req:
            return 0
        exact_bonus = 3 if query.strip().lower() in track_name.lower() else 0
        return overlap + exact_bonus

    @classmethod
    async def search_catalog_by_candidates(cls, candidates: List[str]) -> Optional[Dict[str, Any]]:
        """
        Query iTunes Search API and Deezer Search API across ranked candidate queries,
        returning the strongest verified catalog match (with artwork + preview stream).
        """
        clean_cands: List[str] = []
        seen = set()
        for q in candidates:
            q_s = re.sub(r'\s{2,}', ' ', str(q or "")).strip()
            if len(q_s) < 2 or re.match(r'^https?://', q_s, re.IGNORECASE):
                continue
            key = q_s.lower()
            if key not in seen:
                seen.add(key)
                clean_cands.append(q_s)

        if not clean_cands:
            return None

        loop = asyncio.get_running_loop()

        def _search_sync() -> Optional[Dict[str, Any]]:
            for query in clean_cands[:12]:
                # 1. iTunes Search
                try:
                    url = f"https://itunes.apple.com/search?term={urllib.parse.quote(query)}&entity=song&limit=4"
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        data = json.loads(resp.read().decode())
                        best_item = None
                        best_score = 0
                        for item in data.get("results", []):
                            sc = cls._score_catalog_hit(query, item.get("trackName", ""), item.get("artistName", ""))
                            if sc > best_score:
                                best_score = sc
                                best_item = item
                        if best_item:
                            return {
                                "title": best_item.get("trackName") or query,
                                "artist": best_item.get("artistName") or "Artist",
                                "album": best_item.get("collectionName") or "Single Release",
                                "preview_url": best_item.get("previewUrl"),
                                "cover_art": (best_item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb"),
                                "release_year": (best_item.get("releaseDate") or "")[:4] or None,
                                "genre": best_item.get("primaryGenreName") or "Music",
                                "apple_music": best_item.get("trackViewUrl"),
                            }
                except Exception as e:
                    logger.debug(f"iTunes catalog note for '{query}': {e}")

                # 2. Deezer Search Fallback
                try:
                    dz_url = f"https://api.deezer.com/search?q={urllib.parse.quote(query)}&limit=4"
                    req = urllib.request.Request(dz_url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        dz_data = json.loads(resp.read().decode())
                        best_dz = None
                        best_score = 0
                        for item in dz_data.get("data", []):
                            t_name = item.get("title") or ""
                            a_name = (item.get("artist") or {}).get("name", "")
                            sc = cls._score_catalog_hit(query, t_name, a_name)
                            if sc > best_score:
                                best_score = sc
                                best_dz = item
                        if best_dz:
                            alb = best_dz.get("album") or {}
                            return {
                                "title": best_dz.get("title") or query,
                                "artist": (best_dz.get("artist") or {}).get("name") or "Artist",
                                "album": alb.get("title") or "Single Release",
                                "preview_url": best_dz.get("preview"),
                                "cover_art": alb.get("cover_xl") or alb.get("cover_big") or "",
                                "release_year": None,
                                "genre": "Music",
                                "apple_music": None,
                            }
                except Exception as e:
                    logger.debug(f"Deezer catalog note for '{query}': {e}")

            return None

        return await loop.run_in_executor(None, _search_sync)

    @classmethod
    async def resolve_youtube_fallback(cls, clean_url: str) -> Optional[Dict[str, Any]]:
        """
        Resilient multi-signal fallback for YouTube videos & Shorts when extraction faces blocks:
        1. Inspects YouTube HTML for verified Content ID music tags AND full video description.
        2. Queries YouTube oEmbed + NoEmbed for canonical title/author/thumbnail.
        3. Builds prioritized candidates from Content ID, description, concise title segments,
           URL slugs, and thumbnail OCR, verifying against iTunes & Deezer catalogs.
        """
        loop = asyncio.get_running_loop()

        def _fetch_page_and_oembed():
            music_info = None
            raw_title = ""
            author = ""
            thumbnail = ""
            description = ""

            canonical_url = clean_url
            vid_m = re.search(r'(?:v=|/shorts/|youtu\.be/|/v/|embed/|live/)([a-zA-Z0-9_-]{11})', clean_url)
            vid_id = vid_m.group(1) if vid_m else None
            if vid_id:
                canonical_url = f"https://www.youtube.com/watch?v={vid_id}"
                thumbnail = f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"

            try:
                req = urllib.request.Request(canonical_url, headers=BROWSER_HEADERS)
                with urllib.request.urlopen(req, timeout=6) as resp:
                    page_html = resp.read().decode("utf-8", errors="replace")

                    m_desc = re.search(r'"shortDescription":"((?:\\.|[^"\\])*)"', page_html)
                    if m_desc:
                        description = _unescape_json_fragment(m_desc.group(1)).strip()
                    if not description:
                        m_attr_d = re.search(r'"attributedDescription":\{"content":"((?:\\.|[^"\\])*)"', page_html)
                        if m_attr_d:
                            description = _unescape_json_fragment(m_attr_d.group(1)).strip()
                    if not description:
                        m_meta_d = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', page_html, re.IGNORECASE)
                        if m_meta_d:
                            description = html.unescape(m_meta_d.group(1)).strip()

                    m_attr = re.search(
                        r'"imageStyle":"VIDEO_ATTRIBUTE_IMAGE_STYLE_SQUARE","title":"((?:\\.|[^"\\])*)","subtitle":"((?:\\.|[^"\\])*)"(?:,"secondarySubtitle":\{"content":"((?:\\.|[^"\\])*)"\})?',
                        page_html,
                    )
                    if m_attr:
                        music_info = {
                            "title": _unescape_json_fragment(m_attr.group(1)).strip(),
                            "artist": _unescape_json_fragment(m_attr.group(2)).strip(),
                            "album": _unescape_json_fragment(m_attr.group(3)).strip() if m_attr.group(3) else None,
                        }

                    if not music_info:
                        m_runs = re.search(r'"dialogMessages":\[\{"runs":(\[.*?\])\}\]', page_html)
                        if m_runs:
                            try:
                                runs = json.loads(m_runs.group(1))
                                song = artist = album = current_key = None
                                for r in runs:
                                    txt = r.get("text", "").strip().rstrip(":")
                                    if txt in ("Song", "Artist", "Album", "Licensed to YouTube by", "Writers"):
                                        current_key = txt
                                    elif current_key and txt and txt != ":":
                                        if current_key == "Song" and not song:
                                            song = txt
                                        elif current_key == "Artist" and not artist:
                                            artist = txt
                                        elif current_key == "Album" and not album:
                                            album = txt
                                        current_key = None
                                if song:
                                    music_info = {"title": song, "artist": artist, "album": album}
                            except Exception:
                                pass
            except Exception as e:
                logger.debug(f"YouTube HTML inspection note: {e}")

            for endpoint in (
                f"https://www.youtube.com/oembed?url={urllib.parse.quote(canonical_url)}&format=json",
                f"https://noembed.com/embed?url={urllib.parse.quote(canonical_url)}",
            ):
                if raw_title:
                    break
                try:
                    req_oe = urllib.request.Request(endpoint, headers=BROWSER_HEADERS)
                    with urllib.request.urlopen(req_oe, timeout=5) as resp:
                        oe_data = json.loads(resp.read().decode())
                        if oe_data.get("title"):
                            raw_title = oe_data.get("title", "")
                            author = oe_data.get("author_name", "")
                            thumbnail = oe_data.get("thumbnail_url") or thumbnail
                except Exception as e:
                    logger.debug(f"oEmbed lookup note ({endpoint[:30]}): {e}")

            return music_info, raw_title, author, thumbnail, description

        music_info, raw_title, author, thumbnail, description = await loop.run_in_executor(None, _fetch_page_and_oembed)
        if not music_info and not raw_title and not description:
            return None

        if music_info:
            clean_title = music_info["title"]
            if music_info.get("artist"):
                author = music_info["artist"]
        else:
            clean_title = _clean_video_title(raw_title, keep_separators=False)

        candidates: List[str] = []
        if music_info:
            if music_info.get("artist"):
                candidates.append(f"{music_info['title']} {music_info['artist']}")
            candidates.append(music_info["title"])

        # Priority: explicit song lines in description + concise pipe/dash segments from title
        desc_candidates = cls.extract_description_candidates(description)
        title_segments = _split_ranked_title_segments(raw_title) if raw_title else []

        # If title segments contain both a concise track segment and a tutorial intro, prioritize description + concise segment first
        candidates.extend(desc_candidates)
        candidates.extend(title_segments)
        if len(title_segments) >= 2:
            candidates.append(f"{title_segments[0]} {title_segments[1]}")
        if clean_title:
            if author and author.lower() not in clean_title.lower() and not re.search(
                r'world|channel|records|production|official|vevo', author, re.IGNORECASE
            ):
                candidates.append(f"{clean_title} {author}".strip())
            candidates.append(clean_title)
        candidates.extend(cls.extract_url_candidates(clean_url))

        catalog_hit = await cls.search_catalog_by_candidates(candidates)

        # Last-resort visual signal: read on-screen text from video thumbnail via OCR if catalog didn't match yet
        if not catalog_hit and thumbnail:
            ocr_cands = await cls.extract_video_text_candidates(thumbnail_url=thumbnail)
            if ocr_cands:
                catalog_hit = await cls.search_catalog_by_candidates(ocr_cands)

        if catalog_hit:
            track_name = catalog_hit["title"]
            artist_name = catalog_hit["artist"]
            album_name = catalog_hit["album"] or (music_info.get("album") if music_info else "Single Release")
            genre_name = catalog_hit["genre"]
            release_date = catalog_hit["release_year"]
            preview_url = catalog_hit["preview_url"]
            cover_art = catalog_hit["cover_art"] or thumbnail
            apple_music = catalog_hit["apple_music"]
            match_source = "content_id" if music_info else "catalog_lookup"
        elif music_info:
            track_name = music_info["title"]
            artist_name = music_info.get("artist") or (author or "Music Artist")
            album_name = music_info.get("album") or "Single Release"
            genre_name = "Music"
            release_date = None
            preview_url = None
            cover_art = thumbnail
            apple_music = None
            match_source = "content_id"
        else:
            # Never fabricate fake song names from unverified tutorial/clickbait video titles
            return None

        search_q = urllib.parse.quote(f"{track_name} {artist_name}")
        if not apple_music:
            apple_music = f"https://music.apple.com/us/search?term={search_q}"

        song_dict = {
            "title": track_name,
            "artist": artist_name,
            "album": album_name,
            "label": "Music Catalog",
            "release_year": release_date,
            "genre": genre_name,
            "cover_art": cover_art,
            "preview_url": preview_url,
            "lyrics": [],
            "has_lyrics": False,
            "offset_seconds": None,
            "match_source": match_source,
            "links": {
                "shazam": None,
                "spotify": f"https://open.spotify.com/search/{search_q}",
                "apple_music": apple_music,
                "youtube_music": f"https://music.youtube.com/search?q={search_q}",
            },
        }

        if preview_url:
            try:
                preview_wav = await cls.extract_audio_from_stream(preview_url, start_time=0, duration=20)
                if preview_wav.exists() and preview_wav.stat().st_size > 44:
                    return {
                        "wav_path": preview_wav,
                        "source_info": {
                            "source_title": raw_title or track_name,
                            "source_uploader": author,
                            "source_thumbnail": cover_art,
                            "source_description": description[:1500] if description else None,
                            "webpage_url": clean_url,
                            "fallback_song": song_dict,
                        },
                    }
            except Exception as e:
                logger.warning(f"Preview extraction failed: {e}")

        return {
            "direct_result": True,
            "resolved_song": {
                "success": True,
                "matched": True,
                "match_source": match_source,
                "song": song_dict,
                "source_info": {
                    "source_title": raw_title or track_name,
                    "source_uploader": author,
                    "source_thumbnail": cover_art,
                    "source_description": description[:1500] if description else None,
                    "webpage_url": clean_url,
                },
            },
        }

    @staticmethod
    def _extract_json_ld_media(page_html: str) -> Tuple[List[str], List[str], Optional[Dict[str, str]]]:
        """
        Parse Schema.org <script type="application/ld+json"> blocks for VideoObject,
        AudioObject, or MusicRecording media URLs, embed URLs, and track hints.
        """
        streams: List[str] = []
        embeds: List[str] = []
        track_hint: Optional[Dict[str, str]] = None

        def _walk(node: Any) -> None:
            nonlocal track_hint
            if isinstance(node, list):
                for item in node:
                    _walk(item)
                return
            if not isinstance(node, dict):
                return

            node_type = str(node.get("@type", "")).lower()
            c_url = node.get("contentUrl")
            if isinstance(c_url, str) and c_url.strip():
                streams.append(c_url.strip())
            e_url = node.get("embedUrl")
            if isinstance(e_url, str) and e_url.strip():
                embeds.append(e_url.strip())

            if "musicrecording" in node_type and not track_hint:
                name = node.get("name")
                by_artist = node.get("byArtist")
                artist_name = ""
                if isinstance(by_artist, dict):
                    artist_name = str(by_artist.get("name") or "").strip()
                elif isinstance(by_artist, list) and by_artist:
                    first = by_artist[0]
                    artist_name = str(first.get("name") if isinstance(first, dict) else first or "").strip()
                elif isinstance(by_artist, str):
                    artist_name = by_artist.strip()
                if isinstance(name, str) and name.strip():
                    track_hint = {"title": name.strip(), "artist": artist_name}

            for val in node.values():
                if isinstance(val, (dict, list)):
                    _walk(val)

        for m in re.finditer(
            r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            page_html,
            re.IGNORECASE | re.DOTALL,
        ):
            raw_json = m.group(1).strip()
            if not raw_json:
                continue
            try:
                _walk(json.loads(raw_json))
            except Exception:
                continue

        return streams, embeds, track_hint

    @staticmethod
    def _normalize_embed_url(raw_embed: str, base_url: str) -> Optional[str]:
        """Convert iframe/player embed URLs (YouTube, Vimeo, SoundCloud, Spotify) into extractable URLs."""
        link = html.unescape(raw_embed).strip()
        if not link:
            return None
        if link.startswith("//"):
            link = "https:" + link
        elif not link.startswith(("http://", "https://")):
            link = urllib.parse.urljoin(base_url, link)

        yt = re.search(r'(?:youtube\.com|youtube-nocookie\.com)/embed/([a-zA-Z0-9_-]{11})', link, re.IGNORECASE)
        if yt:
            return f"https://www.youtube.com/watch?v={yt.group(1)}"

        vimeo = re.search(r'player\.vimeo\.com/video/(\d+)', link, re.IGNORECASE)
        if vimeo:
            return f"https://vimeo.com/{vimeo.group(1)}"

        if "w.soundcloud.com/player" in link.lower():
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
            if "url" in qs and qs["url"]:
                return qs["url"][0]

        sp = re.search(r'open\.spotify\.com/embed/track/([a-zA-Z0-9]+)', link, re.IGNORECASE)
        if sp:
            return f"https://open.spotify.com/track/{sp.group(1)}"

        if "bandcamp.com/EmbeddedPlayer" in link:
            return link

        return None

    @classmethod
    async def resolve_music_service_url(
        cls,
        clean_url: str,
        platform_hint: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        """
        Resolve Spotify, Apple Music, Deezer, or Shazam web links by looking up track metadata
        and extracting the official preview WAV for acoustic confirmation or returning rich catalog details.
        """
        loop = asyncio.get_running_loop()

        def _resolve_sync() -> Optional[Dict[str, Any]]:
            title = ""
            artist = ""
            album = "Single Release"
            cover_art = ""
            preview_url = None
            genre = "Music"
            release_year = None
            apple_music_url = None

            # Guard against service root/landing pages (no specific track/song path)
            parsed_ms = urllib.parse.urlparse(clean_url)
            if not parsed_ms.path or parsed_ms.path.strip("/") == "":
                return None

            # 1. Apple Music (?i=<trackId> or /song/<slug>/<trackId>)
            if platform_hint == "apple_music":
                m_id = re.search(r'(?:[?&]i=|/song/[^/]+/)(\d+)', clean_url)
                if m_id:
                    try:
                        lookup_url = f"https://itunes.apple.com/lookup?id={m_id.group(1)}"
                        req = urllib.request.Request(lookup_url, headers=BROWSER_HEADERS)
                        with urllib.request.urlopen(req, timeout=6) as resp:
                            data = json.loads(resp.read().decode())
                            if data.get("resultCount", 0) > 0:
                                item = data["results"][0]
                                title = item.get("trackName") or ""
                                artist = item.get("artistName") or ""
                                album = item.get("collectionName") or album
                                preview_url = item.get("previewUrl")
                                cover_art = (item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
                                genre = item.get("primaryGenreName") or genre
                                release_year = (item.get("releaseDate") or "")[:4] or None
                                apple_music_url = item.get("trackViewUrl") or clean_url
                    except Exception as e:
                        logger.debug(f"Apple Music lookup note: {e}")

            # 2. Deezer Track API
            elif platform_hint == "deezer":
                m_dz = re.search(r'deezer\.com/(?:[a-z]{2}/)?track/(\d+)', clean_url, re.IGNORECASE)
                if m_dz:
                    try:
                        req = urllib.request.Request(f"https://api.deezer.com/track/{m_dz.group(1)}", headers=BROWSER_HEADERS)
                        with urllib.request.urlopen(req, timeout=6) as resp:
                            dz = json.loads(resp.read().decode())
                            if dz.get("title"):
                                title = dz["title"]
                                artist = (dz.get("artist") or {}).get("name", "")
                                album = (dz.get("album") or {}).get("title", album)
                                cover_art = (dz.get("album") or {}).get("cover_xl") or (dz.get("album") or {}).get("cover_big") or ""
                                preview_url = dz.get("preview")
                                release_year = (dz.get("release_date") or "")[:4] or None
                    except Exception as e:
                        logger.debug(f"Deezer API note: {e}")

            # 3. Spotify oEmbed + HTML OpenGraph fallback
            elif platform_hint == "spotify":
                try:
                    oe_url = f"https://open.spotify.com/oembed?url={urllib.parse.quote(clean_url)}"
                    req = urllib.request.Request(oe_url, headers=BROWSER_HEADERS)
                    with urllib.request.urlopen(req, timeout=6) as resp:
                        oe = json.loads(resp.read().decode())
                        title = oe.get("title") or ""
                        cover_art = oe.get("thumbnail_url") or ""
                except Exception as e:
                    logger.debug(f"Spotify oEmbed note: {e}")

            # Fallback HTML inspection for Spotify/Apple/Shazam/Deezer pages when API fields are incomplete
            if not title or not artist:
                try:
                    req = urllib.request.Request(clean_url, headers=BROWSER_HEADERS)
                    with urllib.request.urlopen(req, timeout=7) as resp:
                        page_html = resp.read(1024 * 1024).decode("utf-8", errors="replace")
                        og_title_m = re.search(
                            r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
                            page_html,
                            re.IGNORECASE,
                        )
                        og_desc_m = re.search(
                            r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']',
                            page_html,
                            re.IGNORECASE,
                        )
                        og_img_m = re.search(
                            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
                            page_html,
                            re.IGNORECASE,
                        )
                        page_title_m = re.search(r'<title[^>]*>(.*?)</title>', page_html, re.IGNORECASE | re.DOTALL)

                        raw_t = html.unescape(og_title_m.group(1)).strip() if og_title_m else (
                            html.unescape(page_title_m.group(1)).strip() if page_title_m else ""
                        )
                        raw_d = html.unescape(og_desc_m.group(1)).strip() if og_desc_m else ""
                        if not cover_art and og_img_m:
                            cover_art = html.unescape(og_img_m.group(1)).strip()

                        if platform_hint == "spotify":
                            # Spotify <title>: "Song - song and lyrics by Artist | Spotify"
                            m_sp = re.match(r'^(.+?)\s*[-—]\s*(?:song(?:\s+and\s+lyrics)?|Single)\s+by\s+(.+?)\s*\|\s*Spotify', raw_t, re.IGNORECASE)
                            if m_sp:
                                title = title or m_sp.group(1).strip()
                                artist = artist or m_sp.group(2).strip()
                            elif raw_d:
                                # "Artist · Song · Year" or "Listen to Title on Spotify. Artist · Song · Year"
                                desc_clean = re.sub(r'^Listen to .*? on Spotify\.\s*', '', raw_d, flags=re.IGNORECASE)
                                segs = [s.strip() for s in desc_clean.split("·") if s.strip()]
                                if segs and not artist:
                                    artist = segs[0]
                            title = title or re.sub(r'\s*\|\s*Spotify$', '', raw_t, flags=re.IGNORECASE).strip()
                        elif platform_hint == "shazam":
                            cleaned = re.sub(r':\s*Song Lyrics.*$|\|\s*Shazam$', '', raw_t, flags=re.IGNORECASE).strip()
                            if " - " in cleaned and not title:
                                t_part, a_part = cleaned.split(" - ", 1)
                                title, artist = t_part.strip(), a_part.strip()
                            else:
                                title = title or cleaned
                        elif raw_t and not title:
                            title = re.sub(r'\s*[-|]\s*(?:Apple Music|Deezer).*$', '', raw_t, flags=re.IGNORECASE).strip()
                except Exception as e:
                    logger.debug(f"Music service HTML parse note: {e}")

            if not title or title.lower() in ("spotify", "apple music", "deezer", "shazam"):
                return None

            # Enrich with iTunes catalog preview if we don't already have a preview_url
            if not preview_url:
                try:
                    query = f"{title} {artist}".strip()
                    it_url = f"https://itunes.apple.com/search?term={urllib.parse.quote(query)}&entity=song&limit=1"
                    req = urllib.request.Request(it_url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        it_data = json.loads(resp.read().decode())
                        if it_data.get("resultCount", 0) > 0:
                            item = it_data["results"][0]
                            title = item.get("trackName") or title
                            artist = item.get("artistName") or artist or "Music Artist"
                            album = item.get("collectionName") or album
                            preview_url = item.get("previewUrl")
                            cover_art = (item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb") or cover_art
                            genre = item.get("primaryGenreName") or genre
                            release_year = (item.get("releaseDate") or "")[:4] or release_year
                            apple_music_url = item.get("trackViewUrl") or apple_music_url
                except Exception as e:
                    logger.debug(f"iTunes enrichment note for {platform_hint}: {e}")

            artist = artist or "Music Artist"
            search_q = urllib.parse.quote(f"{title} {artist}")
            song_dict = {
                "title": title,
                "artist": artist,
                "album": album,
                "label": "Music Catalog",
                "release_year": release_year,
                "genre": genre,
                "cover_art": cover_art or None,
                "preview_url": preview_url,
                "lyrics": [],
                "has_lyrics": False,
                "offset_seconds": None,
                "match_source": "catalog_lookup",
                "links": {
                    "shazam": clean_url if platform_hint == "shazam" else None,
                    "spotify": clean_url if platform_hint == "spotify" else f"https://open.spotify.com/search/{search_q}",
                    "apple_music": apple_music_url or (clean_url if platform_hint == "apple_music" else f"https://music.apple.com/us/search?term={search_q}"),
                    "youtube_music": f"https://music.youtube.com/search?q={search_q}",
                },
            }
            return {"song_dict": song_dict, "preview_url": preview_url, "title": title, "artist": artist, "cover_art": cover_art}

        resolved = await loop.run_in_executor(None, _resolve_sync)
        if not resolved:
            return None

        preview_url = resolved.get("preview_url")
        song_dict = resolved["song_dict"]
        source_info = {
            "source_title": resolved["title"],
            "source_uploader": resolved["artist"],
            "source_thumbnail": resolved["cover_art"],
            "webpage_url": clean_url,
            "fallback_song": song_dict,
        }

        if preview_url:
            try:
                preview_wav = await cls.extract_audio_from_stream(preview_url, start_time=0, duration=20)
                if preview_wav.exists() and preview_wav.stat().st_size > 44:
                    return {"wav_path": preview_wav, "source_info": source_info}
            except Exception as e:
                logger.warning(f"Music service preview extraction note: {e}")

        return {
            "direct_result": True,
            "resolved_song": {
                "success": True,
                "matched": True,
                "match_source": "catalog_lookup",
                "song": song_dict,
                "source_info": source_info,
            },
        }

    @classmethod
    async def extract_media_from_html_page(
        cls,
        clean_url: str,
        start_time: int = 0,
        duration: int = 20,
        allow_embed_recursion: bool = True,
    ) -> Optional[Tuple[Optional[Path], Dict[str, Any]]]:
        """
        Inspect arbitrary website pages (blogs, news, music pages, forums, social sites) for:
        1. OpenGraph/Twitter video or audio streams
        2. HTML5 <video>, <audio>, <source>, lazy data-src attributes, and inline stream URLs
        3. Schema.org JSON-LD AudioObject / VideoObject / MusicRecording
        4. Embedded media <iframe> players (YouTube, Vimeo, SoundCloud, Spotify, Bandcamp)
        """
        await cls.validate_public_url_async(clean_url)
        loop = asyncio.get_running_loop()

        def _fetch_page_media():
            try:
                headers = {
                    **BROWSER_HEADERS,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                }
                req = urllib.request.Request(clean_url, headers=headers)
                with urllib.request.urlopen(req, timeout=8) as resp:
                    content_type = (resp.headers.get("Content-Type") or "").lower()
                    if "text/html" not in content_type and "xhtml" not in content_type:
                        return [], [], "", "", None
                    page_html = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")

                    page_title = ""
                    for t_pat in (
                        r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
                        r'<meta[^>]+name=["\']twitter:title["\'][^>]+content=["\']([^"\']+)["\']',
                        r'<title[^>]*>(.*?)</title>',
                    ):
                        tm = re.search(t_pat, page_html, re.IGNORECASE | re.DOTALL)
                        if tm:
                            page_title = html.unescape(tm.group(1)).strip()
                            if page_title:
                                break

                    og_type_m = re.search(
                        r'<meta[^>]+property=["\']og:type["\'][^>]+content=["\']([^"\']+)["\']',
                        page_html,
                        re.IGNORECASE,
                    )
                    og_type = og_type_m.group(1).strip().lower() if og_type_m else ""

                    jsonld_streams, jsonld_embeds, jsonld_track = cls._extract_json_ld_media(page_html)

                    og_patterns = (
                        r'<meta[^>]+property=["\']og:video(?::secure_url|:url)?["\'][^>]+content=["\']([^"\']+)["\']',
                        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:video(?::secure_url|:url)?["\']',
                        r'<meta[^>]+property=["\']og:audio(?::secure_url|:url)?["\'][^>]+content=["\']([^"\']+)["\']',
                        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:audio(?::secure_url|:url)?["\']',
                        r'<meta[^>]+name=["\']twitter:player:stream["\'][^>]+content=["\']([^"\']+)["\']',
                        r'<video[^>]+(?:src|data-src|data-video-src)=["\']([^"\']+)["\']',
                        r'<audio[^>]+(?:src|data-src|data-audio-src)=["\']([^"\']+)["\']',
                        r'<source[^>]+(?:src|data-src)=["\']([^"\']+\.(?:mp4|webm|m4a|mp3|ogg|wav|opus|aac|m3u8)(?:\?[^"\']*)?)["\']',
                        r'["\'](?:contentUrl|streamUrl|mediaUrl|audioUrl|videoUrl)["\']\s*:\s*["\'](https?://[^"\']+\.(?:mp4|webm|m4a|mp3|ogg|wav|m3u8)(?:\?[^"\']*)?)["\']',
                    )
                    raw_candidates: List[str] = []
                    for pat in og_patterns:
                        for m in re.finditer(pat, page_html, re.IGNORECASE):
                            raw_candidates.append(m.group(1))
                    raw_candidates.extend(jsonld_streams)

                    stream_candidates: List[str] = []
                    embed_candidates: List[str] = []
                    seen = set()

                    for raw_link in raw_candidates:
                        link = html.unescape(raw_link).strip()
                        if not link or link.startswith("data:"):
                            continue
                        if link.startswith("//"):
                            link = "https:" + link
                        elif not link.startswith(("http://", "https://")):
                            link = urllib.parse.urljoin(clean_url, link)

                        normalized_embed = cls._normalize_embed_url(link, clean_url)
                        if normalized_embed:
                            if normalized_embed not in seen:
                                seen.add(normalized_embed)
                                embed_candidates.append(normalized_embed)
                            continue
                        if link not in seen:
                            seen.add(link)
                            stream_candidates.append(link)

                    # Also scan <iframe> / <embed> players and JSON-LD embedUrls
                    for em in re.finditer(r'<(?:iframe|embed)[^>]+(?:src|data-src)=["\']([^"\']+)["\']', page_html, re.IGNORECASE):
                        norm = cls._normalize_embed_url(em.group(1), clean_url)
                        if norm and norm not in seen:
                            seen.add(norm)
                            embed_candidates.append(norm)
                    for je in jsonld_embeds:
                        norm = cls._normalize_embed_url(je, clean_url)
                        if norm and norm not in seen:
                            seen.add(norm)
                            embed_candidates.append(norm)

                    if not jsonld_track and og_type.startswith("music.") and page_title:
                        jsonld_track = {"title": page_title, "artist": ""}

                    return stream_candidates, embed_candidates, page_title, og_type, jsonld_track
            except Exception as e:
                logger.debug(f"HTML media extraction note: {e}")
            return [], [], "", "", None

        stream_candidates, embed_candidates, page_title, _, track_hint = await loop.run_in_executor(None, _fetch_page_media)

        for stream_url in stream_candidates[:4]:
            try:
                wav_path = await cls.extract_audio_from_stream(stream_url, start_time, duration)
                if wav_path and wav_path.exists() and wav_path.stat().st_size > 44:
                    return wav_path, {
                        "source_title": (track_hint or {}).get("title") or page_title or clean_url.split("/")[-1],
                        "source_artist": (track_hint or {}).get("artist") or None,
                        "webpage_url": clean_url,
                    }
            except Exception as e:
                logger.warning(f"Extracted HTML stream failed demux ({stream_url[:60]}): {e}")

        # Follow embedded players (YouTube/Vimeo/SoundCloud/Spotify/Bandcamp) once without infinite loops
        if allow_embed_recursion:
            for embed_url in embed_candidates[:2]:
                try:
                    logger.info(f"Following embedded media player on webpage: {embed_url}")
                    sub_wav, sub_info = await cls.extract_audio_from_url(
                        embed_url, start_time=start_time, duration=duration, _allow_html_embed=False
                    )
                    if sub_wav or (sub_info and sub_info.get("direct_result")):
                        return sub_wav, sub_info
                except Exception as e:
                    logger.debug(f"Embedded player extraction note ({embed_url}): {e}")

        # Explicit Schema.org MusicRecording or og:type="music.*" fallback
        if track_hint and track_hint.get("title"):
            return None, {
                "source_title": track_hint["title"],
                "source_artist": track_hint.get("artist") or None,
                "webpage_url": clean_url,
                "music_page_hint": True,
            }

        return None

    @staticmethod
    def extract_description_candidates(description: str) -> List[str]:
        """
        Extract prioritized song/artist candidate queries from video or webpage descriptions:
        1. Explicit labels ('Song:', 'Music:', 'Track:', 'BGM:', 'Audio:', 'OST:')
        2. Music-emoji tagged lines ('🎵 ...', '🎶 ...', '🎧 ...')
        3. Timestamp/chapter tracks ('0:15 - Track Name') and 'song by Artist - Track'
        4. Concise lines containing mix modifiers like '(Slowed)' or '(Sped up)'
        """
        if not description:
            return []

        tier1: List[str] = []
        tier2: List[str] = []
        tier3: List[str] = []

        label_re = re.compile(
            r'(?:^|\||\b)(?:song|track|music|audio|bgm|ost|soundtrack|background\s+music|now\s+playing|song\s+name)\s*[:\-–—]\s*([^\n\r|#]{2,90})',
            re.IGNORECASE,
        )
        emoji_re = re.compile(r'[🎵🎶🎧💿♪♫]\s*([^\n\r#]{2,90})')
        by_re = re.compile(r'\bsong\s+by\s+([^\n\r(#]{2,80})', re.IGNORECASE)
        chapter_re = re.compile(r'^\s*\d{1,2}:\d{2}(?::\d{2})?\s*[-–—:|]?\s*([^\n\r#]{2,80})', re.IGNORECASE)
        variant_re = re.compile(r'^([^\n\r#]{2,60})\s*\((?:slowed|ultra\s*slowed|super\s*slowed|sped\s*up|reverb|remix|official)[^)]*\)\s*$', re.IGNORECASE)

        for raw_line in description.splitlines():
            line = raw_line.strip()
            if not line or len(line) > 180 or "http://" in line.lower() or "https://" in line.lower():
                continue

            for m in label_re.finditer(line):
                cand = _clean_video_title(m.group(1), keep_separators=False)
                if 2 <= len(cand) <= 75:
                    tier1.append(cand)

            for m in emoji_re.finditer(line):
                cand = _clean_video_title(m.group(1), keep_separators=False)
                if 2 <= len(cand) <= 75:
                    tier1.append(cand)

            m_by = by_re.search(line)
            if m_by:
                cand = _clean_video_title(m_by.group(1), keep_separators=False)
                if 2 <= len(cand) <= 75:
                    tier2.append(cand)

            m_ch = chapter_re.match(line)
            if m_ch:
                cand = _clean_video_title(m_ch.group(1), keep_separators=False)
                if 2 <= len(cand) <= 75 and cand.lower() not in ("intro", "outro", "ending", "start", "tutorial"):
                    tier2.append(cand)

            m_var = variant_re.match(line)
            if m_var:
                cand = _clean_video_title(m_var.group(1), keep_separators=False)
                if 2 <= len(cand) <= 60:
                    tier2.append(cand)

            if " - " in line and line.count(" ") <= 10 and not line.startswith("#"):
                cand = _clean_video_title(line, keep_separators=False)
                if 3 <= len(cand) <= 70:
                    tier3.append(cand)

        seen = set()
        ordered: List[str] = []
        for c in tier1 + tier2 + tier3:
            key = c.lower()
            if key not in seen:
                seen.add(key)
                ordered.append(c)
        return ordered[:10]

    @staticmethod
    def extract_url_candidates(raw_url: str) -> List[str]:
        """
        Analyze URL query parameters and readable path slugs to extract song/artist names
        when present in links (ignoring opaque video IDs, hashes, and boilerplate route names).
        """
        if not raw_url:
            return []
        try:
            parsed = urllib.parse.urlparse(raw_url)
        except Exception:
            return []

        candidates: List[str] = []
        qs = urllib.parse.parse_qs(parsed.query)
        for key in ("title", "song", "track", "music", "name", "q", "query", "term"):
            for val in qs.get(key, []):
                cleaned = _clean_video_title(urllib.parse.unquote_plus(val), keep_separators=False)
                if 3 <= len(cleaned) <= 80:
                    candidates.append(cleaned)

        skip_words = {
            "watch", "shorts", "short", "reel", "reels", "video", "videos", "audio",
            "track", "tracks", "song", "songs", "album", "artist", "music", "embed",
            "post", "posts", "status", "clip", "clips", "live", "play", "player",
            "download", "share", "us", "en", "uk", "in", "v1", "v2", "api", "html",
        }
        opaque_id_re = re.compile(r'^(?:[a-zA-Z0-9_-]{11}|[0-9a-f]{16,}|\d+|i[a-zA-Z0-9_-]{8,})$')

        segments = [urllib.parse.unquote(seg) for seg in parsed.path.split("/") if seg]
        slug_parts: List[str] = []
        for seg in reversed(segments):
            stem = re.sub(r'\.(?:mp4|mp3|wav|m4a|webm|mov|html?|php|asp)$', '', seg, flags=re.IGNORECASE)
            if not stem or stem.lower() in skip_words or opaque_id_re.match(stem):
                continue
            words = [w for w in re.split(r'[-_+]+', stem) if w and not w.isdigit()]
            if len(words) >= 2 or (len(words) == 1 and len(words[0]) >= 4 and not re.search(r'\d', words[0])):
                phrase = " ".join(words).strip()
                if phrase.lower() not in skip_words and len(phrase) >= 3:
                    slug_parts.append(_clean_video_title(phrase, keep_separators=False))

        # Combine slug + preceding artist slug if URL looks like /artist/track-name
        if len(slug_parts) >= 2:
            candidates.append(f"{slug_parts[0]} {slug_parts[1]}".strip())
        candidates.extend(slug_parts)

        seen = set()
        out: List[str] = []
        for c in candidates:
            k = c.lower()
            if k not in seen and len(c) >= 3:
                seen.add(k)
                out.append(c)
        return out[:6]

    @classmethod
    async def ocr_image_file(cls, image_path: Path) -> str:
        """
        Read visible on-screen text from a video keyframe or thumbnail using Tesseract OCR
        (Linux/Docker/local) or built-in Windows.Media.Ocr on Windows.
        """
        if not image_path.exists():
            return ""

        tesseract_bin = shutil.which("tesseract")
        if tesseract_bin:
            try:
                code, stdout, _ = await cls._run_subprocess(
                    [tesseract_bin, str(image_path), "stdout", "--psm", "6"],
                    timeout=10,
                )
                if code == 0 and stdout:
                    return stdout.decode("utf-8", errors="replace").strip()
            except Exception as e:
                logger.debug(f"Tesseract OCR note: {e}")

        if os.name == "nt":
            abs_path = str(image_path.resolve()).replace("'", "''")
            ps_script = (
                "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
                "$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]; "
                "$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]; "
                "$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]; "
                "$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods()|Where-Object{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]; "
                "function Await($op,$t){$m=$asTask.MakeGenericMethod($t);$tk=$m.Invoke($null,@($op));$tk.Wait();$tk.Result}; "
                f"$f=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{abs_path}')) ([Windows.Storage.StorageFile]); "
                "$s=Await ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream]); "
                "$d=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder]); "
                "$b=Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap]); "
                "$e=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages(); "
                "if($e){$r=Await ($e.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult]); Write-Output $r.Text}; "
                "$s.Dispose()"
            )
            try:
                code, stdout, _ = await cls._run_subprocess(
                    ["powershell", "-NoProfile", "-Command", ps_script],
                    timeout=10,
                )
                if code == 0 and stdout:
                    return stdout.decode("utf-8", errors="replace").strip()
            except Exception as e:
                logger.debug(f"Windows OCR note: {e}")

        return ""

    @classmethod
    async def extract_video_text_candidates(
        cls,
        media_path: Optional[Path] = None,
        thumbnail_url: Optional[str] = None,
    ) -> List[str]:
        """Extract readable text lines from video keyframes (via FFmpeg) and/or thumbnail OCR."""
        temp_images: List[Path] = []
        raw_texts: List[str] = []
        ffmpeg_bin = FFMPEG_PATH or "ffmpeg"

        try:
            if media_path and media_path.exists():
                for sec in (2, 12):
                    frame_path = cls.generate_temp_path("jpg")
                    temp_images.append(frame_path)
                    try:
                        code, _, _ = await cls._run_subprocess(
                            [ffmpeg_bin, "-y", "-ss", str(sec), "-i", str(media_path), "-frames:v", "1", "-q:v", "2", str(frame_path)],
                            timeout=10,
                        )
                        if code == 0 and frame_path.exists() and frame_path.stat().st_size > 1000:
                            txt = await cls.ocr_image_file(frame_path)
                            if txt:
                                raw_texts.append(txt)
                    except Exception:
                        pass

            if not raw_texts and thumbnail_url and thumbnail_url.startswith(("http://", "https://")):
                try:
                    await cls.validate_public_url_async(thumbnail_url)
                    thumb_path = cls.generate_temp_path("jpg")
                    temp_images.append(thumb_path)
                    loop = asyncio.get_running_loop()

                    def _dl_thumb():
                        req = urllib.request.Request(thumbnail_url, headers=BROWSER_HEADERS)
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            thumb_path.write_bytes(resp.read(3 * 1024 * 1024))

                    await loop.run_in_executor(None, _dl_thumb)
                    if thumb_path.exists() and thumb_path.stat().st_size > 500:
                        txt = await cls.ocr_image_file(thumb_path)
                        if txt:
                            raw_texts.append(txt)
                except Exception as e:
                    logger.debug(f"Thumbnail OCR note: {e}")
        finally:
            for p in temp_images:
                cls.cleanup_file(p)

        candidates: List[str] = []
        seen = set()
        for block in raw_texts:
            for line in block.splitlines():
                cleaned = _clean_video_title(line, keep_separators=False)
                # Keep lines with >= 2 words or >= 4 alphanumeric characters that look like readable titles
                if len(re.findall(r'[A-Za-z0-9]{2,}', cleaned)) >= 1 and 3 <= len(cleaned) <= 65:
                    key = cleaned.lower()
                    if key not in seen:
                        seen.add(key)
                        candidates.append(cleaned)
        return candidates[:6]

    @classmethod
    async def create_acoustic_rescue_variants(cls, wav_path: Path) -> List[Tuple[str, Path]]:
        """
        Generate targeted FFmpeg signal variants to recover songs buried under dialogue
        or altered via Slowed+Reverb / Sped-Up edits when standard Shazam landmarks miss.
        """
        if not wav_path.exists():
            return []
        dur = cls.get_wav_duration(wav_path)
        if dur < 5.0:
            return []

        start_s = 0.0 if dur < 18.0 else round(dur * 0.25, 1)
        slice_dur = min(16.0, max(6.0, dur - start_s))
        ffmpeg_bin = FFMPEG_PATH or "ffmpeg"

        specs = [
            ("vocal_suppress", "pan=stereo|c0=c0-0.75*c1|c1=c1-0.75*c0,highpass=f=70,lowpass=f=11000,dynaudnorm"),
            ("speed_restore_slowed", "asetrate=44100*1.20,aresample=44100"),
            ("speed_restore_spedup", "asetrate=44100*0.84,aresample=44100"),
        ]

        variants: List[Tuple[str, Path]] = []
        for label, af_filter in specs:
            out_wav = cls.generate_temp_path("wav")
            cmd = [
                ffmpeg_bin, "-y",
                "-ss", str(start_s),
                "-i", str(wav_path),
                "-t", str(slice_dur),
                "-af", af_filter,
                "-acodec", "pcm_s16le",
                "-ar", "44100",
                "-ac", "2",
                str(out_wav),
            ]
            try:
                code, _, _ = await cls._run_subprocess(cmd, timeout=15)
                if code == 0 and out_wav.exists() and out_wav.stat().st_size > 44:
                    variants.append((label, out_wav))
                else:
                    cls.cleanup_file(out_wav)
            except Exception:
                cls.cleanup_file(out_wav)
        return variants

    @staticmethod
    def _extract_yt_info_dict(info: Dict[str, Any], clean_url: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Normalize yt-dlp info dictionary (handling playlists/entries)."""
        if "entries" in info and info["entries"]:
            valid_entries = [e for e in info["entries"] if e]
            if valid_entries:
                info = valid_entries[0]
        extracted_info = {
            "source_title": info.get("title"),
            "source_uploader": info.get("uploader") or info.get("channel"),
            "source_artist": info.get("artist"),
            "source_track": info.get("track"),
            "source_album": info.get("album"),
            "source_description": (info.get("description") or "")[:3000] if info.get("description") else None,
            "source_chapters": [
                c.get("title") for c in (info.get("chapters") or []) if isinstance(c, dict) and c.get("title")
            ][:15],
            "source_tags": (info.get("tags") or [])[:15],
            "source_duration": info.get("duration"),
            "source_thumbnail": info.get("thumbnail"),
            "webpage_url": info.get("webpage_url", clean_url),
        }
        return info, extracted_info

    @classmethod
    async def extract_audio_from_url(
        cls,
        url: str,
        start_time: int = 0,
        duration: int = 45,
        _allow_html_embed: bool = True,
    ) -> Tuple[Optional[Path], Dict[str, Any]]:
        """
        Extract an audio snippet from any website or social URL (YouTube, Shorts, TikTok, Instagram,
        Spotify, Apple Music, Deezer, SoundCloud, blogs/HTML5 pages, or direct MP4/MP3/HLS)
        using a resilient multi-tier pipeline with guaranteed intermediate cleanup and SSRF validation.
        """
        clean_url, is_direct, platform_hint = cls.normalize_video_url(url)
        await cls.validate_public_url_async(clean_url)
        logger.info(f"Normalized URL: {clean_url} (direct: {is_direct}, platform: {platform_hint})")

        # Tier 0: Direct Media URL (MP4, WEBM, MOV, MP3, HLS .m3u8, etc.)
        if is_direct:
            try:
                wav_path = await cls.extract_audio_from_stream(clean_url, start_time=start_time, duration=duration)
                extracted_info = {
                    "source_title": clean_url.split("/")[-1].split("?")[0],
                    "webpage_url": clean_url,
                }
                return wav_path, extracted_info
            except Exception as e:
                logger.warning(f"Direct stream extraction failed, falling back to yt-dlp: {e}")

        # Tier 0.5: Music Streaming Platform Links (Spotify, Apple Music, Deezer, Shazam)
        if platform_hint in ("spotify", "apple_music", "deezer", "shazam"):
            try:
                ms_res = await cls.resolve_music_service_url(clean_url, platform_hint)
                if ms_res:
                    if ms_res.get("wav_path"):
                        return ms_res["wav_path"], ms_res.get("source_info", {})
                    if ms_res.get("direct_result"):
                        return None, ms_res
            except Exception as e:
                logger.warning(f"Music service lookup fallback note ({platform_hint}): {e}")

        output_base = cls.generate_temp_path("snippet")
        outtmpl = str(output_base.parent / f"{output_base.stem}.%(ext)s")

        ydl_opts = {
            "format": "ba/b/bestaudio/best",
            "outtmpl": outtmpl,
            "ffmpeg_location": FFMPEG_PATH,
            "download_ranges": yt_dlp.utils.download_range_func(None, [(start_time, start_time + duration)]),
            "playlist_items": "1",
            "noplaylist": True,
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "wav",
            }],
            "postprocessor_args": ["-ar", "44100", "-ac", "2"],
            "extractor_args": {
                "youtube": {"player_client": ["ios", "mweb", "android", "web"]}
            },
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 20,
            "retries": 3,
        }

        try:
            import quickjs  # noqa: F401
            ydl_opts["js_runtimes"] = {"quickjs": {}}
        except ImportError:
            pass

        extracted_info: Dict[str, Any] = {}
        loop = asyncio.get_running_loop()
        download_err: Optional[Exception] = None
        returned_wav: Optional[Path] = None

        # Snapchat CDN uses .IRZXSOY video extensions that yt-dlp download=True rejects after delay;
        # skip directly to Tier 2 stream demux / Tier 2.4 HTML extraction.
        skip_tier1_download = platform_hint == "snapchat"

        try:
            # Tier 1: yt-dlp with range slicing
            if not skip_tier1_download:
                def _download_slice():
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        return ydl.extract_info(clean_url, download=True)

                try:
                    info = await loop.run_in_executor(None, _download_slice)
                    if info:
                        _, extracted_info = cls._extract_yt_info_dict(info, clean_url)
                except Exception as e:
                    download_err = e
                    logger.warning(f"Tier 1 yt-dlp slice download failed: {e}")

            expected_wav = output_base.parent / f"{output_base.stem}.wav"
            if expected_wav.exists() and expected_wav.stat().st_size > 44:
                returned_wav = expected_wav
                return returned_wav, extracted_info

            all_matches = [
                p for p in output_base.parent.glob(f"{output_base.stem}*")
                if p.is_file() and p.stat().st_size > 44 and not p.name.endswith((".part", ".ytdl"))
            ]
            wav_matches = [p for p in all_matches if p.suffix.lower() == ".wav"]
            if wav_matches:
                returned_wav = wav_matches[0]
                return returned_wav, extracted_info

            if all_matches:
                best_candidate = sorted(all_matches, key=lambda p: p.stat().st_size, reverse=True)[0]
                returned_wav = await cls.extract_audio_from_file(best_candidate, start_time, duration)
                return returned_wav, extracted_info
        finally:
            cls.cleanup_stem_files(output_base.stem, keep=returned_wav)

        # Tier 2: Stream Demux Fallback (resolve direct stream URL without full download)
        logger.info("Attempting Tier 2 direct stream demux fallback...")

        def _extract_stream_info():
            info_opts = dict(ydl_opts)
            info_opts.pop("download_ranges", None)
            info_opts.pop("postprocessors", None)
            with yt_dlp.YoutubeDL(info_opts) as ydl:
                return ydl.extract_info(clean_url, download=False)

        try:
            info = await loop.run_in_executor(None, _extract_stream_info)
            if info:
                info, extracted_info = cls._extract_yt_info_dict(info, clean_url)

                stream_url = info.get("url")
                stream_headers = info.get("http_headers")
                if not stream_url and "requested_formats" in info:
                    for fmt in info["requested_formats"]:
                        if fmt.get("acodec") != "none" and fmt.get("url"):
                            stream_url = fmt.get("url")
                            stream_headers = fmt.get("http_headers")
                            break
                if not stream_url and "formats" in info:
                    audio_formats = [f for f in info["formats"] if f.get("acodec") != "none" and f.get("url")]
                    target = audio_formats[-1] if audio_formats else (info["formats"][-1] if info["formats"] else None)
                    if target:
                        stream_url = target.get("url")
                        stream_headers = target.get("http_headers")

                if stream_url:
                    stream_wav = await cls.extract_audio_from_stream(
                        stream_url, start_time, duration, headers=stream_headers
                    )
                    if stream_wav.exists() and stream_wav.stat().st_size > 44:
                        logger.info(f"Tier 2 stream demux succeeded: {stream_wav}")
                        return stream_wav, extracted_info
        except Exception as e:
            logger.warning(f"Tier 2 stream demux failed: {e}")

        # Tier 2.4: Universal Website HTML5, JSON-LD, OpenGraph & Embedded Player Extraction
        if _allow_html_embed:
            try:
                logger.info("Attempting Tier 2.4 universal website media extraction fallback...")
                html_res = await cls.extract_media_from_html_page(
                    clean_url, start_time, duration, allow_embed_recursion=True
                )
                if html_res:
                    wav_out, info_out = html_res
                    if wav_out or (info_out and info_out.get("direct_result")) or (info_out and info_out.get("music_page_hint")):
                        logger.info(f"Tier 2.4 website extraction succeeded for: {clean_url}")
                        return wav_out, info_out
            except Exception as e:
                logger.debug(f"Tier 2.4 HTML detector note: {e}")

        # Tier 2.5: Resilient YouTube Metadata & Preview Fallback
        if platform_hint == "youtube":
            logger.info("Attempting Tier 2.5 YouTube metadata & preview fallback...")
            try:
                fallback_res = await cls.resolve_youtube_fallback(clean_url)
                if fallback_res:
                    if fallback_res.get("wav_path"):
                        return fallback_res["wav_path"], fallback_res.get("source_info", {})
                    if fallback_res.get("direct_result"):
                        return None, fallback_res
            except Exception as e:
                logger.warning(f"Tier 2.5 YouTube fallback encountered: {e}")

        # Tier 3: Translate technical errors into actionable user guidance
        err_str = str(download_err).lower() if download_err else ""
        if any(w in err_str for w in ("bot", "sign in", "confirm you", "cookies")):
            raise RuntimeError(
                "YouTube has restricted direct cloud extraction for this link. "
                "Tip: Upload the video file directly into the 'Upload File' tab, or play the video and use 'Live Ambient Mic'!"
            )
        if any(w in err_str for w in ("login", "private", "require", "unauthorized")) or platform_hint == "instagram":
            raise RuntimeError(
                "This video is private, restricted, or requires login. "
                "Tip: Save the clip to your device and drop it into the 'Upload File' tab!"
            )
        if any(w in err_str for w in ("geo", "country", "not available in your location")):
            raise RuntimeError(
                "This media stream is geo-restricted in the server region. "
                "Tip: Play the song on your device and tap 'Live Ambient Mic' to identify it in seconds!"
            )
        if platform_hint == "tiktok":
            raise RuntimeError(
                "TikTok restricted direct link streaming for this clip. "
                "Tip: Save the clip to your device and drop it into the 'Upload File' tab!"
            )
        if platform_hint == "vimeo":
            raise RuntimeError(
                "This Vimeo video is password-protected or restricted. "
                "Please upload the video file directly into the 'Upload File' tab."
            )

        err_detail = str(download_err) if download_err else "Audio extraction could not be completed from this URL."
        clean_detail = re.sub(r'https?://[^\s]+', '', err_detail).strip()
        clean_detail = re.sub(r'ERROR:\s*\[[^\]]+\]\s*', '', clean_detail).strip()
        raise RuntimeError(f"Could not extract audio from link: {clean_detail or err_detail}")
