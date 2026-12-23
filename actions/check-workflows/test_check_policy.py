import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_policy", Path(__file__).with_name("check_policy.py"))
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


class CheckWorkflowPolicyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, rel, content):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_thin_shared_wrapper_is_allowed(self):
        path = self.write(".github/workflows/ci.yml", """\
name: CI
on: pull_request
jobs:
  check:
    name: Check
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/pr-check.yml@main
""")
        self.assertEqual(policy.validate(path, "CUHKSZ-ITSO-Dev/Chat", {}), [])

    def test_inline_run_in_new_workflow_is_rejected(self):
        path = self.write(".github/workflows/new.yml", """\
name: CI
on: pull_request
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
""")
        errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat", {})
        self.assertTrue(any("steps/run/shell" in e for e in errors))
        self.assertTrue(any("共享工作流" in e for e in errors))

    def test_direct_external_action_is_rejected(self):
        path = self.write(".github/workflows/new.yml", """\
name: CI
on: pull_request
jobs:
  check:
    uses: actions/checkout@v7.0.1
""")
        errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat", {})
        self.assertTrue(any("只允许 uses" in e for e in errors))

    def test_legacy_inline_exception_is_allowed(self):
        path = self.write(".github/workflows/release.yml", """\
name: Release
on: release
jobs:
  release:
    steps:
      - run: echo legacy
""")
        old_cwd = os.getcwd()
        os.chdir(self.root)
        try:
            self.assertEqual(policy.validate(Path(".github/workflows/release.yml"), "CUHKSZ-ITSO-Dev/UniAuth", {
                "CUHKSZ-ITSO-Dev/UniAuth": [".github/workflows/release.yml"],
            }), [])
        finally:
            os.chdir(old_cwd)

    def test_cli_rejects_changed_workflow(self):
        path = self.write(".github/workflows/bad.yml", """\
name: Bad
on: pull_request
jobs:
  bad:
    steps:
      - run: echo bad
""")
        files = self.write("files.json", json.dumps([str(path)]))
        env = dict(os.environ, FILES_JSON=str(files), GITHUB_REPOSITORY="CUHKSZ-ITSO-Dev/Chat")
        old = {key: os.environ.get(key) for key in ("FILES_JSON", "GITHUB_REPOSITORY")}
        os.environ.update(env)
        try:
            self.assertNotEqual(policy.main(), 0)
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
