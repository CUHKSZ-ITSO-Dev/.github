import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release as lifecycle


def release_state(*, draft: bool, assets: list[dict] | None = None, body: str = "notes") -> dict:
    return {
        "tagName": "v1.2.3",
        "isDraft": draft,
        "isPrerelease": False,
        "body": body,
        "assets": assets or [],
    }


MANIFEST_ASSET = {"name": "release-manifest.json", "size": 123, "state": "uploaded"}


class ReleaseLifecycleTest(unittest.TestCase):
    def assert_fails(self, message: str, func, *args) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit):
            func(*args)
        self.assertIn(message, stderr.getvalue())

    def test_check_allows_draft_release(self):
        lifecycle.check_release(release_state(draft=True), "v1.2.3")

    def test_check_rejects_invalid_tag(self):
        self.assert_fails("标签格式无效", lifecycle.check_release, release_state(draft=True), "1.2.3")

    def test_check_rejects_empty_release_notes(self):
        self.assert_fails("Release notes 不能为空", lifecycle.check_release, release_state(draft=True, body="  "), "v1.2.3")

    def test_check_rejects_published_release_missing_manifest_with_actionable_message(self):
        self.assert_fails(
            "workflow_dispatch",
            lifecycle.check_release,
            release_state(draft=False),
            "v1.2.3",
        )

    def test_check_rejects_tag_mismatch(self):
        state = release_state(draft=True)
        state["tagName"] = "v1.2.4"
        self.assert_fails("Release tag 不一致", lifecycle.check_release, state, "v1.2.3")

    def test_check_rejects_published_release_with_manifest(self):
        self.assert_fails(
            "拒绝覆盖已发布清单",
            lifecycle.check_release,
            release_state(draft=False, assets=[MANIFEST_ASSET]),
            "v1.2.3",
        )

    def test_verify_requires_draft_and_manifest_asset(self):
        lifecycle.verify_draft_asset(release_state(draft=True, assets=[MANIFEST_ASSET]), "v1.2.3")
        self.assert_fails("不是 draft", lifecycle.verify_draft_asset, release_state(draft=False, assets=[MANIFEST_ASSET]), "v1.2.3")
        self.assert_fails("缺少 release-manifest.json", lifecycle.verify_draft_asset, release_state(draft=True), "v1.2.3")

    def test_verify_rejects_empty_or_unfinished_asset(self):
        self.assert_fails(
            "asset 为空",
            lifecycle.verify_draft_asset,
            release_state(draft=True, assets=[{"name": "release-manifest.json", "size": 0, "state": "uploaded"}]),
            "v1.2.3",
        )
        self.assert_fails(
            "size 非法",
            lifecycle.verify_draft_asset,
            release_state(draft=True, assets=[{"name": "release-manifest.json", "size": "bad", "state": "uploaded"}]),
            "v1.2.3",
        )
        self.assert_fails(
            "尚未上传完成",
            lifecycle.verify_draft_asset,
            release_state(draft=True, assets=[{"name": "release-manifest.json", "size": 12, "state": "starter"}]),
            "v1.2.3",
        )

    def test_ensure_draft_release_creates_missing_draft(self):
        with mock.patch.object(
            lifecycle,
            "try_fetch_release",
            side_effect=[None, release_state(draft=True)],
        ), mock.patch.object(lifecycle, "create_draft_release") as create:
            _, created = lifecycle.ensure_draft_release("v1.2.3", "CUHKSZ-ITSO-Dev/Chat")
        self.assertTrue(created)
        create.assert_called_once_with("v1.2.3", "CUHKSZ-ITSO-Dev/Chat")

    def test_ensure_draft_release_uses_existing_draft(self):
        with mock.patch.object(lifecycle, "try_fetch_release", return_value=release_state(draft=True)), \
                mock.patch.object(lifecycle, "create_draft_release") as create:
            _, created = lifecycle.ensure_draft_release("v1.2.3", "CUHKSZ-ITSO-Dev/Chat")
        self.assertFalse(created)
        create.assert_not_called()

    def test_create_draft_release_marks_prerelease(self):
        completed = mock.Mock(returncode=0, stderr="")
        with mock.patch.object(lifecycle.subprocess, "run", return_value=completed) as run:
            lifecycle.create_draft_release("v1.2.3-rc.1", "CUHKSZ-ITSO-Dev/Chat")
        command = run.call_args.args[0]
        self.assertIn("--prerelease", command)
        self.assertIn("--draft", command)
        self.assertIn("--verify-tag", command)

    def test_create_draft_release_keeps_stable_release_non_prerelease(self):
        completed = mock.Mock(returncode=0, stderr="")
        with mock.patch.object(lifecycle.subprocess, "run", return_value=completed) as run:
            lifecycle.create_draft_release("v1.2.3", "CUHKSZ-ITSO-Dev/Chat")
        self.assertNotIn("--prerelease", run.call_args.args[0])

    def test_ensure_draft_release_rejects_published_release(self):
        with mock.patch.object(lifecycle, "try_fetch_release", return_value=release_state(draft=False)), \
                mock.patch.object(lifecycle, "create_draft_release") as create:
            with self.assertRaises(SystemExit):
                lifecycle.ensure_draft_release("v1.2.3", "CUHKSZ-ITSO-Dev/Chat")
        create.assert_not_called()

    def test_upload_asset_rechecks_draft_before_clobber(self):
        with mock.patch.object(lifecycle, "fetch_release", return_value=release_state(draft=False)), \
                mock.patch.object(lifecycle.subprocess, "run") as run:
            with self.assertRaises(SystemExit):
                lifecycle.upload_asset("v1.2.3", "CUHKSZ-ITSO-Dev/Chat", "release-manifest.json")
        run.assert_not_called()

    def test_upload_asset_uploads_only_after_draft_check(self):
        completed = mock.Mock(returncode=0, stderr="")
        with mock.patch.object(lifecycle, "fetch_release", return_value=release_state(draft=True)), \
                mock.patch.object(lifecycle.subprocess, "run", return_value=completed) as run:
            lifecycle.upload_asset("v1.2.3", "CUHKSZ-ITSO-Dev/Chat", "release-manifest.json")
        run.assert_called_once()
        args = run.call_args.args[0]
        self.assertEqual(args[:3], ["gh", "release", "upload"])
        self.assertIn("--clobber", args)

    def test_publish_verifies_draft_then_publishes_and_rechecks_asset(self):
        with mock.patch.object(
            lifecycle,
            "fetch_release",
            side_effect=[
                release_state(draft=True, assets=[MANIFEST_ASSET]),
                release_state(draft=False, assets=[MANIFEST_ASSET]),
            ],
        ) as fetch, mock.patch.object(lifecycle, "publish_draft") as publish:
            lifecycle.publish_release("v1.2.3", "CUHKSZ-ITSO-Dev/Chat")
        self.assertEqual(fetch.call_count, 2)
        publish.assert_called_once_with("v1.2.3", "CUHKSZ-ITSO-Dev/Chat")

    def test_publish_draft_failure_surfaces_error(self):
        draft = release_state(draft=True, assets=[MANIFEST_ASSET])
        failed = mock.Mock(returncode=1, stderr="boom")
        with mock.patch.object(lifecycle, "fetch_release", return_value=draft), \
                mock.patch.object(lifecycle.subprocess, "run", return_value=failed):
            self.assert_fails("发布 draft Release v1.2.3 失败", lifecycle.publish_release, "v1.2.3", "CUHKSZ-ITSO-Dev/Chat")

    def test_main_requires_gh_token(self):
        with mock.patch.dict(lifecycle.os.environ, {"GITHUB_REPOSITORY": "CUHKSZ-ITSO-Dev/Chat", "GH_TOKEN": ""}):
            self.assert_fails("缺少 GH_TOKEN", lifecycle.main, ["check", "--tag", "v1.2.3"])

    def test_publish_refuses_when_manifest_missing(self):
        with mock.patch.object(lifecycle, "fetch_release", return_value=release_state(draft=True)) as fetch, \
                mock.patch.object(lifecycle, "publish_draft") as publish:
            with self.assertRaises(SystemExit):
                lifecycle.publish_release("v1.2.3", "CUHKSZ-ITSO-Dev/Chat")
        self.assertEqual(fetch.call_count, 1)
        publish.assert_not_called()

    def test_next_patch_tag_uses_highest_stable_release(self):
        releases = [
            {"tagName": "v1.27.0", "isDraft": False, "isPrerelease": False},
            {"tagName": "v1.28.2", "isDraft": False, "isPrerelease": False},
            {"tagName": "v1.29.0-rc.1", "isDraft": False, "isPrerelease": True},
            {"tagName": "v9.0.0", "isDraft": True, "isPrerelease": False},
        ]
        self.assertEqual(lifecycle.next_patch_tag(releases), "v1.28.3")

    def test_next_patch_tag_requires_stable_release(self):
        self.assert_fails("没有可用的稳定 Release", lifecycle.next_patch_tag, [{"tagName": "v1.0.0-rc.1", "isPrerelease": True}])

    def test_resolve_tag_uses_explicit_tag_without_creating_tag(self):
        with mock.patch.object(lifecycle, "create_tag") as create:
            self.assertEqual(lifecycle.resolve_tag("v1.2.3", "CUHKSZ-ITSO-Dev/Chat"), "v1.2.3")
        create.assert_not_called()

    def test_resolve_tag_auto_creates_patch_tag_on_main(self):
        with mock.patch.object(lifecycle, "list_releases", return_value=[
            {"tagName": "v1.28.2", "isDraft": False, "isPrerelease": False},
        ]), mock.patch.object(lifecycle, "tag_commit", return_value=None), mock.patch.object(lifecycle, "create_tag") as create, mock.patch.dict(
            lifecycle.os.environ, {"GITHUB_REF": "refs/heads/main", "GITHUB_SHA": "a" * 40},
        ):
            self.assertEqual(lifecycle.resolve_tag("", "CUHKSZ-ITSO-Dev/Chat"), "v1.28.3")
        create.assert_called_once_with("v1.28.3", "CUHKSZ-ITSO-Dev/Chat", "a" * 40)

    def test_resolve_tag_auto_reuses_existing_tag_at_current_commit(self):
        with mock.patch.object(lifecycle, "list_releases", return_value=[
            {"tagName": "v1.28.2", "isDraft": False, "isPrerelease": False},
        ]), mock.patch.object(lifecycle, "tag_commit", return_value="a" * 40), mock.patch.object(lifecycle, "create_tag") as create, mock.patch.dict(
            lifecycle.os.environ, {"GITHUB_REF": "refs/heads/main", "GITHUB_SHA": "a" * 40},
        ):
            self.assertEqual(lifecycle.resolve_tag("", "CUHKSZ-ITSO-Dev/Chat"), "v1.28.3")
        create.assert_not_called()

    def test_resolve_tag_auto_rejects_existing_tag_at_other_commit(self):
        with mock.patch.object(lifecycle, "list_releases", return_value=[
            {"tagName": "v1.28.2", "isDraft": False, "isPrerelease": False},
        ]), mock.patch.object(lifecycle, "tag_commit", return_value="b" * 40), mock.patch.dict(
            lifecycle.os.environ, {"GITHUB_REF": "refs/heads/main", "GITHUB_SHA": "a" * 40},
        ):
            self.assert_fails("已存在但指向", lifecycle.resolve_tag, "", "CUHKSZ-ITSO-Dev/Chat")

    def test_list_releases_normalizes_github_fields(self):
        completed = mock.Mock(returncode=0, stdout='[{"tag_name":"v1.2.3","draft":true,"prerelease":false}]', stderr="")
        with mock.patch.object(lifecycle.subprocess, "run", return_value=completed) as run:
            self.assertEqual(lifecycle.list_releases("CUHKSZ-ITSO-Dev/Chat"), [
                {"tagName": "v1.2.3", "isDraft": True, "isPrerelease": False},
            ])
        self.assertEqual(run.call_args.args[0], ["gh", "api", "repos/CUHKSZ-ITSO-Dev/Chat/releases?per_page=100"])

    def test_resolve_tag_reuses_existing_draft_without_recreating_tag(self):
        releases = [
            {"tagName": "v1.28.2", "isDraft": False, "isPrerelease": False},
            {"tagName": "v1.28.3", "isDraft": True, "isPrerelease": False},
        ]
        with mock.patch.object(lifecycle, "list_releases", return_value=releases), \
                mock.patch.object(lifecycle, "create_tag") as create, mock.patch.dict(
            lifecycle.os.environ, {"GITHUB_REF": "refs/heads/main", "GITHUB_SHA": "a" * 40},
        ):
            self.assertEqual(lifecycle.resolve_tag("", "CUHKSZ-ITSO-Dev/Chat"), "v1.28.3")
        create.assert_not_called()

    def test_resolve_tag_auto_rejects_non_main_ref(self):
        for ref in ("refs/heads/feature", ""):
            with mock.patch.dict(lifecycle.os.environ, {"GITHUB_REF": ref, "GITHUB_SHA": "a" * 40}):
                self.assert_fails("仅支持在 main 上触发", lifecycle.resolve_tag, "", "CUHKSZ-ITSO-Dev/Chat")

    def test_resolve_mode_writes_tag_output(self):
        with mock.patch.object(lifecycle, "resolve_tag", return_value="v1.28.3"), \
                mock.patch.dict(lifecycle.os.environ, {"GH_TOKEN": "token", "GITHUB_REPOSITORY": "CUHKSZ-ITSO-Dev/Chat"}), \
                mock.patch.object(lifecycle, "write_output") as write_output:
            lifecycle.main(["resolve", "--tag", ""])
        write_output.assert_called_once_with("tag", "v1.28.3")

    def test_check_mode_writes_tag_output(self):
        with mock.patch.object(
            lifecycle,
            "ensure_draft_release",
            return_value=(release_state(draft=True), False),
        ), mock.patch.dict(lifecycle.os.environ, {"GH_TOKEN": "token", "GITHUB_REPOSITORY": "CUHKSZ-ITSO-Dev/Chat"}), \
                mock.patch.object(lifecycle, "write_output") as write_output:
            lifecycle.main(["check", "--tag", "v1.2.3"])
        write_output.assert_called_once_with("tag", "v1.2.3")


if __name__ == "__main__":
    unittest.main()
