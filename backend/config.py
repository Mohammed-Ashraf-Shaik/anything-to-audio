import os
import sys
import shutil
import logging
import tempfile
from pathlib import Path

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("SonicAM.Config")

APP_VERSION = "1.2.5"

# Base directories
BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

# Use writable /tmp directory on Vercel, Hugging Face Spaces, and serverless platforms
if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or os.environ.get("SPACE_ID"):
    TEMP_DIR = Path(tempfile.gettempdir()) / "sonic_temp"
else:
    TEMP_DIR = BASE_DIR / "temp_media"

try:
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
except Exception:
    TEMP_DIR = Path(tempfile.gettempdir())


def _discover_binary(name: str) -> str | None:
    """Locate an executable binary across the virtualenv, imageio-ffmpeg, and system PATH."""
    exe_name = f"{name}.exe" if os.name == "nt" else name
    venv_bin = Path(sys.executable).parent / exe_name
    if venv_bin.exists():
        return str(venv_bin)

    if name == "ffmpeg":
        try:
            import imageio_ffmpeg
            img_ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            if os.path.exists(img_ffmpeg):
                if os.name != "nt":
                    try:
                        os.chmod(img_ffmpeg, 0o755)
                    except Exception:
                        pass
                return img_ffmpeg
        except Exception as e:
            logger.warning(f"imageio_ffmpeg failed: {e}")

    return shutil.which(name)


def _ensure_standard_binary_alias(binary_path: str | None, name: str) -> str | None:
    """
    Create a standard-named symlink or copy ('ffmpeg' / 'ffmpeg.exe') when bundled binaries
    have platform-suffixed filenames (e.g. imageio_ffmpeg).
    """
    if not binary_path:
        return None
    bin_file = Path(binary_path)
    expected_name = f"{name}.exe" if os.name == "nt" else name
    if bin_file.name.lower() == expected_name:
        return binary_path

    try:
        alias_dir = Path(tempfile.gettempdir()) / "sonic_bin"
        alias_dir.mkdir(parents=True, exist_ok=True)
        standard_binary = alias_dir / expected_name
        if not standard_binary.exists() or standard_binary.stat().st_size == 0:
            try:
                if standard_binary.exists():
                    standard_binary.unlink(missing_ok=True)
                os.symlink(binary_path, standard_binary)
            except Exception:
                shutil.copy2(binary_path, standard_binary)
        if os.name != "nt":
            try:
                os.chmod(standard_binary, 0o755)
            except Exception:
                pass
        if standard_binary.exists():
            logger.info(f"Created standard {name} executable alias at: {standard_binary}")
            return str(standard_binary)
    except Exception as e:
        logger.warning(f"Could not create {name} alias: {e}")
    return binary_path


FFMPEG_PATH = _ensure_standard_binary_alias(_discover_binary("ffmpeg"), "ffmpeg")
FFPROBE_PATH = _ensure_standard_binary_alias(_discover_binary("ffprobe"), "ffprobe")

if FFMPEG_PATH:
    ffmpeg_dir = str(Path(FFMPEG_PATH).parent)
    current_path = os.environ.get("PATH", "")
    if ffmpeg_dir not in current_path.split(os.pathsep):
        os.environ["PATH"] = ffmpeg_dir + os.pathsep + current_path
    logger.info(f"FFmpeg located and active: {FFMPEG_PATH}")

    # Configure pydub after PATH includes FFmpeg to avoid spurious lookup warnings
    try:
        from pydub import AudioSegment
        AudioSegment.converter = FFMPEG_PATH
        AudioSegment.ffmpeg = FFMPEG_PATH
        if FFPROBE_PATH:
            AudioSegment.ffprobe = FFPROBE_PATH
    except ImportError:
        pass
else:
    logger.warning("FFmpeg executable could not be resolved automatically!")

# Constraints & Hygiene
MAX_FILE_SIZE_BYTES = 100 * 1024 * 1024  # 100 MB max upload
MAX_MIC_SIZE_BYTES = 25 * 1024 * 1024    # 25 MB max live mic recording
TEMP_MAX_AGE_SECONDS = 1800              # Clean stale temp artifacts older than 30 minutes
FFMPEG_TIMEOUT_SECONDS = 45
SHAZAM_TIMEOUT_SECONDS = 20

ALLOWED_EXTENSIONS = {
    # Video
    "mp4", "mkv", "mov", "avi", "webm", "flv", "wmv", "3gp", "m4v", "ts", "m2ts", "mts", "3g2", "ogv", "f4v",
    # Audio
    "mp3", "wav", "m4a", "flac", "aac", "ogg", "wma", "opus", "aiff", "aif", "caf", "amr", "alac"
}
