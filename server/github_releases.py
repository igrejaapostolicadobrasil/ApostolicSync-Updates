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


async def _release_by_tag(client, headers, repository, tag):
    response = await client.get(
        f"{API_BASE}/repos/{repository}/releases/tags/{quote(tag, safe='')}",
        headers=headers,
    )

    if response.status_code == 404:
        raise GitHubReleaseError(
            f"A versão {tag} não foi encontrada no GitHub."
        )

    _check_response(response)
    release = response.json()

    if not isinstance(release, dict) or not release.get("id"):
        raise GitHubReleaseError(
            "O GitHub retornou dados inválidos para a release."
        )

    return release


async def _upload_asset(
    client,
    headers,
    repository,
    release_id,
    filename,
    upload_file,
    content_type,
    total_size,
):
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

    await upload_file.seek(0)

    response = await client.post(
        upload_url,
        headers={
            **headers,
            "Content-Type": content_type,
            "Content-Length": str(total_size),
        },
        content=file_chunks(),
    )

    _check_response(response)
    asset = response.json()

    if not asset.get("id") or not asset.get("browser_download_url"):
        raise GitHubReleaseError(
            "GitHub não retornou os dados públicos do arquivo enviado."
        )

    return asset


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

        try:
            asset = await _upload_asset(
                client,
                headers,
                repository,
                release_id,
                filename,
                upload_file,
                content_type,
                total_size,
            )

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


async def replace_release_asset(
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

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(300, connect=30)
    ) as client:
        release = await _release_by_tag(
            client, headers, repository, tag
        )

        try:
            old_metadata = json.loads(release.get("body") or "{}")
            old_metadata = old_metadata.get("apostolicsync_release")
        except (ValueError, TypeError):
            old_metadata = None

        if not isinstance(old_metadata, dict):
            raise GitHubReleaseError(
                "A release n?o cont?m metadados v?lidos do ApostolicSync."
            )

        if (
            old_metadata.get("platform") != platform
            or old_metadata.get("version") != version
        ):
            raise GitHubReleaseError(
                "A plataforma ou vers?o dos metadados n?o corresponde ? release."
            )

        assets = release.get("assets", [])
        old_asset = next(
            (
                item for item in assets
                if item.get("name") == old_metadata.get("filename")
            ),
            None,
        )

        if not old_asset:
            raise GitHubReleaseError(
                "O arquivo atual n?o foi encontrado. A substitui??o foi cancelada."
            )

        if any(item.get("name") == filename for item in assets):
            raise GitHubReleaseError(
                "J? existe um arquivo com o nome de destino nesta release."
            )

        new_asset = await _upload_asset(
            client,
            headers,
            repository,
            release["id"],
            filename,
            upload_file,
            content_type,
            total_size,
        )

        updated_metadata = {
            **metadata,
            "filename": filename,
        }

        updated_body = json.dumps(
            {"apostolicsync_release": updated_metadata},
            ensure_ascii=False,
            indent=2,
        )

        patch_error = None

        try:
            patch_response = await client.patch(
                f"{API_BASE}/repos/{repository}/releases/{release['id']}",
                headers=headers,
                json={"body": updated_body},
            )
            _check_response(patch_response)
        except Exception as error:
            patch_error = error

        # Confirma o estado real no GitHub antes de apagar qualquer arquivo.
        try:
            verify_response = await client.get(
                f"{API_BASE}/repos/{repository}/releases/tags/"
                f"{quote(tag, safe='')}",
                headers=headers,
            )

            if verify_response.status_code == 404:
                raise GitHubReleaseError(
                    "N?o foi poss?vel confirmar a release ap?s a tentativa. "
                    "Os arquivos enviados foram preservados."
                )

            _check_response(verify_response)
            verified_release = verify_response.json()

        except Exception as error:
            raise GitHubReleaseError(
                "N?o foi poss?vel confirmar o resultado da substitui??o. "
                "Os arquivos novo e antigo foram preservados. "
                "Verifique a release antes de tentar novamente."
            ) from error

        try:
            verified_metadata = json.loads(
                verified_release.get("body") or "{}"
            ).get("apostolicsync_release")
        except (ValueError, TypeError, AttributeError):
            verified_metadata = None

        verified_assets = verified_release.get("assets", [])
        verified_new_asset = next(
            (
                item for item in verified_assets
                if item.get("id") == new_asset["id"]
            ),
            None,
        )
        verified_old_asset = next(
            (
                item for item in verified_assets
                if item.get("id") == old_asset["id"]
            ),
            None,
        )

        if (
            verified_release.get("id") != release["id"]
            or not isinstance(verified_metadata, dict)
            or verified_metadata.get("platform") != platform
            or verified_metadata.get("version") != version
            or verified_metadata.get("filename") != filename
            or not verified_new_asset
            or not verified_old_asset
        ):
            detail = (
                "O GitHub n?o confirmou a nova vers?o. "
                "Os dois arquivos foram preservados."
            )
            if patch_error:
                raise GitHubReleaseError(detail) from patch_error
            raise GitHubReleaseError(detail)

        # S? tenta apagar o antigo ap?s confirmar os metadados e o novo asset.
        cleanup_pending = False

        try:
            delete_response = await client.delete(
                f"{API_BASE}/repos/{repository}/releases/"
                f"{release['id']}/assets/{old_asset['id']}",
                headers=headers,
            )

            if delete_response.is_error:
                cleanup_pending = True

        except Exception:
            cleanup_pending = True

        # Confirma se o arquivo antigo realmente continua na release.
        if cleanup_pending:
            try:
                cleanup_check = await client.get(
                    f"{API_BASE}/repos/{repository}/releases/{release['id']}",
                    headers=headers,
                )
                _check_response(cleanup_check)
                current_assets = cleanup_check.json().get("assets", [])

                old_asset_still_exists = any(
                    item.get("id") == old_asset["id"]
                    for item in current_assets
                )
                new_asset_still_exists = any(
                    item.get("id") == new_asset["id"]
                    for item in current_assets
                )

                # S? considera a limpeza conclu?da se o novo arquivo
                # continua presente e o antigo n?o est? mais na release.
                cleanup_pending = (
                    old_asset_still_exists or not new_asset_still_exists
                )

            except Exception:
                cleanup_pending = True

        return {
            **updated_metadata,
            "download_url": verified_new_asset["browser_download_url"],
            "release_id": release["id"],
            "cleanup_pending": cleanup_pending,
        }

