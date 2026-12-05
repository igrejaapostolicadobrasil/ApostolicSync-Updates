import hashlib
import re
import uuid
from pydantic import BaseModel
from datetime import date
from pathlib import Path

from fastapi import (
    FastAPI,
    HTTPException,
    Query,
    UploadFile,
    File,
    Form,
    Depends,
    Response,
)
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware

from server.config import (
    APP_NAME,
    API_VERSION,
    ANDROID_DIR,
    WINDOWS_DIR,
    MAX_UPLOAD_SIZE,
)
from server.github_releases import (
    GitHubReleaseError,
    list_releases as list_github_releases,
    publish_release as publish_github_release,
    replace_release_asset as replace_github_release_asset,
    delete_release_version as delete_github_release_version,
)
from server.auth import (
    COOKIE_NAME,
    create_session,
    require_admin,
    session_cookie_options,
    verify_password,
)
from server.models import UpdateResponse


app = FastAPI(
    title=f"{APP_NAME} Updates",
    description="Servidor oficial de atualizações do ApostolicSync",
    version=API_VERSION,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://igrejaapostolicadobrasil.github.io"],
    allow_methods=["GET", "HEAD"],
    allow_headers=[],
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


@app.get("/assets/rounded-apostolicsync-icon.png", include_in_schema=False)
def apostolicsync_logo_rounded():
    logo = WEBSITE_DIR / "assets" / "rounded-apostolicsync-icon.png"
    if not logo.is_file():
        raise HTTPException(404, "Logo não encontrada")
    return FileResponse(logo, media_type="image/png")


@app.get("/assets/apostolicsync_icon.jpg", include_in_schema=False)
def apostolicsync_logo():
    logo = WEBSITE_DIR / "assets" / "apostolicsync_icon.jpg"
    if not logo.is_file():
        raise HTTPException(404, "Logo não encontrada")
    return FileResponse(logo, media_type="image/jpeg")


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


class AdminLogin(BaseModel):
    username: str
    password: str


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


async def get_release(platform, version=None):
    try:
        releases = await list_github_releases()
    except GitHubReleaseError as error:
        raise HTTPException(502, str(error))

    releases = [
        item for item in releases
        if item.get("platform") == platform
    ]

    if not releases:
        raise HTTPException(404, "Nenhuma versão publicada")

    if version is not None:
        for release in releases:
            if release.get("version") == version:
                return release

        raise HTTPException(404, "Versão não encontrada")

    try:
        return max(
            releases,
            key=lambda item: version_to_tuple(item["version"]),
        )
    except (KeyError, ValueError, TypeError):
        raise HTTPException(502, "Metadados de versão inválidos")


@app.get("/")
def home():
    page = WEBSITE_DIR / "index.html"
    if not page.is_file():
        raise HTTPException(404, "Página inicial não encontrada")
    return FileResponse(page, media_type="text/html")


@app.get("/admin", include_in_schema=False)
def admin_panel():
    page = WEBSITE_DIR / "admin.html"
    if not page.is_file():
        raise HTTPException(404, "Painel administrativo não encontrado")
    return FileResponse(page, media_type="text/html")


@app.post("/api/admin/login")
def admin_login(data: AdminLogin, response: Response):
    from server.config import ADMIN_USERNAME, ADMIN_PASSWORD_HASH

    if not ADMIN_USERNAME or not ADMIN_PASSWORD_HASH:
        raise HTTPException(
            status_code=503,
            detail="Credenciais administrativas não configuradas.",
        )

    if data.username != ADMIN_USERNAME or not verify_password(
        data.password,
        ADMIN_PASSWORD_HASH,
    ):
        raise HTTPException(
            status_code=401,
            detail="Usuário ou senha incorretos.",
        )

    session = create_session(data.username)
    response.set_cookie(value=session, **session_cookie_options())
    return {"authenticated": True}


@app.get("/api/admin/session")
def admin_session(_: bool = Depends(require_admin)):
    return {"authenticated": True}


@app.post("/api/admin/logout")
def admin_logout(response: Response):
    options = session_cookie_options()
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        secure=options["secure"],
        httponly=True,
        samesite="strict",
    )
    return {"authenticated": False}


@app.get("/downloads.html", include_in_schema=False)
@app.get("/downloads", include_in_schema=False)
def downloads_page():
    page = WEBSITE_DIR / "downloads.html"
    if not page.is_file():
        raise HTTPException(
            status_code=404,
            detail="Página de downloads não encontrada",
        )
    return FileResponse(page, media_type="text/html")


@app.get("/help", include_in_schema=False)
@app.get("/help.html", include_in_schema=False)
def help_page():
    page = WEBSITE_DIR / "help.html"
    if not page.is_file():
        raise HTTPException(404, "Central de ajuda não encontrada")
    return FileResponse(page, media_type="text/html")


