import json
from pathlib import Path
import tempfile
import unittest
from selection import select, browser_required


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name)
        self.config = json.loads(Path(__file__).with_name('ui.json').read_text())
        self.preview = self.config['groups'][0]['tests'][0]
        manual = self.config['groups'][1]['tests']
        for path in [*self.config['smoke'], self.preview, 'playwright/new.spec.ts', *manual]:
            file = self.workspace / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('test fixture')

    def select_full(self, files, **kwargs):
        args = dict(event='pull_request', repository='CUHKSZ-ITSO-Dev/UI', profile='webkit',
                    reliable=True, files=files, config=self.config, workspace=self.workspace)
        args.update(kwargs)
        return select(**args)

    def result(self, files, **kwargs):
        return self.select_full(files, **kwargs)[0]

    def test_preview_includes_smoke(self):
        for path in self.config['groups'][0]['sources']:
            self.assertEqual(set(self.result([path])), {*self.config['smoke'], self.preview})

    def test_ui_normative_markdown_preserves_original_selection(self):
        source = self.config['groups'][0]['sources'][0]
        self.assertEqual(self.result([source, 'AGENTS.md']), self.result([source]))

    def test_test_only_change_selects_new_test_and_smoke(self):
        self.assertEqual(set(self.result(['playwright/new.spec.ts'])),
                         {*self.config['smoke'], 'playwright/new.spec.ts'})

    def test_unmapped_changes_run_core_lane_without_manual_specs(self):
        manual = set(self.config['groups'][1]['tests'])
        for path in ['pnpm-lock.yaml', 'src/router.tsx', 'src/index.css', 'src/stores/a.ts',
                     'playwright/fixtures/bootstrapMocks.ts', 'playwright.config.ts', 'src/components/UpdateNotification/AnnouncementCard.tsx',
                     'src/components/UpdateNotification/UpdateNotificationContent.tsx',
                     'src/pages/NewPage.tsx', "x'; touch /tmp/untrusted; '"]:
            selected, _, lane = self.select_full([self.config['groups'][0]['sources'][0], path])
            self.assertEqual(lane, 'core', path)
            self.assertTrue(selected, path)
            self.assertFalse(manual & set(selected), path)
            self.assertIn('playwright/new.spec.ts', selected, path)

    def test_manual_input_changes_keep_true_full_or_target_manual_lane(self):
        manual = set(self.config['groups'][1]['tests'])
        # 手册正文与手册代码变更:定向手册车道 + 冒烟
        for path in ['docs/manual/zh-CN/02-chat/01-confirm-card.md', 'src/manual/parse.ts',
                     'docs/open-platform/en/01-intro.md', 'docs/resources/zh-CN/01-models.md']:
            selected, _, lane = self.select_full([path])
            self.assertEqual(lane, 'targeted', path)
            self.assertEqual(set(selected), {*self.config['smoke'], *manual}, path)
        # 手册输入面 + 未映射路径:不确定面扩大,保持真正全量
        selected, _, lane = self.select_full(['docs/manual/zh-CN/02-chat/01-confirm-card.md', 'src/pages/NewPage.tsx'])
        self.assertEqual((selected, lane), ([], 'full'))
        # 手册测试文件本身变更:定向该文件
        selected, _, lane = self.select_full(['playwright/manual-figures.spec.ts'])
        self.assertEqual(lane, 'targeted')
        self.assertIn('playwright/manual-figures.spec.ts', selected)

    def test_other_events_profiles_and_unreliable_evidence_run_full(self):
        for args in [dict(event='push'), dict(event='workflow_dispatch'), dict(event='merge_group'),
                     dict(profile='lint'), dict(profile=''), dict(repository='Other/UI'),
                     dict(reliable=False)]:
            self.assertEqual(self.result([self.preview], **args), [])
        self.assertEqual(self.result([]), [])

    def test_missing_deleted_or_renamed_test_falls_back_full(self):
        (self.workspace / self.preview).unlink()
        for files in [[self.config['groups'][0]['sources'][0]], [self.preview, 'playwright/new.spec.ts']]:
            selected, _, lane = self.select_full(files)
            self.assertEqual((selected, lane), ([], 'full'), files)

    def test_renamed_source_cannot_hide_unknown_old_path(self):
        # 未映射路径绝不缩小执行面:与已映射来源一起出现时仍按核心车道全量执行
        selected, _, lane = self.select_full(['src/pages/OtherPage.tsx',
                                              self.config['groups'][0]['sources'][0]])
        self.assertEqual(lane, 'core')
        self.assertIn('playwright/new.spec.ts', selected)
        self.assertNotIn('manual-figures', ' '.join(selected))

class UniAuthSelectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name)
        self.config = json.loads(Path(__file__).with_name('uniauth.json').read_text())
        for path in [*self.config['smoke'], *self.config['groups'][0]['tests'], 'tests/ui/new.spec.ts']:
            file = self.workspace / 'uniauth-vite' / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('fixture')

    def result(self, files, **kwargs):
        args = dict(event='pull_request', repository='CUHKSZ-ITSO-Dev/UniAuth', profile='',
                    reliable=True, files=files, config=self.config, workspace=self.workspace)
        args.update(kwargs)
        return select(**args)[0]

    def test_verified_sources_and_changed_specs_include_smoke(self):
        for source in self.config['groups'][0]['sources']:
            self.assertEqual(set(self.result(['uniauth-vite/' + source])),
                             {*self.config['smoke'], *self.config['groups'][0]['tests']})
        self.assertEqual(set(self.result(['uniauth-vite/tests/ui/new.spec.ts'])),
                         {*self.config['smoke'], 'tests/ui/new.spec.ts'})

    def test_shared_unknown_dependencies_and_missing_specs_fallback(self):
        for path in ['src/components/ui/overflowScroll.css', 'src/App.tsx', 'pnpm-lock.yaml',
                     'tests/ui/strict-api-mock.ts', 'src/pages/NewPage/index.tsx', 'playwright.config.ts']:
            self.assertEqual(self.result(['uniauth-vite/' + path]), [], path)
        (self.workspace / 'uniauth-vite' / self.config['groups'][0]['tests'][0]).unlink()
        self.assertEqual(self.result(['uniauth-vite/' + self.config['groups'][0]['sources'][0]]), [])

    def test_ci_mode_uses_reliable_paths_without_shell_injection(self):
        from selection import selected_command
        import shlex
        package = self.workspace / 'uniauth-vite/package.json'
        package.write_text(json.dumps({'scripts': {'check:ci': 'node scripts/run-checks.mjs --ci'}}))
        paths = ["uniauth-vite/src/x'; touch /tmp/untrusted; '.ts"]
        command = selected_command('CUHKSZ-ITSO-Dev/UniAuth', True, paths, [], 'pnpm run check', self.workspace)
        tokens = shlex.split(command)
        self.assertEqual(json.loads(tokens[0].split('=', 1)[1]), paths)
        self.assertEqual(tokens[-3:], ['pnpm', 'run', 'check:ci'])
        self.assertEqual(selected_command('CUHKSZ-ITSO-Dev/UniAuth', False, paths, [], 'pnpm run check', self.workspace), 'pnpm run check')
        package.write_text('{"scripts": {"check:ci": "true"}}')
        self.assertEqual(selected_command('CUHKSZ-ITSO-Dev/UniAuth', True, paths, [], 'pnpm run check', self.workspace), 'pnpm run check')
        package.write_text('{"scripts": {}}')
        self.assertEqual(selected_command('CUHKSZ-ITSO-Dev/UniAuth', True, paths, [], 'pnpm run check', self.workspace), 'pnpm run check')

    def test_docs_skip_browser_install_but_embedded_markdown_does_not(self):
        args = ('pull_request', 'CUHKSZ-ITSO-Dev/UniAuth', True)
        self.assertFalse(browser_required(*args, ['docs/规范/前端/README.md']))
        self.assertTrue(browser_required(*args, ['uniauth-vite/src/help.md']))
        self.assertTrue(browser_required('push', 'CUHKSZ-ITSO-Dev/UniAuth', True, ['README.md']))
        self.assertTrue(browser_required('pull_request', 'CUHKSZ-ITSO-Dev/UniAuth', False, ['README.md']))

    def test_ci_only_skips_dependencies_only_for_new_registered_runner(self):
        from selection import selected_command
        package = self.workspace / 'uniauth-vite/package.json'
        package.write_text(json.dumps({'scripts': {'check:ci': 'node scripts/run-checks.mjs --ci'}}))
        paths = ['.github/workflows/frontend-lint.yml']
        command = selected_command('CUHKSZ-ITSO-Dev/UniAuth', True, paths, [], 'pnpm run check', self.workspace)
        self.assertTrue(command.startswith("echo 'CI 入口"))
        self.assertEqual(selected_command('CUHKSZ-ITSO-Dev/UniAuth', False, paths, [], 'pnpm run check', self.workspace), 'pnpm run check')
        self.assertIn('UNIAUTH_CHECK_PATHS_JSON=', selected_command('CUHKSZ-ITSO-Dev/UniAuth', True,
                      paths + ['uniauth-vite/src/new.ts'], [], 'pnpm run check', self.workspace))


