import json
import os
from urllib.parse import quote

import httpx


API_BASE = "https://api.github.com"
UPLOAD_BASE = "https://uploads.github.com"


class GitHubReleaseError(RuntimeError):
    pass


def _settings(require_token=False):
    token = os.getenv("GITHUB_TOKEN")
    repository = os.getenv(
        "GITHUB_REPOSITORY",
        "igrejaapostolicadobrasil/ApostolicSync-Updates",
    )

    if require_token and not token:
        raise GitHubReleaseError(
            "Token do GitHub não configurado no servidor."
        )

    if "/" not in repository:
        raise GitHubReleaseError(
            "Repositório GitHub configurado incorretamente."
        )

    return token, repository


def _headers(token=None):
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ApostolicSync-Updates",
    }

    if token:
        headers["Authorization"] = f"Bearer {token}"

    return headers


def _check_response(response):
    if response.is_error:
        try:
            detail = response.json().get("message", "")
        except Exception:
            detail = ""

        raise GitHubReleaseError(
            f"GitHub retornou HTTP {response.status_code}: {detail}"
        )


async def list_releases():
    token, repository = _settings(require_token=False)
    headers = _headers(token)
    results = []

    async with httpx.AsyncClient(timeout=30) as client:
        for page in range(1, 11):
            response = await client.get(
                f"{API_BASE}/repos/{repository}/releases",
                headers=headers,
                params={"per_page": 100, "page": page},
            )

            _check_response(response)
            batch = response.json()

            if not isinstance(batch, list):
                raise GitHubReleaseError(
                    "Resposta inesperada ao consultar releases."
                )

            results.extend(batch)

            if len(batch) < 100:
                break

    releases = []

    for item in results:
        try:
            metadata = json.loads(item.get("body") or "{}")
            metadata = metadata.get("apostolicsync_release")

            if not isinstance(metadata, dict):
                continue

            if metadata.get("platform") not in ("android", "windows"):
                continue

            assets = item.get("assets", [])
            asset = next(
                (
                    asset for asset in assets
                    if asset.get("name") == metadata.get("filename")
                ),
                None,
            )

            if not asset:
                continue

            metadata["download_url"] = asset["browser_download_url"]
            metadata["release_id"] = item["id"]
            releases.append(metadata)

        except (ValueError, TypeError, KeyError):
            continue

    return releases


async def publish_release(
    platform,
    version,
    filename,
    metadata,
    upload_file,
    content_type,
    total_size,
):
    token, repository = _settings(require_token=True)
    headers = _headers(token)

    tag = f"{platform}-v{version}"

    release_data = {
        "tag_name": tag,
        "name": f"ApostolicSync {platform.capitalize()} {version}",
        "body": json.dumps(
            {"apostolicsync_release": metadata},
            ensure_ascii=False,
            indent=2,
        ),
        "draft": False,
        "prerelease": False,
        "generate_release_notes": False,
    }

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(300, connect=30)
    ) as client:
        response = await client.post(
            f"{API_BASE}/repos/{repository}/releases",
            headers=headers,
            json=release_data,
        )

        _check_response(response)
        release = response.json()
        release_id = release["id"]

        upload_url = (
            f"{UPLOAD_BASE}/repos/{repository}/releases/"
            f"{release_id}/assets?name={quote(filename)}"
        )

        async def file_chunks():
            while True:
                chunk = await upload_file.read(1024 * 1024)

                if not chunk:
                    break

                yield chunk

        upload_headers = {
            **headers,
            "Content-Type": content_type,
            "Content-Length": str(total_size),
        }

        try:
            await upload_file.seek(0)

            upload_response = await client.post(
                upload_url,
                headers=upload_headers,
                content=file_chunks(),
            )

            _check_response(upload_response)
            asset = upload_response.json()

            if not asset.get("browser_download_url"):
                raise GitHubReleaseError(
                    "GitHub não retornou a URL pública do arquivo."
                )

            return {
                **metadata,
                "download_url": asset["browser_download_url"],
                "release_id": release_id,
            }

        except Exception:
            await client.delete(
                f"{API_BASE}/repos/{repository}/releases/{release_id}",
                headers=headers,
            )
            raise
