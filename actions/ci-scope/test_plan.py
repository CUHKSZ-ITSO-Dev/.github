import subprocess
import tempfile
import unittest
from pathlib import Path

from plan import plan


class ScopeTest(unittest.TestCase):
    def result(self, **kwargs):
        args = dict(event_name='pull_request', event={'pull_request': {'changed_files': 1}},
                    skip_draft=True, outcome='success', changed='false', always='false',
                    files=['README.md'])
        args.update(kwargs)
        return plan(**args)

    def test_unrelated_pr_skips_but_related_and_always_run(self):
        self.assertEqual(self.result()[:2], (False, True))
        self.assertTrue(self.result(changed='true')[0])
        self.assertTrue(self.result(always='true')[0])

    def test_detector_failure_and_missing_outputs_run_conservatively(self):
        for change in [dict(outcome='failure'), dict(changed=''), dict(files=None),
                       dict(files=['README.md', 42])]:
            self.assertEqual(self.result(**change)[:2], (True, False))

    def test_truncated_api_and_missing_count_cannot_skip(self):
        for count in [2, 3000, 3001, None]:
            event = {'pull_request': {'changed_files': count}}
            self.assertEqual(self.result(event=event)[:2], (True, False))

    def test_renames_include_both_paths(self):
        self.assertEqual(self.result(files=['old.py', 'new.py'], changed='true')[:2],
                         (True, True))

    def test_dispatch_queue_and_schedule_run_full(self):
        for event in ['workflow_dispatch', 'merge_group', 'schedule', 'release']:
            self.assertEqual(self.result(event_name=event)[:2], (True, False))

    def test_draft_skip_is_explicit_and_opt_out_works(self):
        event = {'pull_request': {'draft': True, 'changed_files': 1}}
        self.assertFalse(self.result(event=event, outcome='failure')[0])
        self.assertTrue(self.result(event=event, skip_draft=False, changed='true')[0])

    def test_push_filters_remain_compatible(self):
        self.assertEqual(self.result(event_name='push', event={})[:2], (False, True))



class VerifiedPushScopeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name)
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'CI scope test')
        self.git('config', 'user.email', 'ci-scope@example.test')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'core.hooksPath', str(self.workspace / 'no-hooks'))
        (self.workspace / 'old memory.go').write_text('package memory\n', encoding='utf-8')
        (self.workspace / 'README.md').write_text('Initial docs\n', encoding='utf-8')
        self.before = self.commit('Initial files')

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.workspace, text=True).strip()

    def commit(self, message):
        self.git('add', '--all')
        self.git('commit', '-q', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def event(self, after, **overrides):
        push = dict(ref='refs/heads/main', repository={'default_branch': 'main'},
                    before=self.before, after=after, created=False, deleted=False,
                    forced=False)
        push.update(overrides)
        return push

    def result(self, event, files, **overrides):
        args = dict(event_name='push', event=event, skip_draft=True, outcome='success',
                    changed='false', always='false', files=files, verify_push_diff=True,
                    workspace=self.workspace)
        args.update(overrides)
        return plan(**args)

    def multi_commit_push(self):
        (self.workspace / 'first.go').write_text('package memory\n', encoding='utf-8')
        self.commit('Add file in first pushed commit')
        self.git('mv', 'old memory.go', 'new memory.go')
        return self.event(self.commit('Rename file in final pushed commit'))

    def test_verified_push_includes_all_commits_and_both_rename_paths(self):
        event = self.multi_commit_push()
        files = ['new memory.go', 'old memory.go', 'first.go']
        self.assertEqual(self.result(event, files, changed='true')[:3], (True, True, files))

        for missing in files:
            with self.subTest(missing=missing):
                filtered = [file for file in files if file != missing]
                self.assertEqual(self.result(event, filtered)[:3], (True, False, []))

        with self.subTest('unexpected path'):
            self.assertEqual(self.result(event, files + ['unrelated.go'])[:3],
                             (True, False, []))

    def test_unrelated_verified_push_skips(self):
        (self.workspace / 'README.md').write_text('Updated docs\n', encoding='utf-8')
        event = self.event(self.commit('Update docs'))
        files = ['README.md']
        self.assertEqual(self.result(event, files)[:3], (False, True, files))

    def test_invalid_push_evidence_forces_full_even_when_filter_says_unrelated(self):
        event = self.multi_commit_push()
        files = ['new memory.go', 'old memory.go', 'first.go']
        invalid_events = {
            'wrong ref': {'ref': 'refs/heads/topic'},
            'unknown default branch': {'repository': {}},
            'created ref': {'created': True},
            'deleted ref': {'deleted': True},
            'zero before SHA': {'before': '0' * 40},
            'zero after SHA': {'after': '0' * 40},
            'forced update': {'forced': True},
            'unknown update type': {'forced': None},
            'malformed SHA': {'before': 'not-a-commit'},
            'missing Git object': {'before': 'f' * 40},
        }
        for case, overrides in invalid_events.items():
            with self.subTest(case=case):
                self.assertEqual(self.result(event | overrides, files)[:3], (True, False, []))

        for field in ('before', 'after'):
            with self.subTest(missing=field):
                incomplete = {key: value for key, value in event.items() if key != field}
                self.assertEqual(self.result(incomplete, files)[:3], (True, False, []))

        self.assertEqual(self.result(event, files, workspace=None)[:3], (True, False, []))

        with self.subTest('checkout mismatch'):
            self.git('checkout', '-q', '--detach', self.before)
            self.assertEqual(self.result(event, files)[:3], (True, False, []))

    def test_non_fast_forward_push_forces_full_even_with_exact_paths(self):
        (self.workspace / 'left.go').write_text('package memory\n', encoding='utf-8')
        left = self.commit('Create left branch commit')
        self.git('checkout', '-q', '--detach', self.before)
        (self.workspace / 'right.go').write_text('package memory\n', encoding='utf-8')
        right = self.commit('Create unrelated right commit')
        event = self.event(right, before=left)
        self.assertEqual(self.result(event, ['left.go', 'right.go'])[:3], (True, False, []))


if __name__ == '__main__':
    unittest.main()
