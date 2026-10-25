import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


configure = module("configure_ml")
prepare = module("prepare_ml_state")
release = module("validate_release")


class MLOperationsTests(unittest.TestCase):
    def test_configuration_does_not_reset_llm_key_or_other_service_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = root / "shared"
            shared.mkdir()
            production = shared / "production.env"
            original = "ML_RABBIT_PASSWORD=test-only-password\nACCOUNT_DB_PASSWORD=preserve\n"
            production.write_text(original)
            (shared / "ml.env").write_text("LLM_API_KEY=keep-existing\nMODEL_CHAT=keep-model\n")
            first = configure.configure(root)
            self.assertEqual(first["LLM_API_KEY"], "keep-existing")
            self.assertEqual(first["MODEL_CHAT"], "keep-model")
            self.assertEqual(first["ACCOUNT_RABBITMQ_URL"], "amqp://ml:test-only-password@rabbitmq:5672/account")
            self.assertEqual(configure.configure(root), first)
            self.assertEqual(production.read_text(), original)
            self.assertEqual((shared / "ml.env").stat().st_mode & 0o777, 0o600)

    def test_gateway_migration_preserves_secrets_and_survives_regular_deploy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = root / "shared"
            shared.mkdir()
            production = shared / "production.env"
            production.write_text("ML_RABBIT_PASSWORD=test-only-password\n")
            (shared / "ml.env").write_text(
                "LLM_BASE_URL=https://previous.example/v1\nLLM_API_KEY=preserve-key\n"
                "MODEL_CHAT=preserve-model\nLLM_BUDGET_RUB_PER_DAY=42\n")
            first = configure.configure(root)
            self.assertEqual(first["LLM_BASE_URL"], "https://previous.example/v1")
            migrated = configure.configure(root, base_url="https://api.alfahack-gateway26.ru/v1")
            self.assertEqual(migrated, {**first, "LLM_BASE_URL": "https://api.alfahack-gateway26.ru/v1"})
            self.assertEqual(configure.configure(root), migrated)
            self.assertEqual(production.read_text(), "ML_RABBIT_PASSWORD=test-only-password\n")

    def test_invalid_gateway_does_not_modify_runtime_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = root / "shared"
            shared.mkdir()
            (shared / "production.env").write_text("ML_RABBIT_PASSWORD=test-only-password\n")
            path = shared / "ml.env"
            original = "LLM_API_KEY=preserve-key\n"
            path.write_text(original)
            for url in ("http://example.com/v1", "https://user:password@example.com/v1",
                        "https://example.com/v1?key=value", "https://example.com/v1\nEXTRA=1"):
                with self.assertRaises(ValueError):
                    configure.configure(root, base_url=url)
                self.assertEqual(path.read_text(), original)

    def test_state_is_preserved_and_backup_can_be_read_after_update(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(prepare.os, "chown"):
            root = Path(directory).resolve()
            state, data, source = (root / x for x in ("state", "data", "source"))
            state.mkdir(); source.mkdir()
            for name in ("df_Uid_data_hack.csv", "df_Uid_payment_hack.csv"):
                (source / name).write_text("synthetic-data\n")
            names = root / "companies_names.csv"
            names.write_text("external_id,name\nCI,Test\n")
            original = state / "ml.sqlite"
            with sqlite3.connect(original) as db:
                db.execute("CREATE TABLE facts(value TEXT)")
                db.execute("INSERT INTO facts VALUES ('preserved')")
            prepare.prepare(state, data, source, names, "a" * 40)
            prepare.prepare(state, data, source, names, "a" * 40)
            for path in (original, state / "backups" / ("a" * 40) / "ml.sqlite"):
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute("SELECT value FROM facts").fetchone(), ("preserved",))
                    self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual((data / names.name).read_bytes(), names.read_bytes())

    def test_ml_manifest_is_optional_until_first_publication_and_strict_after_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "images").mkdir()
            for group in ("account", "business-impact", "news-collector"):
                text = (ROOT / "images" / (group + ".env.example")).read_text()
                (root / "images" / (group + ".env")).write_text(text.replace("0" * 64, "a" * 64).replace("0" * 40, "b" * 40))
            self.assertNotIn("ml", release.validate(root))
            (root / "images/ml.env").write_text("ML_IMAGE=ghcr.io/foreign/ml@sha256:" + "c" * 64 + "\nML_COMMIT=" + "d" * 40 + "\n")
            with self.assertRaises(ValueError):
                release.validate(root)
