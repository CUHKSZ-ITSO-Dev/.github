import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate as manifest


class ReleaseManifestActionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=self.repo, check=True)

    def commit(self, files):
        for path, content in files.items():
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "test"], cwd=self.repo, check=True)
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()

    def test_empty_migration_directory_returns_none(self):
        commit = self.commit({"README.md": "test\n"})
        self.assertIsNone(manifest.read_migrations(self.repo, commit, ""))

    def test_sql_migrations_return_max_target_and_blobs(self):
        commit = self.commit({
            "sql/000001_init.up.sql": "select 1;",
            "sql/000002_more.down.sql": "select 2;",
        })
        result = manifest.read_migrations(self.repo, commit, "sql")
        self.assertEqual(result["targetVersion"], "2")
        self.assertEqual(sorted(result["files"]), [
            "sql/000001_init.up.sql",
            "sql/000002_more.down.sql",
        ])

    def test_python_migrations_parse_latest_revision(self):
        commit = self.commit({
            "migrations/env.py": "x = 1",
            "migrations/versions/0001_init.py": 'revision = "0001_init"\n',
            "migrations/versions/0002_more.py": 'revision = "0002_more"\n',
        })
        result = manifest.read_migrations(self.repo, commit, "migrations")
        self.assertEqual(result["targetVersion"], "0002_more")
        self.assertEqual(sorted(result["files"]), [
            "migrations/versions/0001_init.py",
            "migrations/versions/0002_more.py",
        ])

    def test_rollback_uses_highest_stable_tag_before_release(self):
        tags = [
            {"name": "v1.26.0"},
            {"name": "v1.25.0"},
            {"name": "v1.27.0-rc.1"},
        ]
        with mock.patch.object(manifest, "github_get", return_value=tags):
            self.assertEqual(manifest.lookup_rollback("owner/repo", "v1.27.0", "token"), "v1.26.0")
        with mock.patch.object(manifest, "github_get", return_value=tags):
            self.assertEqual(manifest.lookup_rollback("owner/repo", "v1.27.0-rc.2", "token"), "v1.26.0")

    def test_rollback_falls_back_to_releases_when_tags_missing(self):
        releases = [
            {"tag_name": "v1.25.0", "draft": False, "prerelease": False},
            {"tag_name": "v1.24.0", "draft": False, "prerelease": False},
        ]
        with mock.patch.object(manifest, "github_get", side_effect=[None, releases]):
            self.assertEqual(manifest.lookup_rollback("owner/repo", "v1.26.0", "token"), "v1.25.0")

    def _config_files(self):
        return {
            "config/app/schema.yaml": (
                "schemaVersion: 1\n"
                "fields:\n"
                "  server.port:\n"
                "    type: integer\n"
                "  logger.stdout:\n"
                "    type: boolean\n"
            ),
            "config/app/defaults.yaml": "server:\n  port: 8000\nlogger:\n  stdout: true\n",
            "config/app/environments/dev.yaml": "server:\n  port: 8001\n",
            "config/app/environments/uat.yaml": "logger:\n  stdout: false\n",
            "config/app/environments/prod.yaml": "{}\n",
        }

    def test_config_contract_resolves_defaults_and_environment_overrides(self):
        commit = self.commit(self._config_files())
        config = manifest.read_config_contract(self.repo, commit)
        self.assertEqual(config["root"], "config/app")
        self.assertEqual(config["environments"]["dev"]["server"]["port"], 8001)
        self.assertTrue(config["environments"]["dev"]["logger"]["stdout"])
        self.assertFalse(config["environments"]["uat"]["logger"]["stdout"])
        self.assertEqual(config["environments"]["prod"]["server"]["port"], 8000)
        self.assertEqual(len(config["sha256"]), 64)

    def test_config_contract_rejects_unknown_field(self):
        files = self._config_files()
        files["config/app/environments/uat.yaml"] = "unknown:\n  key: true\n"
        commit = self.commit(files)
        with self.assertRaises(SystemExit):
            manifest.read_config_contract(self.repo, commit)

    def test_feature_flag_config_directory_is_rejected(self):
        commit = self.commit({"config/features/flags.yaml": "alpha: true\n"})
        with self.assertRaises(SystemExit):
            manifest.reject_feature_flag_config(self.repo, commit)

    def test_feature_flag_config_absent_is_allowed(self):
        commit = self.commit({"config/app/schema.yaml": "schemaVersion: 1\n"})
        manifest.reject_feature_flag_config(self.repo, commit)

    def test_config_contract_rejects_config_app_without_schema(self):
        commit = self.commit({"config/app/defaults.yaml": "server:\n  port: 8000\n"})
        with self.assertRaises(SystemExit):
            manifest.read_config_contract(self.repo, commit)

    def test_config_contract_rejects_secret_field(self):
        files = self._config_files()
        files["config/app/schema.yaml"] = (
            "schemaVersion: 1\n"
            "fields:\n"
            "  database.default.link:\n"
            "    type: string\n"
            "    secret: true\n"
        )
        commit = self.commit(files)
        with self.assertRaises(SystemExit):
            manifest.read_config_contract(self.repo, commit)

    def test_validate_manifest_allows_absent_config(self):
        manifest.validate_manifest({"service": "ui", "version": "v1.2.3"})

    def test_validate_manifest_rejects_features(self):
        with self.assertRaises(SystemExit):
            manifest.validate_manifest({"features": {"alpha": True}})

    def test_validate_manifest_requires_complete_config_contract(self):
        with self.assertRaises(SystemExit):
            manifest.validate_manifest({"config": {"schema": {}, "defaults": {}}})

    def test_main_writes_config_contract_without_features(self):
        commit = self.commit(self._config_files())
        output = self.repo / "out" / "release-manifest.json"
        output.parent.mkdir()
        digest = "sha256:" + "a" * 64
        env = {
            "SERVICE": "chat",
            "VERSION": "v1.2.3",
            "COMMIT": commit,
            "IMAGES_JSON": json.dumps({
                "chat-go": {
                    "repository": "ghcr.io/cuhksz-itso-dev/chat-go",
                    "tag": "v1.2.3",
                    "digest": digest,
                }
            }),
            "MIGRATION_DIRECTORY": "",
            "GITHUB_REPOSITORY": "",
            "GH_TOKEN": "",
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_RUN_ID": "",
        }
        argv = ["generate.py", "--output", str(output), "--repo-root", str(self.repo)]
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(sys, "argv", argv):
            manifest.main()
        data = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(data["service"], "chat")
        self.assertEqual(data["commit"], commit)
        self.assertEqual(data["images"]["chat-go"]["digest"], digest)
        self.assertNotIn("features", data)
        self.assertNotIn("tarkRequirement", data)
        config = data["config"]
        for key in ("schema", "defaults", "environments", "sha256"):
            self.assertIn(key, config)
        self.assertEqual(set(config["environments"]), {"dev", "uat", "prod"})
        self.assertEqual(len(config["sha256"]), 64)


if __name__ == "__main__":
    unittest.main()
