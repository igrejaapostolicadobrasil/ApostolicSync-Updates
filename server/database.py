
import json

from server.config import CATALOG_FILE


def load_catalog():
    if not CATALOG_FILE.exists():
        return {"android": [], "windows": []}

    try:
        with open(CATALOG_FILE, "r", encoding="utf-8-sig") as file:
            data = json.load(file)

        if not isinstance(data, dict):
            raise ValueError("Formato inválido do catálogo")

        migrated = {}

        for platform in ("android", "windows"):
            entries = data.get(platform)

            if entries is None:
                migrated[platform] = []
            elif isinstance(entries, dict):
                # Migra o formato antigo, que guardava apenas uma versão.
                migrated[platform] = [entries]
            elif isinstance(entries, list):
                migrated[platform] = entries
            else:
                raise ValueError(
                    f"Formato inválido para a plataforma {platform}"
                )

        return migrated

    except (json.JSONDecodeError, OSError, ValueError) as error:
        raise RuntimeError(
            f"Não foi possível carregar o catálogo: {error}"
        )


def save_catalog(data):
    temporary_file = CATALOG_FILE.with_suffix(".tmp")

    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4, ensure_ascii=False)

    temporary_file.replace(CATALOG_FILE)
