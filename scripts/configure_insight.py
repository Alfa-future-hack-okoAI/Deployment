"""Первичная настройка PostgreSQL Insight с устойчивым паролем."""
import os
from pathlib import Path
import secrets
import sys


def configure(root: Path):
    path = root / "shared/insight.env"
    if path.exists():
        return
    password = secrets.token_hex(24)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(f"POSTGRES_PASSWORD={password}\n")
        stream.write(f"DATABASE_URL=postgresql://insight:{password}@insight-db:5432/insight\n")


if __name__ == "__main__":
    configure(Path(sys.argv[1]))
