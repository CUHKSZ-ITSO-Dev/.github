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

    def test_main_writes_manifest_without_legacy_config(self):
        commit = self.commit({"README.md": "test\n"})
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
        self.assertNotIn("config", data)


if __name__ == "__main__":
    unittest.main()