@app.get("/api/updates/{platform}", response_model=UpdateResponse)
async def check_update(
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

    release = await get_release(platform)
    latest_version = release["version"]
    update_available = compare_versions(
        latest_version,
        current_version,
    ) > 0

    if not release.get("download_url") or not release.get("sha256"):
        raise HTTPException(
            502,
            "A versão publicada não possui URL ou SHA-256 válido",
        )

    response_release = {
        "platform": platform,
        "version": latest_version,
        "version_code": release["version_code"],
        "release_date": release["release_date"],
        "description": release["description"],
        "filename": release["filename"],
        "download_url": f"/api/download/{platform}/{latest_version}",
        "sha256": release["sha256"],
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
async def list_releases():
    try:
        releases = await list_github_releases()
    except GitHubReleaseError as error:
        raise HTTPException(502, str(error))

    return {
        "android": [
            item for item in releases
            if item.get("platform") == "android"
        ],
        "windows": [
            item for item in releases
            if item.get("platform") == "windows"
        ],
    }


@app.get("/api/download/{platform}")
@app.get("/api/download/{platform}/{version}")
async def download_update(platform: str, version: str = None):
    platform = platform.lower()

    if platform not in PLATFORMS:
        raise HTTPException(400, "Plataforma não suportada")

    release = await get_release(platform, version)
    download_url = release.get("download_url", "")

    if not download_url.startswith("https://github.com/"):
        raise HTTPException(502, "URL pública de download inválida")

    return RedirectResponse(url=download_url, status_code=307)


@app.post("/api/admin/releases/{platform}")
async def publish_release(
    platform: str,
    version: str = Form(...),
    version_code: int = Form(...),
    release_date: str = Form(...),
    description: str = Form(...),
    mandatory: bool = Form(False),
    file: UploadFile = File(...),
    _: bool = Depends(require_admin),
):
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
        raise HTTPException(400, "Data deve estar no formato YYYY-MM-DD")

    if not description.strip():
        raise HTTPException(400, "Descrição obrigatória")

    extension = ALLOWED_EXTENSIONS[platform]
    if Path(file.filename or "").suffix.lower() != extension:
        raise HTTPException(400, f"Envie um arquivo {extension}")

    try:
        releases = [
            item for item in await list_github_releases()
            if item.get("platform") == platform
        ]
    except GitHubReleaseError as error:
        raise HTTPException(502, str(error))

    if any(item.get("version") == version for item in releases):
        raise HTTPException(409, "Esta versão já foi publicada")

    if releases:
        try:
            latest = max(
                releases,
                key=lambda item: version_to_tuple(item["version"]),
            )
        except (KeyError, ValueError, TypeError):
            raise HTTPException(502, "Histórico de versões inválido")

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

    digest = hashlib.sha256()
    total_size = 0

    try:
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

        if total_size == 0:
            raise HTTPException(400, "Arquivo vazio")

        sha256 = digest.hexdigest()
        filename = f"apostolicsync-{platform}-v{version}{extension}"

        metadata = {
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

        await file.seek(0)
        published = await publish_github_release(
            platform=platform,
            version=version,
            filename=filename,
            metadata=metadata,
            upload_file=file,
            content_type=file.content_type or "application/octet-stream",
            total_size=total_size,
        )

        return {
            "status": "published",
            "platform": platform,
            "version": version,
            "filename": filename,
            "sha256": sha256,
            "size_bytes": total_size,
            "download_url": published["download_url"],
        }

    except HTTPException:
        raise
    except GitHubReleaseError as error:
        raise HTTPException(502, str(error))
    except Exception:
        raise HTTPException(
            500,
            "Falha ao publicar a atualização no GitHub",
        )
    finally:
        await file.close()


@app.put("/api/admin/releases/{platform}/{version}")
async def replace_release(
    platform: str,
    version: str,
    version_code: int = Form(...),
    release_date: str = Form(...),
    description: str = Form(...),
    mandatory: bool = Form(False),
    file: UploadFile = File(...),
    _: bool = Depends(require_admin),
):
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
        raise HTTPException(400, "Data deve estar no formato YYYY-MM-DD")

    if not description.strip():
        raise HTTPException(400, "Descrição obrigatória")

    extension = ALLOWED_EXTENSIONS[platform]
    if Path(file.filename or "").suffix.lower() != extension:
        raise HTTPException(400, f"Envie um arquivo {extension}")

    existing = await get_release(platform, version)

    if version_code != int(existing["version_code"]):
        raise HTTPException(
            400,
            "A substituição deve manter o código da versão publicada",
        )

    digest = hashlib.sha256()
    total_size = 0

    try:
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

        if total_size == 0:
            raise HTTPException(400, "Arquivo vazio")

        sha256 = digest.hexdigest()
        filename = (
            f"apostolicsync-{platform}-v{version}-"
            f"{sha256[:12]}-{uuid.uuid4().hex[:8]}{extension}"
        )

        metadata = {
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

        await file.seek(0)
        replaced = await replace_github_release_asset(
            platform=platform,
            version=version,
            filename=filename,
            metadata=metadata,
            upload_file=file,
            content_type=file.content_type or "application/octet-stream",
            total_size=total_size,
        )

        return {
            "status": "replaced",
            "platform": platform,
            "version": version,
            "filename": filename,
            "sha256": sha256,
            "size_bytes": total_size,
            "download_url": replaced["download_url"],
            "cleanup_pending": replaced.get("cleanup_pending", False),
        }

    except HTTPException:
        raise
    except GitHubReleaseError as error:
        raise HTTPException(502, str(error))
    except Exception:
        raise HTTPException(
            500,
            "Falha ao substituir o arquivo no GitHub",
        )
    finally:
        await file.close()


@app.delete("/api/admin/releases/{platform}/{version}")
async def delete_release(
    platform: str,
    version: str,
    _: bool = Depends(require_admin),
):
    platform = platform.lower()

    if platform not in PLATFORMS:
        raise HTTPException(400, "Plataforma não suportada")

    try:
        version_to_tuple(version)
    except ValueError:
        raise HTTPException(400, "Formato de versão inválido")

    try:
        return await delete_github_release_version(platform, version)
    except GitHubReleaseError as error:
        raise HTTPException(502, str(error))
