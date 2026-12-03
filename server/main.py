
import hashlib
import re
import secrets
from datetime import date
from pathlib import Path

from fastapi import (
    FastAPI,
    HTTPException,
    Query,
    UploadFile,
    File,
    Form,
    Header,
)
from fastapi.responses import FileResponse

from server.config import (
    APP_NAME,
    API_VERSION,
    ANDROID_DIR,
    WINDOWS_DIR,
    ADMIN_TOKEN,
    MAX_UPLOAD_SIZE,
)
from server.database import load_catalog, save_catalog
from server.models import UpdateResponse


app = FastAPI(
    title=f"{APP_NAME} Updates",
    description="Servidor oficial de atualizações do ApostolicSync",
    version=API_VERSION,
)

PLATFORMS = {
    "android": ANDROID_DIR,
    "windows": WINDOWS_DIR,
}

ALLOWED_EXTENSIONS = {
    "android": ".apk",
    "windows": ".exe",
}

WEBSITE_DIR = Path(__file__).resolve().parent.parent / "website"


def version_to_tuple(version):
    if not isinstance(version, str):
        raise ValueError("Versão inválida")

    if not re.fullmatch(r"\d+(\.\d+)*", version):
        raise ValueError("Versão inválida")

    return tuple(int(part) for part in version.split("."))


def compare_versions(first, second):
    a = version_to_tuple(first)
    b = version_to_tuple(second)

    size = max(len(a), len(b))
    a = a + (0,) * (size - len(a))
    b = b + (0,) * (size - len(b))

    return (a > b) - (a < b)