class CoreLaneWorkersTest(unittest.TestCase):
    def test_core_lane_narrows_webkit_workers_only(self):
        import json as j
        import os
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            for f in ['playwright/chat-a.spec.ts', 'playwright/manual-figures.spec.ts',
                      'playwright/product-routes.spec.ts', 'playwright/product-routes/campus-landing.spec.ts',
                      'playwright/theme-toggle.spec.ts']:
                (ws / f).parent.mkdir(parents=True, exist_ok=True)
                (ws / f).write_text('x')
            out = ws / 'out'
            summ = ws / 'sum'
            for profile, expect in [('webkit', '--workers=1'), ('chromium', '--workers=2')]:
                env = dict(os.environ)
                env.update({'GITHUB_REPOSITORY': 'CUHKSZ-ITSO-Dev/UI', 'GITHUB_EVENT_NAME': 'pull_request',
                            'PROFILE': profile, 'RELIABLE': 'true', 'FILES_JSON': j.dumps(['src/pages/X.tsx']),
                            'CHECK_COMMAND': 'pnpm run test:e2e --workers=2 --reporter=line,json',
                            'TEST_SHARDS': '2', 'GITHUB_WORKSPACE': str(ws),
                            'GITHUB_OUTPUT': str(out), 'GITHUB_STEP_SUMMARY': str(summ)})
                out.write_text('')
                r = subprocess.run(['python3', str(Path(__file__).with_name('selection.py'))],
                                   env=env, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                command = out.read_text()
                self.assertIn(expect, command)
                self.assertNotIn('--workers=2 ', command.replace(expect, '')[:90].split('pnpm')[-1] if profile == 'webkit' else 'never')


class ShardPlanTest(unittest.TestCase):
    def test_ui_push_emits_weighted_command_without_changing_matrix(self):
        import os
        from unittest.mock import patch
        from selection import main
        command = 'pnpm run test:e2e --browser=firefox --workers=2 --forbid-only --reporter=line,json'
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'output'
            with patch.dict(os.environ, {
                'GITHUB_REPOSITORY': 'CUHKSZ-ITSO-Dev/UI', 'GITHUB_EVENT_NAME': 'push',
                'PROFILE': 'firefox', 'RELIABLE': 'false', 'FILES_JSON': '[]',
                'CHECK_COMMAND': command + '\n', 'TEST_SHARDS': '2',
                'GITHUB_WORKSPACE': tmp, 'GITHUB_OUTPUT': str(output),
                'GITHUB_STEP_SUMMARY': str(Path(tmp) / 'summary'),
            }):
                main()
            lines = output.read_text().splitlines()
            self.assertIn('PWTEST_SHARD_WEIGHTS=3:5 ' + command, lines)
            self.assertIn('selection=full', lines)
            self.assertIn('shard-count=2', lines)
            self.assertIn('shard-matrix={"include":[{"index":1},{"index":2}]}', lines)

    def test_only_ui_full_browser_pairs_use_weights(self):
        from selection import shard_weights
        config = json.loads(Path(__file__).with_name('ui.json').read_text())
        ui = 'CUHKSZ-ITSO-Dev/UI'
        for profile in ('chromium', 'firefox', 'webkit'):
            self.assertEqual(shard_weights(ui, profile, 'full', 2, config), '3:5')
        for repo, profile, lane, count in [
            (ui, 'lint', 'full', 2), (ui, '', 'full', 2),
            ('Other/UI', 'firefox', 'full', 2),
            (ui, 'firefox', 'targeted', 2), (ui, 'webkit', 'core', 4),
            (ui, 'firefox', 'core', 2), (ui, 'chromium', 'full', 1),
            (ui, 'chromium', 'full', 4),
        ]:
            self.assertIsNone(shard_weights(repo, profile, lane, count, config))
        self.assertIsNone(shard_weights(ui, 'webkit', 'full', 2, {}))
        for weights in ([0, 1], [1, -1], [True, 2], ['1', 2]):
            with self.assertRaises(ValueError):
                shard_weights(ui, 'webkit', 'full', 2, {'full-shard-weights': weights})

    def test_full_run_uses_requested_shards_within_cap(self):
        from selection import shard_count
        self.assertEqual(shard_count('full', [], 1, 4), 1)
        self.assertEqual(shard_count('full', [], 2, 4), 2)
        self.assertEqual(shard_count('full', [], 4, 2), 4)

    def test_core_lane_uses_configured_core_shards(self):
        from selection import shard_count
        self.assertEqual(shard_count('core', ['playwright/a.spec.ts'], 2, 4), 4)
        self.assertEqual(shard_count('core', ['playwright/a.spec.ts'], 2, 3), 3)

    def test_small_targeted_stays_one_shard_large_targeted_splits(self):
        from selection import shard_count
        few = ['playwright/a.spec.ts'] * 3
        many = [f'playwright/{chr(97 + i)}.spec.ts' for i in range(13)]
        self.assertEqual(shard_count('targeted', few, 4, 4), 1)
        self.assertEqual(shard_count('targeted', many, 4, 4), 2)

    def test_invalid_shard_count_fails_closed(self):
        from selection import shard_count
        for requested in [0, 5, -1]:
            with self.assertRaises(ValueError):
                shard_count('full', [], requested, 4)
            with self.assertRaises(ValueError):
                shard_count('core', [], 2, requested)

if __name__ == '__main__':
    unittest.main()
