import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DeploymentIsolationTests(unittest.TestCase):
    def scenario(self, *, fail=False, changed_group="business-impact", first_ml=False, include_ml=True,
                 include_product=False, runtime_override=False, restore_bi_archive=False, fail_restore=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        rollback_sha = "3449ad995392ea6d0ccd77671ec00c364e091528"
        old = root / "releases" / (rollback_sha if restore_bi_archive else "a" * 40)
        new = root / "releases" / ("b" * 40)
        for directory in (old, new):
            directory.mkdir(parents=True)
            shutil.copy2(ROOT / "compose.yaml", directory / "compose.yaml")
            for name in ("gateway", "scripts", "runtime"):
                shutil.copytree(ROOT / name, directory / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            (directory / "images").mkdir()
            groups = ["account", "business-impact", "news-collector"]
            if include_ml and not (first_ml and directory == old):
                groups.append("ml")
            if include_product:
                groups.extend(("insight", "api-gateway", "product"))
            for name in groups:
                value = (ROOT / "images" / (name + ".env.example")).read_text().replace("0" * 64, "c" * 64).replace("0" * 40, "d" * 40)
                if directory == new and name == changed_group:
                    value = value.replace("c" * 64, "e" * 64).replace("d" * 40, "f" * 40)
                    if restore_bi_archive and name == "business-impact":
                        value = value.replace("f" * 40, "8e04708f59be34f6e6dd1be318e2194f364270a4")
                (directory / "images" / (name + ".env")).write_text(value)
        (root / "state").mkdir()
        (root / "state/bootstrap.ready").touch()
        (root / "shared").mkdir()
        (root / "shared/production.env").write_text("DEPLOY_ROOT=" + str(root) + "\nML_RABBIT_PASSWORD=test-only-password\n")
        (root / "current").symlink_to(old)
        stubs = root / "bin"
        stubs.mkdir()
        docker = stubs / "docker"
        docker.write_text("""#!/usr/bin/env python3
import json,os,sys
with open(os.environ['DEPLOY_TEST_LOG'],'a') as f:f.write(json.dumps(sys.argv[1:])+'\\n')
if os.environ.get('FAIL_MIGRATION') and 'run' in sys.argv and 'bi-migrate' in sys.argv:sys.exit(9)
if os.environ.get('FAIL_RESTORE') and '/ops/bi_legacy_snapshot.py' in sys.argv:sys.exit(10)
""")
        (stubs / "curl").write_text("""#!/usr/bin/env python3
import json,os,sys
with open(os.environ['DEPLOY_TEST_LOG'],'a') as f:f.write(json.dumps(['curl',*sys.argv[1:]])+'\\n')
""")
        (stubs / "flock").write_text("#!/bin/sh\nexit 0\n")
        for path in stubs.iterdir():
            path.chmod(0o755)
        log = root / "commands.jsonl"
        env = {**os.environ, "DEPLOY_ROOT": str(root), "PATH": str(stubs) + os.pathsep + os.environ["PATH"],
               "DEPLOY_TEST_LOG": str(log), "PYTHONDONTWRITEBYTECODE": "1"}
        env.pop("DEPLOY_RUNTIME_DIR", None)
        if runtime_override:
            runtime = root / "runtime-final"
            runtime.mkdir()
            (runtime / "compose.override.yaml").write_text("services: {}\n")
            (runtime / "public-urls.env").write_text(
                "DEMO_PUBLIC_URL=https://final.example\n"
                "API_PUBLIC_URL=https://final-api.example\n"
                "AUTH_PUBLIC_URL=https://final-auth.example\n"
            )
            env["DEPLOY_RUNTIME_DIR"] = str(runtime)
        if fail:
            env["FAIL_MIGRATION"] = "1"
        if fail_restore:
            env["FAIL_RESTORE"] = "1"
        result = subprocess.run(["bash", str(new / "scripts/deploy.sh")], env=env, capture_output=True, text=True)
        self.assertTrue(log.exists(), result.stderr)
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        return root, old, new, result, calls

    def test_bi_release_does_not_restart_account_news_or_infrastructure(self):
        root, old, new, result, calls = self.scenario()
        self.assertEqual(result.returncode, 0, result.stderr)
        stops = [call[call.index("stop") + 1:] for call in calls if "stop" in call]
        self.assertEqual(stops, [["--timeout", "35", "bi-api", "bi-ml-results"]])
        runs = [call for call in calls if "run" in call]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0][-1], "bi-migrate")
        self.assertFalse(any("down" in call for call in calls))
        self.assertEqual((root / "current").resolve(), new)
        self.assertEqual((root / "previous").resolve(), old)

    def test_failed_migration_does_not_mark_release_successful(self):
        root, old, new, result, calls = self.scenario(fail=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((root / "current").resolve(), old)
        self.assertFalse(any("up" in call for call in calls))

    def test_redeploy_restores_bi_archive_between_migration_and_start(self):
        root, old, new, result, calls = self.scenario(restore_bi_archive=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        migration = next(index for index, call in enumerate(calls) if "run" in call and call[-1] == "bi-migrate")
        restore = next(index for index, call in enumerate(calls) if "/ops/bi_legacy_snapshot.py" in call)
        start = next(index for index, call in enumerate(calls) if "up" in call and "bi-api" in call)
        self.assertLess(migration, restore)
        self.assertLess(restore, start)
        self.assertEqual(calls[restore][-2:], ["restore", old.name])
        self.assertEqual((root / "current").resolve(), new)

    def test_failed_bi_restore_brings_bi_back_without_marking_release_successful(self):
        root, old, _, result, calls = self.scenario(restore_bi_archive=True, fail_restore=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The previous BI image is back", result.stderr)
        self.assertTrue(any("up" in call and "bi-api" in call for call in calls))
        self.assertEqual((root / "current").resolve(), old)

    def test_ml_release_does_not_restart_other_apps_and_backs_up_before_start(self):
        root, old, new, result, calls = self.scenario(changed_group="ml")
        self.assertEqual(result.returncode, 0, result.stderr)
        stops = [call[call.index("stop") + 1:] for call in calls if "stop" in call]
        self.assertEqual(stops, [["--timeout", "240", "ml"]])
        runs = [call for call in calls if "run" in call]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0][-1], "ml-prepare")
        self.assertLess(calls.index(runs[0]), next(i for i, c in enumerate(calls) if "up" in c))
        self.assertTrue(any("exec" in call and "/ops/check_ml_ready.py" in call for call in calls))
        self.assertEqual((root / "current").resolve(), new)

    def test_first_ml_image_can_be_added_without_touching_other_apps(self):
        root, old, new, result, calls = self.scenario(changed_group="ml", first_ml=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c[-1] for c in calls if "run" in c], ["ml-prepare"])
        self.assertEqual([c[-1] for c in calls if "stop" in c], ["ml"])

    def test_existing_three_services_can_still_deploy_without_ml_image(self):
        root, old, new, result, calls = self.scenario(include_ml=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any("ml-prepare" in c or "/ops/check_ml_ready.py" in c for c in calls))

    def test_product_release_restarts_only_product(self):
        root, old, new, result, calls = self.scenario(changed_group="product", include_product=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c[-1] for c in calls if "stop" in c], ["product-web"])
        self.assertFalse(any("migrate" in c[-1] for c in calls if "run" in c))
        self.assertEqual((root / "current").resolve(), new)

    def test_final_deployment_uses_runtime_override_and_its_public_urls(self):
        root, _, new, result, calls = self.scenario(changed_group="product", include_product=True, runtime_override=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        override = str(root / "runtime-final/compose.override.yaml")
        compose = [c for c in calls if c[0] == "compose"]
        self.assertTrue(compose)
        self.assertTrue(all(c[c.index("-f") + 1:c.index("-f") + 4] == [str(new / "compose.yaml"), "-f", override]
                            for c in compose))
        probes = [c for c in calls if c[0] == "curl"]
        destinations = {"final.example:443:127.0.0.1", "final-api.example:443:127.0.0.1",
                        "final-auth.example:443:127.0.0.1"}
        for probe in probes:
            self.assertEqual({probe[i + 1] for i, arg in enumerate(probe) if arg == "--resolve"}, destinations)
        urls = {c[-1] for c in probes}
        self.assertEqual(urls, {
            "https://final.example/profile",
            "https://final.example/api/account-service/auth/users?page_size=1",
            "https://final-api.example/api/account-service/ready",
            "https://final-api.example/api/business-impact-service/ready",
            "https://final-api.example/api/news-collector-service/ready",
            "https://final-auth.example/realms/account-hack/.well-known/openid-configuration",
        })


if __name__ == "__main__":
    unittest.main()
