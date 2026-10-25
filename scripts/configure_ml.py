"""Добавить runtime ML, сохраняя существующие секреты и данные других сервисов."""
import argparse
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit


def read_env(path):
    result = {}
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or key in result:
            raise ValueError("Invalid or duplicate environment field")
        result[key] = value
    return result


def configure(root: Path, *, key_file=None, base_url=None):
    shared = root.resolve() / "shared"
    production = read_env(shared / "production.env")
    path = shared / "ml.env"
    existing = read_env(path) if path.exists() else {}
    password = production["ML_RABBIT_PASSWORD"]
    defaults = {
        "RABBITMQ_ENABLED": "1", "ACCOUNT_RABBITMQ_ENABLED": "1",
        "RABBITMQ_URL": f"amqp://ml:{password}@rabbitmq:5672/news",
        "ACCOUNT_RABBITMQ_URL": f"amqp://ml:{password}@rabbitmq:5672/account",
        "DATA_DIR": "/data", "STATE_DIR": "/state", "COMPANY_NAMES_CSV": "/data/companies_names.csv",
        "LLM_BASE_URL": "https://api.alfahack-gateway26.ru/v1", "LLM_API_KEY": "",
        "LLM_BUDGET_RUB_PER_DAY": "300", "AUTO_CARDS": "0",
    }
    values = {**defaults, **existing}
    if base_url is not None:
        parsed = urlsplit(base_url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment
                or any(char.isspace() for char in base_url)):
            raise ValueError("LLM base URL must be HTTPS without credentials, query or fragment")
        values["LLM_BASE_URL"] = base_url.rstrip("/")
    if key_file:
        key = Path(key_file).read_text().strip()
        if not key or "\n" in key or "\r" in key:
            raise ValueError("LLM key must be nonempty and single-line")
        values["LLM_API_KEY"] = key
    for value in values.values():
        if any(char in value for char in ("\n", "\r", "\x00")):
            raise ValueError("Environment values must be single-line")
    if values != existing:
        fd, name = tempfile.mkstemp(prefix=".ml-env-", dir=shared)
        try:
            with os.fdopen(fd, "w") as f:
                f.write("".join(f"{k}={v}\n" for k, v in values.items()))
            os.chmod(name, 0o600)
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)
    os.chmod(path, 0o600)
    print("ML runtime configured; existing credentials preserved; LLM: " +
          ("live" if values["LLM_API_KEY"] else "replay"))
    return values


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--llm-key-file", type=Path)
    parser.add_argument("--llm-base-url", help="Explicitly replace the runtime LLM gateway URL")
    args = parser.parse_args()
    configure(args.root, key_file=args.llm_key_file, base_url=args.llm_base_url)
