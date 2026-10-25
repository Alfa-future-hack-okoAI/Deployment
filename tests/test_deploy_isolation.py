import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DeploymentIsolationTests(unittest.TestCase):
    def scenario(self, *, fail=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        old = root / "releases" / ("a" * 40)
        new = root / "releases" / ("b" * 40)
        for directory in (old, new):
            directory.mkdir(parents=True)
            shutil.copy2(ROOT / "compose.yaml", directory / "compose.yaml")
            for name in ("gateway", "scripts"):
                shutil.copytree(ROOT / name, directory / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            (directory / "images").mkdir()
            for name in ("account", "business-impact", "news-collector"):
                value = (ROOT / "images" / (name + ".env.example")).read_text().replace("0" * 64, "c" * 64).replace("0" * 40, "d" * 40)
                if directory == new and name == "business-impact":
                    value = value.replace("c" * 64, "e" * 64).replace("d" * 40, "f" * 40)
                (directory / "images" / (name + ".env")).write_text(value)
        (root / "state").mkdir()
        (root / "state/bootstrap.ready").touch()
        (root / "shared").mkdir()
        (root / "shared/production.env").write_text("DEPLOY_ROOT=" + str(root) + "\n")
        (root / "current").symlink_to(old)
        stubs = root / "bin"
        stubs.mkdir()
        docker = stubs / "docker"
        docker.write_text("""#!/usr/bin/env python3
import json,os,sys
with open(os.environ['DEPLOY_TEST_LOG'],'a') as f:f.write(json.dumps(sys.argv[1:])+'\\n')
if os.environ.get('FAIL_MIGRATION') and 'run' in sys.argv and 'bi-migrate' in sys.argv:sys.exit(9)
""")
        for name in ("curl", "flock"):
            (stubs / name).write_text("#!/bin/sh\nexit 0\n")
        for path in stubs.iterdir():
            path.chmod(0o755)
        log = root / "commands.jsonl"
        env = {**os.environ, "DEPLOY_ROOT": str(root), "PATH": str(stubs) + os.pathsep + os.environ["PATH"],
               "DEPLOY_TEST_LOG": str(log), "PYTHONDONTWRITEBYTECODE": "1"}
        if fail:
            env["FAIL_MIGRATION"] = "1"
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


if __name__ == "__main__":
    unittest.main()
