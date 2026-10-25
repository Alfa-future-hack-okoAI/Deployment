"""Первичная конфигурация. Не выводит и не перезаписывает секреты."""
import os
from pathlib import Path
import secrets
import sys


def initialize(root: Path):
    root = root.resolve()
    shared = root / "shared"
    shared.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(shared, 0o700)
    files = [shared / name for name in ("production.env", "account.env", "business-impact.env", "news-collector.env")]
    if any(path.exists() for path in files):
        raise SystemExit("Конфигурация уже существует: автоматическая замена секретов запрещена")
    names = ("ACCOUNT_DB_PASSWORD", "BI_DB_PASSWORD", "NEWS_DB_PASSWORD", "KEYCLOAK_DB_PASSWORD",
             "KEYCLOAK_ADMIN_PASSWORD", "ACCOUNT_CLIENT_SECRET", "RABBITMQ_ADMIN_PASSWORD",
             "ACCOUNT_RABBIT_PASSWORD", "NEWS_RABBIT_PASSWORD", "BI_RABBIT_PASSWORD", "ML_RABBIT_PASSWORD",
             "MINIO_SECRET_KEY", "BI_SERVICE_API_KEY")
    values = {name: secrets.token_hex(24) for name in names}
    production = {"DEPLOY_ROOT": str(root), "BOOTSTRAP_UID": str(os.getuid()), "BOOTSTRAP_GID": str(os.getgid()), **values}
    account = {
        "DB_URL": f"postgresql+asyncpg://account:{values['ACCOUNT_DB_PASSWORD']}@account-db:5432/account_service",
        "KEYCLOAK_URL": "http://keycloak:8080", "KEYCLOAK_PUBLIC_URL": "https://auth.alfa-future-hack-okoai.ru",
        "KEYCLOAK_REALM": "account-hack", "KEYCLOAK_CLIENT_ID": "account-login",
        "KEYCLOAK_CLIENT_SECRET": values["ACCOUNT_CLIENT_SECRET"], "JWT_AUDIENCE": "account-api",
        "KEYCLOAK_ADMIN": "okoai-admin", "KEYCLOAK_ADMIN_PASSWORD": values["KEYCLOAK_ADMIN_PASSWORD"],
        "RABBITMQ_URL": f"amqp://account:{values['ACCOUNT_RABBIT_PASSWORD']}@rabbitmq:5672/account",
        "MINIO_ENDPOINT": "minio:9000", "MINIO_ACCESS_KEY": "okoai-minio", "MINIO_SECRET_KEY": values["MINIO_SECRET_KEY"],
        "MINIO_BUCKET": "company-documents", "MINIO_SECURE": "false",
        "FIXTURES_SOURCE_DIR": "/data/source", "FIXTURES_GENERATED_DIR": "/data/generated",
        "SEED_PUBLISH_COMPANY_EVENTS": "false", "AI_NEWS_LOOKBACK_HOURS": "168", "AI_MAX_NEWS": "5",
    }
    bi = {
        "DB_URL": f"postgresql+asyncpg://impact:{values['BI_DB_PASSWORD']}@bi-db:5432/business_impact",
        "SERVICE_API_KEY": values["BI_SERVICE_API_KEY"],
        "RABBITMQ_URL": f"amqp://impact:{values['BI_RABBIT_PASSWORD']}@rabbitmq:5672/news",
        "ACCOUNT_RABBITMQ_URL": f"amqp://impact:{values['BI_RABBIT_PASSWORD']}@rabbitmq:5672/account",
        "ML_BASE_URL": "http://ml:8090", "KEYCLOAK_URL": "http://keycloak:8080",
        "KEYCLOAK_PUBLIC_URL": "https://auth.alfa-future-hack-okoai.ru", "KEYCLOAK_REALM": "account-hack",
        "JWT_AUDIENCE": "account-api", "ACCOUNT_BASE_URL": "http://account-api:8000/api/account-service",
    }
    news = {
        "DB_URL": f"postgresql+asyncpg://news:{values['NEWS_DB_PASSWORD']}@news-db:5432/news_collector",
        "RABBITMQ_URL": f"amqp://news:{values['NEWS_RABBIT_PASSWORD']}@rabbitmq:5672/news",
        "COLLECTION_ENABLED": "true", "CBR_ENABLED": "true", "INTERFAX_ENABLED": "true",
    }
    for path, data in zip(files, (production, account, bi, news)):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            for key, value in data.items():
                if "\n" in value or "\r" in value:
                    raise ValueError("Environment values must be single-line")
                stream.write(f"{key}={value}\n")
    for name in ("account-source", "account-generated"):
        (shared / name).mkdir(exist_ok=True, mode=0o755)
    (root / "releases").mkdir(exist_ok=True)
    (root / "state").mkdir(exist_ok=True)
    print("Создана конфигурация сервера; значения секретов не выводятся")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 scripts/init_secrets.py /home/deploy/okoai")
    initialize(Path(sys.argv[1]))