async def delete_release_version(platform, version):
    token, repository = _settings(require_token=True)
    headers = _headers(token)
    tag = f"{platform}-v{version}"

    async with httpx.AsyncClient(timeout=30) as client:
        release = await _release_by_tag(
            client, headers, repository, tag
        )

        try:
            metadata = json.loads(release.get("body") or "{}")
            metadata = metadata.get("apostolicsync_release")
        except (ValueError, TypeError):
            metadata = None

        if not isinstance(metadata, dict):
            raise GitHubReleaseError(
                "A release n?o cont?m metadados v?lidos do ApostolicSync."
            )

        if (
            metadata.get("platform") != platform
            or metadata.get("version") != version
        ):
            raise GitHubReleaseError(
                "A plataforma ou vers?o n?o corresponde ? release solicitada."
            )

        assets = release.get("assets", [])
        expected_asset = metadata.get("filename")

        if (
            len(assets) != 1
            or assets[0].get("name") != expected_asset
        ):
            raise GitHubReleaseError(
                "A release cont?m arquivos adicionais ou inesperados. "
                "Exclus?o bloqueada para evitar remover conte?do incorreto."
            )

        release_delete_error = None

        try:
            delete_response = await client.delete(
                f"{API_BASE}/repos/{repository}/releases/{release['id']}",
                headers=headers,
            )

            if delete_response.is_error:
                release_delete_error = GitHubReleaseError(
                    f"GitHub retornou HTTP {delete_response.status_code} "
                    "ao excluir a release."
                )

        except Exception as error:
            release_delete_error = error

        # Se a resposta da exclus?o foi incerta, consulta a release novamente.
        if release_delete_error is not None:
            try:
                verify_response = await client.get(
                    f"{API_BASE}/repos/{repository}/releases/tags/"
                    f"{quote(tag, safe='')}",
                    headers=headers,
                )

                if verify_response.status_code != 404:
                    _check_response(verify_response)
                    raise GitHubReleaseError(
                        "O GitHub ainda apresenta a release. "
                        "A tag foi preservada e nenhuma exclus?o adicional foi feita."
                    ) from release_delete_error

            except GitHubReleaseError:
                raise
            except Exception as error:
                raise GitHubReleaseError(
                    "N?o foi poss?vel confirmar a exclus?o da release. "
                    "A tag foi preservada por seguran?a."
                ) from error

        # A release n?o existe mais. Agora ? seguro tentar remover a tag.
        tag_cleanup_pending = False
        tag_url = (
            f"{API_BASE}/repos/{repository}/git/refs/tags/"
            f"{quote(tag, safe='')}"
        )

        try:
            tag_response = await client.delete(
                tag_url,
                headers=headers,
            )

            if tag_response.is_error and tag_response.status_code != 404:
                tag_cleanup_pending = True

        except Exception:
            tag_cleanup_pending = True

        # Confirma a remo??o da tag quando a resposta foi incerta.
        if tag_cleanup_pending:
            try:
                verify_tag = await client.get(
                    tag_url,
                    headers=headers,
                )

                if verify_tag.status_code == 404:
                    tag_cleanup_pending = False
                else:
                    tag_cleanup_pending = True

            except Exception:
                tag_cleanup_pending = True

        return {
            "deleted": True,
            "platform": platform,
            "version": version,
            "tag_cleanup_pending": tag_cleanup_pending,
        }