def calculate_sha256(file_path):
    digest = hashlib.sha256()

    with open(file_path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def verify_admin(token):
    if not ADMIN_TOKEN:
        raise HTTPException(
            status_code=503,
            detail="Token administrativo não configurado no servidor",
        )

    if not token or not secrets.compare_digest(token, ADMIN_TOKEN):
        raise HTTPException(
            status_code=401,
            detail="Token administrativo inválido",
        )


def validate_filename(filename, platform):
    if (
        not isinstance(filename, str)
        or not filename
        or Path(filename).name != filename
    ):
        raise HTTPException(400, "Nome de arquivo inválido")

    if Path(filename).suffix.lower() != ALLOWED_EXTENSIONS[platform]:
        raise HTTPException(
            400,
            f"Arquivo deve possuir extensão {ALLOWED_EXTENSIONS[platform]}",
        )


def get_release(platform, version=None):
    catalog = load_catalog()
    releases = catalog.get(platform, [])

    if not releases:
        raise HTTPException(404, "Nenhuma versão publicada")

    if version is not None:
        for release in releases:
            if release.get("version") == version:
                return release

        raise HTTPException(404, "Versão não encontrada")

    return max(
        releases,
        key=lambda item: version_to_tuple(item["version"]),
    )


def validate_release_file(platform, release):
    filename = release.get("filename")
    validate_filename(filename, platform)

    file_path = PLATFORMS[platform] / filename

    if not file_path.is_file():
        raise HTTPException(404, "Arquivo de atualização não encontrado")

    return file_path


@app.get("/")
def home():
    return {
        "app": APP_NAME,
        "service": "Updates API",
        "version": API_VERSION,
        "status": "online",
    }


@app.get("/admin", include_in_schema=False)
def admin_panel():
    page = WEBSITE_DIR / "admin.html"

    if not page.is_file():
        raise HTTPException(404, "Painel administrativo não encontrado")

    return FileResponse(page, media_type="text/html")
@app.post("/api/admin/verify")
def verify_admin_access(
    x_admin_token: str = Header(None),
):
    verify_admin(x_admin_token)

    return {
        "authenticated": True,
        "message": "Acesso autorizado",
    }


@app.get("/downloads", include_in_schema=False)
def downloads_page():
    page = WEBSITE_DIR / "downloads.html"

    if not page.is_file():
        raise HTTPException(
            status_code=404,
            detail="Página de downloads não encontrada",
        )

    return FileResponse(page, media_type="text/html")


@app.get("/api/updates/{platform}", response_model=UpdateResponse)
def check_update(
    platform: str,
    current_version: str = Query(...),
):
    platform = platform.lower()

    if platform not in PLATFORMS:
        raise HTTPException(400, "Plataforma não suportada")

    try:
        version_to_tuple(current_version)
    except ValueError:
        raise HTTPException(400, "Versão instalada inválida")

    release = get_release(platform)
    file_path = validate_release_file(platform, release)

    latest_version = release["version"]
    update_available = compare_versions(
        latest_version,
        current_version,
    ) > 0

    sha256 = release.get("sha256") or calculate_sha256(file_path)

    response_release = {
        "platform": platform,
        "version": latest_version,
        "version_code": release["version_code"],
        "release_date": release["release_date"],
        "description": release["description"],
        "filename": release["filename"],
        "download_url": f"/api/download/{platform}/{latest_version}",
        "sha256": sha256,
        "mandatory": release.get("mandatory", False),
    }

    return {
        "app": APP_NAME,
        "platform": platform,
        "current_version": current_version,
        "latest_version": latest_version,
        "update_available": update_available,
        "release": response_release,
    }


@app.get("/api/releases")
def list_releases():
    catalog = load_catalog()

    return {
        "android": catalog["android"],
        "windows": catalog["windows"],
    }


@app.get("/api/download/{platform}")
@app.get("/api/download/{platform}/{version}")
def download_update(platform: str, version: str = None):
    platform = platform.lower()

    if platform not in PLATFORMS:
        raise HTTPException(400, "Plataforma não suportada")

    release = get_release(platform, version)
    file_path = validate_release_file(platform, release)

    media_type = (
        "application/vnd.android.package-archive"
        if platform == "android"
        else "application/octet-stream"
    )

    return FileResponse(
        path=file_path,
        filename=release["filename"],
        media_type=media_type,
    )


@app.post("/api/admin/releases/{platform}")
async def publish_release(
    platform: str,
    version: str = Form(...),
    version_code: int = Form(...),
    release_date: str = Form(...),
    description: str = Form(...),
    mandatory: bool = Form(False),
    file: UploadFile = File(...),
    x_admin_token: str = Header(None),
):
    verify_admin(x_admin_token)

    platform = platform.lower()

    if platform not in PLATFORMS:
        raise HTTPException(400, "Plataforma não suportada")

    try:
        version_to_tuple(version)
    except ValueError:
        raise HTTPException(400, "Formato de versão inválido")

    if version_code < 1:
        raise HTTPException(400, "Código da versão inválido")

    try:
        date.fromisoformat(release_date)
    except ValueError:
        raise HTTPException(
            400,
            "Data deve estar no formato YYYY-MM-DD",
        )

    if not description.strip():
        raise HTTPException(400, "Descrição obrigatória")

    extension = ALLOWED_EXTENSIONS[platform]

    if Path(file.filename or "").suffix.lower() != extension:
        raise HTTPException(
            400,
            f"Envie um arquivo {extension}",
        )

    catalog = load_catalog()
    releases = catalog[platform]

    if any(item.get("version") == version for item in releases):
        raise HTTPException(
            409,
            "Esta versão já foi publicada",
        )

    if releases:
        latest = max(
            releases,
            key=lambda item: version_to_tuple(item["version"]),
        )

        if compare_versions(version, latest["version"]) <= 0:
            raise HTTPException(
                400,
                "A nova versão deve ser superior à versão publicada",
            )

        if version_code <= int(latest["version_code"]):
            raise HTTPException(
                400,
                "O código da versão deve ser superior ao anterior",
            )

    filename = f"apostolicsync-{platform}-v{version}{extension}"
    destination = PLATFORMS[platform] / filename
    temporary = destination.with_name(destination.name + ".part")

    if destination.exists():
        raise HTTPException(
            409,
            "O arquivo desta versão já existe",
        )

    digest = hashlib.sha256()
    total_size = 0

    try:
        with open(temporary, "wb") as output:
            while True:
                chunk = await file.read(1024 * 1024)

                if not chunk:
                    break

                total_size += len(chunk)

                if total_size > MAX_UPLOAD_SIZE:
                    raise HTTPException(
                        413,
                        "Arquivo ultrapassa o limite de 1 GB",
                    )

                digest.update(chunk)
                output.write(chunk)

        if total_size == 0:
            raise HTTPException(400, "Arquivo vazio")

        sha256 = digest.hexdigest()
        temporary.replace(destination)

        new_release = {
            "platform": platform,
            "version": version,
            "version_code": version_code,
            "release_date": release_date,
            "description": description.strip(),
            "filename": filename,
            "sha256": sha256,
            "size_bytes": total_size,
            "mandatory": mandatory,
        }

        releases.append(new_release)

        try:
            save_catalog(catalog)
        except Exception:
            destination.unlink(missing_ok=True)
            raise

        return {
            "status": "published",
            "platform": platform,
            "version": version,
            "filename": filename,
            "sha256": sha256,
            "size_bytes": total_size,
        }

    except HTTPException:
        if temporary.exists():
            temporary.unlink()
        raise

    except Exception:
        if temporary.exists():
            temporary.unlink()
        raise HTTPException(
            500,
            "Falha ao publicar a atualização",
        )

    finally:
        await file.close()
