
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

RELEASES_DIR = BASE_DIR / "releases"
ANDROID_DIR = RELEASES_DIR / "android"
WINDOWS_DIR = RELEASES_DIR / "windows"

CATALOG_FILE = RELEASES_DIR / "catalog.json"

APP_NAME = "ApostolicSync"
API_VERSION = "1.1.0"

# Token administrativo configurado no ambiente do servidor.
ADMIN_USERNAME = os.getenv("APOSTOLICSYNC_ADMIN_USERNAME")
ADMIN_PASSWORD_HASH = os.getenv("APOSTOLICSYNC_ADMIN_PASSWORD_HASH")
SESSION_SECRET = os.getenv("APOSTOLICSYNC_SESSION_SECRET")
MAX_UPLOAD_SIZE = 1024 * 1024 * 1024  # 1 GB

ANDROID_DIR.mkdir(parents=True, exist_ok=True)
WINDOWS_DIR.mkdir(parents=True, exist_ok=True)
