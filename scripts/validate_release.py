"""Проверка manifest до передачи переменных в Compose; никакого shell eval."""
import json
from pathlib import Path
import re
import sys

GROUPS = {
    "account": {"ACCOUNT_IMAGE": "account-service", "MINIO_IMAGE": "account-service-minio", "ACCOUNT_COMMIT": None},
    "business-impact": {"BI_IMAGE": "business-impact-service", "BI_COMMIT": None},
    "news-collector": {"NEWS_IMAGE": "news-collector-service", "NEWS_COMMIT": None},
    "ml": {"ML_IMAGE": "ml-service", "ML_COMMIT": None},
}


def read_group(root: Path, group: str, *, example=False):
    suffix = ".env.example" if example else ".env"
    path = root / "images" / (group + suffix)
    result = {}
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or key not in GROUPS[group] or key in result:
            raise ValueError(f"Invalid or duplicate manifest field: {path.name}")
        image = GROUPS[group][key]
        pattern = (r"ghcr\.io/alfa-future-hack-okoai/" + image + r"@sha256:[a-f0-9]{64}") if image else r"[a-f0-9]{40}"
        if not re.fullmatch(pattern, value):
            raise ValueError(f"Invalid image or revision: {path.name}/{key}")
        if not example and (value.endswith("0" * 64) or value == "0" * 40):
            raise ValueError(f"Unpublished example image: {path.name}/{key}")
        result[key] = value
    if result.keys() != GROUPS[group].keys():
        raise ValueError(f"Incomplete image manifest: {path.name}")
    return result


def validate(root: Path, *, example=False):
    # Первое подключение ML не блокирует уже работающие три сервиса.
    return {group: read_group(root, group, example=example) for group in GROUPS
            if group != "ml" or example or (root / "images/ml.env").exists()}


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    result = validate(root, example="--example" in sys.argv[2:])
    print(json.dumps(result, indent=2))
