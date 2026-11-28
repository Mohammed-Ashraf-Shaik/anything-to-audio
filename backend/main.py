import os
import re
import time
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.config import (
    APP_VERSION,
    FRONTEND_DIR,
    TEMP_DIR,
    MAX_FILE_SIZE_BYTES,
    MAX_MIC_SIZE_BYTES,
    ALLOWED_EXTENSIONS,
    FFMPEG_PATH,
    FFPROBE_PATH,
)
from backend.media_processor import MediaProcessor
from backend.recognizer import SongRecognizer

logger = logging.getLogger("SonicAM.Server")
START_TIME = time.time()


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Run temp-directory hygiene on startup."""
    MediaProcessor.cleanup_stale_temp_files()
    yield


app = FastAPI(
    title="SonicAM - Advanced Audio & Music Recognition Engine",
    description="Detect and extract song names, artist details, album art, lyrics, and streaming links from links, videos, audio, and live microphone.",
    version=APP_VERSION,
    lifespan=lifespan,
)

# Enable CORS for cross-origin integration (Web, Vercel, HF Spaces, Android APK WebView)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

recognizer = SongRecognizer()


class UrlRecognizeRequest(BaseModel):
    url: str


def _infer_mic_extension(audio_blob: UploadFile) -> str:
    """Determine an accurate container extension for microphone uploads."""
    fname = (audio_blob.filename or "").lower()
    if "." in fname:
        ext = fname.rsplit(".", 1)[-1]
        if ext in ALLOWED_EXTENSIONS:
            return ext
    ctype = (audio_blob.content_type or "").lower()
    if "mp4" in ctype or "m4a" in ctype:
        return "mp4"
    if "aac" in ctype:
        return "aac"
    if "ogg" in ctype:
        return "ogg"
    if "wav" in ctype:
        return "wav"
    return "webm"


@app.get("/api/health")
async def health_check():
    """System health check and diagnostic telemetry endpoint."""
    temp_files = 0
    if TEMP_DIR.exists():
        temp_files = sum(1 for p in TEMP_DIR.iterdir() if p.is_file())
    return {
        "status": "healthy",
        "version": APP_VERSION,
        "service": "SonicAM Recognition Engine",
        "ffmpeg_configured": FFMPEG_PATH is not None,
        "ffprobe_configured": FFPROBE_PATH is not None,
        "ffmpeg_path": FFMPEG_PATH,
        "temp_directory": str(TEMP_DIR),
        "active_temp_files": temp_files,
        "max_file_size_mb": MAX_FILE_SIZE_BYTES // (1024 * 1024),
        "uptime_seconds": round(time.time() - START_TIME, 1),
        "allowed_formats": sorted(ALLOWED_EXTENSIONS),
    }


@app.post("/api/recognize/url")
async def recognize_url(payload: UrlRecognizeRequest):
    """
    Extract audio from any web or social URL (YouTube, TikTok, Instagram, Twitter, SoundCloud, etc.)
    and identify the song. Direct song title queries resolve from global catalog without hitting yt-dlp.
    """
    raw_input = payload.url.strip()
    if not raw_input:
        raise HTTPException(status_code=400, detail="Input cannot be empty.")

    # 1. Distinguish explicit URL / domain input from direct song-title search queries
    url = raw_input
    match = re.search(r'https?://[^\s<>"\'\]]+', raw_input)
    if match:
        url = match.group(0).rstrip(".,;:")
    elif re.match(r'^(?:www\.|(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}(?:/.*)?$)', raw_input):
        url = f"https://{raw_input}"
    else:
        logger.info(f"Direct song title/query received: {raw_input}")
        resolved = await recognizer.resolve_song_from_metadata({"source_title": raw_input})
        if resolved and resolved.get("matched"):
            return resolved
        return recognizer._build_not_found_response({"query": raw_input})

    # Enforce SSRF & scheme policy early
    try:
        await MediaProcessor.validate_public_url_async(url)
    except ValueError as sec_err:
        raise HTTPException(status_code=400, detail=str(sec_err))

    logger.info(f"Received URL recognition request: {url}")
    wav_path = None
    try:
        # Single-pass 45s audio extraction so SongRecognizer can probe intro + chorus windows without re-downloading
        wav_path, source_info = await MediaProcessor.extract_audio_from_url(url, start_time=0, duration=45)
        if wav_path is None and source_info and source_info.get("direct_result"):
            return source_info["resolved_song"]

        result = await recognizer.recognize_audio_file(
            wav_path,
            source_info=source_info,
            allow_metadata_fallback=True,
        )
        if result.get("matched"):
            logger.info(
                f"Matched URL track: {result.get('song', {}).get('title')} "
                f"({result.get('match_source', 'unknown')})"
            )
            return result

        # If acoustic + metadata resolution failed, attempt YouTube Content ID / oEmbed fallback if applicable
        if "youtube.com" in url.lower() or "youtu.be" in url.lower():
            fallback_res = await MediaProcessor.resolve_youtube_fallback(url)
            if fallback_res:
                if fallback_res.get("wav_path"):
                    try:
                        prev_res = await recognizer.recognize_audio_file(
                            fallback_res["wav_path"],
                            source_info=fallback_res.get("source_info"),
                            allow_metadata_fallback=True,
                        )
                        if prev_res.get("matched"):
                            return prev_res
                    finally:
                        MediaProcessor.cleanup_file(fallback_res["wav_path"])
                if fallback_res.get("direct_result") and fallback_res.get("resolved_song", {}).get("matched"):
                    return fallback_res["resolved_song"]

        return result
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        logger.warning(f"Media extraction note for URL {url}: {e}")
        if "youtube.com" in url.lower() or "youtu.be" in url.lower():
            try:
                fallback_res = await MediaProcessor.resolve_youtube_fallback(url)
                if fallback_res:
                    if fallback_res.get("wav_path"):
                        try:
                            prev_res = await recognizer.recognize_audio_file(
                                fallback_res["wav_path"],
                                source_info=fallback_res.get("source_info"),
                                allow_metadata_fallback=True,
                            )
                            if prev_res.get("matched"):
                                return prev_res
                        finally:
                            MediaProcessor.cleanup_file(fallback_res["wav_path"])
                    if fallback_res.get("direct_result") and fallback_res.get("resolved_song", {}).get("matched"):
                        return fallback_res["resolved_song"]
            except Exception as fb_err:
                logger.debug(f"Emergency YouTube resolution note: {fb_err}")
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        logger.error(f"Error processing URL {url}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if wav_path:
            MediaProcessor.cleanup_file(wav_path)


@app.post("/api/recognize/file")
async def recognize_file(file: UploadFile = File(...)):
    """
    Extract audio from an uploaded video or audio file (MP4, MKV, MOV, WEBM, MP3, WAV, FLAC, M4A, etc.)
    and identify the song purely via acoustic landmark fingerprinting (zero filename guessing).
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided.")

    filename_lower = file.filename.lower()
    ext = filename_lower.rsplit(".", 1)[-1] if "." in filename_lower else ""

    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format '.{ext}'. Supported formats: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    logger.info(f"Received file upload: {file.filename} (detected extension: {ext})")

    temp_upload = MediaProcessor.generate_temp_path(ext)
    extracted_wav = None

    try:
        file_size = 0
        with open(temp_upload, "wb") as buffer:
            while chunk := await file.read(1024 * 1024):
                file_size += len(chunk)
                if file_size > MAX_FILE_SIZE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds maximum allowed size of {MAX_FILE_SIZE_BYTES // (1024 * 1024)}MB.",
                    )
                buffer.write(chunk)

        if file_size < 256:
            raise ValueError("Uploaded file is empty or too small to contain valid audio.")

        logger.info(f"Uploaded file saved to {temp_upload} ({file_size} bytes)")

        embedded_meta = await MediaProcessor.probe_media_metadata(temp_upload)
        extracted_wav = await MediaProcessor.extract_audio_from_file(temp_upload, start_time=0, duration=45)

        source_info = {
            "filename": file.filename,
            "file_size": file_size,
            "extension": ext,
            **{k: v for k, v in embedded_meta.items() if v is not None},
        }

        # Strict acoustic matching: do not fabricate a match from arbitrary filenames
        result = await recognizer.recognize_audio_file(
            extracted_wav,
            source_info=source_info,
            allow_metadata_fallback=False,
        )

        # If acoustic fingerprinting missed on a video upload, read on-screen video text via OCR as fallback
        video_exts = {"mp4", "mkv", "mov", "avi", "webm", "flv", "wmv", "m4v", "3gp", "ts"}
        if not result.get("matched") and ext in video_exts:
            ocr_texts = await MediaProcessor.extract_video_text_candidates(media_path=temp_upload)
            if ocr_texts:
                source_info["ocr_texts"] = ocr_texts
                ocr_resolved = await recognizer.resolve_song_from_metadata(
                    {"ocr_texts": ocr_texts},
                    allow_filename_guess=False,
                )
                if ocr_resolved and ocr_resolved.get("matched"):
                    return ocr_resolved
                return recognizer._build_not_found_response(source_info)

        return result

    except HTTPException:
        raise
    except ValueError as e:
        logger.warning(f"Validation issue processing file {file.filename}: {e}")
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        logger.error(f"Error processing uploaded file {file.filename}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        MediaProcessor.cleanup_file(temp_upload)
        if extracted_wav:
            MediaProcessor.cleanup_file(extracted_wav)


@app.post("/api/recognize/mic")
async def recognize_microphone(audio_blob: UploadFile = File(...)):
    """
    Identify song from ambient microphone recording captured in browser/mobile.
    """
    logger.info(f"Received live microphone audio capture (type={audio_blob.content_type}, name={audio_blob.filename}).")
    ext = _infer_mic_extension(audio_blob)
    temp_recording = MediaProcessor.generate_temp_path(ext)
    extracted_wav = None

    try:
        file_size = 0
        with open(temp_recording, "wb") as buffer:
            while chunk := await audio_blob.read(512 * 1024):
                file_size += len(chunk)
                if file_size > MAX_MIC_SIZE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="Microphone recording exceeds maximum allowed size.",
                    )
                buffer.write(chunk)

        if file_size < 256:
            raise ValueError("Microphone recording is too short or empty. Please capture at least 2-3 seconds of audio.")

        extracted_wav = await MediaProcessor.extract_audio_from_file(temp_recording, start_time=0, duration=30)

        result = await recognizer.recognize_audio_file(
            extracted_wav,
            source_info={"source": "Live Ambient Microphone", "format": ext},
            allow_metadata_fallback=False,
        )
        return result
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        logger.error(f"Error processing microphone audio: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        MediaProcessor.cleanup_file(temp_recording)
        if extracted_wav:
            MediaProcessor.cleanup_file(extracted_wav)


# Mount frontend static assets
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("backend.main:app", host="0.0.0.0", port=port, reload=False)
