import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release", ROOT / "scripts/validate_release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ManifestSecurityTests(unittest.TestCase):
    def test_documentation_examples_cannot_be_deployed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "images").mkdir()
            for group in release.GROUPS:
                (root / "images" / (group + ".env")).write_bytes((ROOT / "images" / (group + ".env.example")).read_bytes())
            with self.assertRaisesRegex(ValueError, "Unpublished"):
                release.validate(root)

    def test_manifest_rejects_shell_substitution_and_foreign_registry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "images").mkdir()
            path = root / "images/business-impact.env"
            for value in ("$(touch /tmp/unsafe)", "ghcr.io/other/impact@sha256:" + "a" * 64):
                path.write_text("BI_IMAGE=" + value + "\nBI_COMMIT=" + "b" * 40 + "\n")
                with self.assertRaises(ValueError):
                    release.read_group(root, "business-impact")

    def test_manifest_rejects_extra_variables_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "images").mkdir()
            path = root / "images/news-collector.env"
            good = "NEWS_IMAGE=ghcr.io/alfa-future-hack-okoai/news-collector-service@sha256:" + "a" * 64 + "\nNEWS_COMMIT=" + "b" * 40 + "\n"
            for extra in ("DOCKER_HOST=tcp://unexpected\n", "NEWS_COMMIT=" + "c" * 40 + "\n"):
                path.write_text(good + extra)
                with self.assertRaises(ValueError):
                    release.read_group(root, "news-collector")


if __name__ == "__main__":
    unittest.main()
