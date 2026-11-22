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
    "product": {"PRODUCT_IMAGE": "okoai-product-web", "PRODUCT_COMMIT": None},
    "api-gateway": {"GATEWAY_IMAGE": "okoai-api-gateway", "GATEWAY_COMMIT": None},
    "insight": {"INSIGHT_IMAGE": "okoai-insight-service", "INSIGHT_COMMIT": None},
}
BACKEND_GROUPS = ("account", "business-impact", "news-collector", "ml")
SOURCE_GROUPS = ("product", "api-gateway", "insight")


def validate_selection(root: Path) -> bool:
    if not all((root / "images" / (group + ".env")).is_file() for group in GROUPS):
        return False
    for group in GROUPS:
        read_group(root, group)
    return True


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
    groups = list(BACKEND_GROUPS[:3])
    if example or (root / "images/ml.env").exists():
        groups.append("ml")
    if example or any((root / "images" / (group + ".env")).exists() for group in SOURCE_GROUPS):
        groups.extend(SOURCE_GROUPS)
    return {group: read_group(root, group, example=example) for group in groups}


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    if "--selection" in sys.argv[2:]:
        print("true" if validate_selection(root) else "false")
    else:
        result = validate(root, example="--example" in sys.argv[2:])
        print(json.dumps(result, indent=2))
