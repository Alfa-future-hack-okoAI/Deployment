"""Offline-задача деплоя: CSV, права volume и согласованные копии SQLite.

Запускается после остановки единственного процесса ML, не импортирует его код.
Повторный запуск не заменяет существующую БД снапшотом.
"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

UID = GID = 10001


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").digest()


def prepare(state: Path, data: Path, source: Path, names: Path, release: str):
    if not re.fullmatch("[a-f0-9]{40}", release):
        raise ValueError("Invalid ML release revision")
    state.mkdir(exist_ok=True, parents=True)
    os.chown(state, UID, GID)
    os.chmod(state, 0o750)
    data.mkdir(exist_ok=True, parents=True)
    for src in (source / "df_Uid_data_hack.csv", source / "df_Uid_payment_hack.csv", names):
        if not src.is_file() or src.stat().st_size == 0:
            raise ValueError("Missing required ML dataset: " + src.name)
        target = data / src.name
        if target.exists() and digest(src) == digest(target):
            continue
        fd, temporary = tempfile.mkstemp(prefix=".csv-", dir=data)
        try:
            with os.fdopen(fd, "wb") as f, src.open("rb") as origin:
                shutil.copyfileobj(origin, f)
            os.chmod(temporary, 0o444)
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)
    backed_up = 0
    for name in ("ml.sqlite", "llm_cache.sqlite"):
        original = state / name
        if not original.exists():
            continue
        backup_dir = state / "backups" / release
        backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = backup_dir / name
        if target.exists():
            continue
        temporary = target.with_suffix(".sqlite.tmp")
        try:
            with sqlite3.connect(original.as_uri() + "?mode=ro", uri=True) as origin:
                if origin.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("ML SQLite integrity check failed")
                with sqlite3.connect(temporary) as dest:
                    origin.backup(dest)
                    if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise ValueError("ML backup integrity check failed")
            os.chmod(temporary, 0o600)
            os.replace(temporary, target)
            backed_up += 1
        finally:
            temporary.unlink(missing_ok=True)
        os.chown(original, UID, GID)
    print(f"ML datasets prepared; SQLite backups created: {backed_up}; existing state preserved")


if __name__ == "__main__":
    prepare(Path("/state"), Path("/data"), Path("/input/source"),
            Path("/input/companies_names.csv"), os.environ["ML_RELEASE_COMMIT"])
