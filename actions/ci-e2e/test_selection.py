import json
from pathlib import Path
import tempfile
import unittest
from selection import select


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
        for path in ['content/manual/zh-CN/02-chat/01-confirm-card.md', 'src/manual/parse.ts',
                     'content/open-platform/en/01-intro.md', 'content/resources/zh-CN/01-models.md',
                     'playwright/helpers/manualDocs.ts']:
            selected, _, lane = self.select_full([path])
            self.assertEqual(lane, 'targeted', path)
            self.assertEqual(set(selected), {*self.config['smoke'], *manual}, path)
        # 手册输入面 + 未映射路径:不确定面扩大,保持真正全量
        selected, _, lane = self.select_full(['content/manual/zh-CN/02-chat/01-confirm-card.md', 'src/pages/NewPage.tsx'])
        self.assertEqual((selected, lane), ([], 'full'))
        # 手册测试文件本身变更:定向该文件
        selected, _, lane = self.select_full(['playwright/manual-figures.spec.ts'])
        self.assertEqual(lane, 'targeted')
        self.assertIn('playwright/manual-figures.spec.ts', selected)

    def test_ui_push_runs_core_without_manual(self):
        selected, _, lane = self.select_full([], event='push')
        self.assertEqual(lane, 'core')
        manual = set(self.config['groups'][1]['tests'])
        self.assertFalse(manual & set(selected))
        self.assertIn('playwright/new.spec.ts', selected)

    def test_other_events_profiles_and_unreliable_evidence_run_full(self):
        for args in [dict(event='workflow_dispatch'), dict(event='merge_group'),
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

class UiImpactTest(unittest.TestCase):
    static = 'pnpm run lint\npnpm run i18n:check\npnpm run build'
    command = static + '\npnpm run test\n'
    unit = 'src/components/ChatMessageArea.scrollFollow.test.tsx'
    spec = 'playwright/chat-virtual-list.spec.ts'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name)
        self.config = json.loads(Path(__file__).with_name('ui.json').read_text())
        self.group = next(g for g in self.config['groups'] if g.get('related'))
        for path in [*self.config['smoke'], *self.group['sources'], *self.group['tests'],
                     self.unit, 'playwright/new.spec.ts', 'src/stores/session.ts']:
            target = self.workspace / path
            target.parent.mkdir(exist_ok=True, parents=True)
            target.touch()

    def browser(self, files):
        return select('pull_request', 'CUHKSZ-ITSO-Dev/UI', 'webkit', True, files,
                      self.config, self.workspace)

    def lint(self, files):
        from selection import ui_unit_command
        return ui_unit_command(files, self.config, self.workspace, self.command)

    def test_message_list_includes_consumers_smoke_and_explicit_specs(self):
        for source in self.group['sources']:
            files = [source, self.unit, 'playwright/new.spec.ts', 'README.md']
            tests, _, lane = self.browser(files)
            self.assertEqual(lane, 'focused')
            self.assertTrue({*self.config['smoke'], 'playwright/new.spec.ts', self.spec,
                             'playwright/widget.spec.ts', 'playwright/chat-export.spec.ts',
                             'playwright/chat-find.spec.ts', 'playwright/chat-streaming.spec.ts',
                             'playwright/sidebar-session-activity.spec.ts',
                             'playwright/session-replay.spec.ts'}.issubset(tests))
            self.assertEqual(self.lint(files)[0], self.static + '\npnpm exec vitest related --run '
                             + ' '.join(sorted([source, self.unit])))

    def test_cross_module_union_preserves_direct_specs_and_fallback(self):
        groups = [group for group in self.config['groups'] if group.get('related')]
        files = ['playwright/new.spec.ts']
        expected = {*files, *self.config['smoke']}
        for group in groups:
            files.extend(group['sources'])
            expected.update(group['tests'])
            for path in group['sources'] + group['tests']:
                target = self.workspace / path
                target.parent.mkdir(exist_ok=True, parents=True)
                target.touch()
            tests, _, lane = self.browser(files)
            self.assertEqual(lane, 'focused')
            self.assertEqual(tests, sorted(expected))
        self.assertEqual(self.browser(files + ['src/router.tsx'])[2], 'core')
        self.assertEqual(self.browser(files + ['content/manual/new.md'])[2], 'full')
        (self.workspace / groups[-1]['tests'][0]).unlink()
        self.assertEqual(self.browser(files)[2], 'full')

    def test_colocated_unit_selection_independent_of_browser_scope(self):
        source = 'src/hooks/useExample.ts'
        unit = 'src/hooks/useExample.test.tsx'
        (self.workspace / 'src/hooks').mkdir()
        (self.workspace / source).touch()
        self.assertIsNone(self.lint([source]))
        (self.workspace / unit).touch()
        guards = {'src/read.test.ts': 'readFileSync(path)',
                  'src/glob.test.ts': 'import.meta.glob("./*")',
                  'src/dynamic.test.tsx': 'import(variable)'}
        for path, text in guards.items():
            (self.workspace / path).write_text(text)
        (self.workspace / 'src/other.test.ts').write_text('import("./other")')
        command, _ = self.lint([source, self.unit])
        self.assertEqual(command.splitlines()[-1].split()[5:], sorted([source, unit, self.unit, *guards]))
        self.assertEqual(self.browser([source])[2], 'core')
        self.assertIsNone(self.lint([source, 'pnpm-lock.yaml']))
        (self.workspace / 'src/$(bad).test.ts').write_text('readFile(path)')
        self.assertIsNone(self.lint([source]))

    def test_targeted_build_parallel_to_unsplit_tests(self):
        from selection import shard_matrix
        for files in [[self.spec], [self.unit], self.group['sources']]:
            command = self.lint(files)[0]
            rows = shard_matrix('CUHKSZ-ITSO-Dev/UI', 'lint', True, 1, command, targeted=True)['include']
            self.assertEqual(rows[1], {'index': 2, 'command': 'pnpm run build'})
            self.assertEqual(rows[0]['command'], command.replace('\npnpm run build', ''))

    def test_tests_alone_keep_build_and_explicit_files(self):
        self.assertEqual(self.lint([self.spec])[0], self.static)
        self.assertEqual(self.lint([self.unit, self.spec])[0], self.static + '\npnpm run test ' + self.unit)
        self.assertEqual(set(self.browser([self.unit, self.spec])[0]), {*self.config['smoke'], self.spec})
        self.assertEqual(set(self.browser([self.unit])[0]), set(self.config['smoke']))

    def test_full_unit_pair_runs_each_static_gate_once_and_shards_only_vitest(self):
        from selection import shard_matrix
        ui = 'CUHKSZ-ITSO-Dev/UI'
        matrix = shard_matrix(ui, 'lint', True, 2, self.command)
        self.assertEqual([f"{row['command']} --shard={row['index']}/2" for row in matrix['include']], [
            'pnpm run lint\npnpm run i18n:check\npnpm run test --shard=1/2',
            'pnpm run build\npnpm run test --shard=2/2',
        ])
        for repo, profile, reliable, count, command in [
                (ui, 'lint', False, 2, self.command), (ui, 'lint', True, 1, self.command),
                (ui, 'lint', True, 3, self.command), (ui, 'lint', True, 2, 'extra\n' + self.command),
                (ui, 'webkit', True, 2, self.command), ('Other/UI', 'lint', True, 2, self.command)]:
            self.assertEqual(shard_matrix(repo, profile, reliable, count, command),
                             {'include': [{'index': i} for i in range(1, count + 1)]})

    def test_unknown_missing_and_mixed_changes_do_not_narrow(self):
        source = self.group['sources'][0]
        for path in ['src/stores/session.ts', 'pnpm-lock.yaml', 'src/no.test.ts',
                     'content/manual/new.md', 'playwright/fixtures/shared.ts', "src/$(true).test.ts"]:
            files = [source, path]
            self.assertIsNone(self.lint(files))
            self.assertIn(self.browser(files)[2], ('core', 'full'))
        (self.workspace / self.spec).unlink()
        self.assertEqual(self.browser([source])[2], 'full')
        self.assertIsNone(self.lint([self.spec]))
        (self.workspace / source).unlink()
        self.assertIsNone(self.lint([source]))
        self.assertEqual(self.browser([source])[2], 'full')

    def test_plan_preserves_full_lint_unless_reliable_ui_pr(self):
        import os
        from unittest.mock import patch
        from selection import main
        for event, reliable, repo, profile in [
                ('pull_request', 'true', 'UI', 'lint'), ('push', 'true', 'UI', 'lint'),
                ('pull_request', 'false', 'UI', 'lint'), ('pull_request', 'true', 'Other', 'lint'),
                ('pull_request', 'true', 'UI', ''), ('pull_request', 'true', 'UI', 'webkit')]:
            out = self.workspace / 'plan'
            out.write_text('')
            browser = profile == 'webkit'
            with patch.dict(os.environ, {
                'GITHUB_REPOSITORY': 'CUHKSZ-ITSO-Dev/' + repo, 'GITHUB_EVENT_NAME': event,
                'PROFILE': profile, 'RELIABLE': reliable, 'FILES_JSON': json.dumps(self.group['sources']),
                'CHECK_COMMAND': 'pnpm run test:e2e --workers=2' if browser else self.command,
                'TEST_SHARDS': '2', 'GITHUB_WORKSPACE': str(self.workspace),
                'GITHUB_OUTPUT': str(out), 'GITHUB_STEP_SUMMARY': str(self.workspace / 'summary'),
            }):
                main()
            result = out.read_text()
            if browser:
                self.assertIn('--workers=1 ', result)
                self.assertIn('shard-count=4', result)
            elif event == 'pull_request' and reliable == 'true' and repo == 'UI' and profile:
                self.assertIn('vitest related --run', result)
                self.assertIn('shard-count=1', result)
            else:
                self.assertIn(self.command, result)
                self.assertIn('shard-count=2', result)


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
        # push/手动事件同样使用 CI 模式，不执行浏览器验收。
        self.assertEqual(selected_command('CUHKSZ-ITSO-Dev/UniAuth', False, paths, [], 'pnpm run check', self.workspace), 'pnpm run check:ci')
        package.write_text('{"scripts": {"check:ci": "true"}}')
        self.assertEqual(selected_command('CUHKSZ-ITSO-Dev/UniAuth', True, paths, [], 'pnpm run check', self.workspace), 'pnpm run check')
        package.write_text('{"scripts": {}}')
        self.assertEqual(selected_command('CUHKSZ-ITSO-Dev/UniAuth', True, paths, [], 'pnpm run check', self.workspace), 'pnpm run check')

    def browser_required_for(self, files, *, repository='CUHKSZ-ITSO-Dev/UniAuth', configured='true',
                             package_scripts=None):
        import os
        from unittest.mock import patch
        from selection import main
        package = self.workspace / 'uniauth-vite/package.json'
        package.write_text(json.dumps({'scripts': package_scripts or {}}))
        output = self.workspace / 'output'
        output.write_text('')
        with patch.dict(os.environ, {
            'GITHUB_REPOSITORY': repository, 'GITHUB_EVENT_NAME': 'pull_request',
            'PROFILE': '', 'RELIABLE': 'true', 'FILES_JSON': json.dumps(files),
            'CHECK_COMMAND': 'pnpm run check\n', 'TEST_SHARDS': '1',
            'BROWSER_ENVIRONMENT': configured,
            'GITHUB_WORKSPACE': str(self.workspace), 'GITHUB_OUTPUT': str(output),
            'GITHUB_STEP_SUMMARY': str(self.workspace / 'summary'),
        }):
            main()
        lines = output.read_text().splitlines()
        return next(line for line in lines if line.startswith('browser-required='))

    def test_browser_environment_follows_policy_and_selected_command(self):
        ci_scripts = {'check:ci': 'node scripts/run-checks.mjs --ci'}
        # 未声明浏览器环境的检查（UI Lint、Gateway、ModelRouter）永不安装浏览器。
        self.assertEqual(self.browser_required_for(['uniauth-vite/src/page.tsx'], configured='false'), 'browser-required=false')
        # 声明了浏览器环境但走 check:ci（静态与构建门禁）时也不安装。
        self.assertEqual(self.browser_required_for(['uniauth-vite/src/page.tsx'], package_scripts=ci_scripts),
                         'browser-required=false')
        self.assertEqual(self.browser_required_for(['.github/workflows/ci.yml'], package_scripts=ci_scripts),
                         'browser-required=false')
        # 旧分支缺少 check:ci 时保留完整命令，需要浏览器环境。
        self.assertEqual(self.browser_required_for(['uniauth-vite/src/page.tsx']), 'browser-required=true')
        self.assertEqual(self.browser_required_for(['docs/规范/前端/README.md']), 'browser-required=true')
        # push 事件使用 check:ci 时同样不安装浏览器。
        import os
        from unittest.mock import patch
        from selection import main
        package = self.workspace / 'uniauth-vite/package.json'
        package.write_text(json.dumps({'scripts': {'check:ci': 'node scripts/run-checks.mjs --ci'}}))
        output = self.workspace / 'output'
        output.write_text('')
        with patch.dict(os.environ, {
            'GITHUB_REPOSITORY': 'CUHKSZ-ITSO-Dev/UniAuth', 'GITHUB_EVENT_NAME': 'push',
            'PROFILE': '', 'RELIABLE': 'false', 'FILES_JSON': '[]',
            'CHECK_COMMAND': 'pnpm run check\n', 'TEST_SHARDS': '1',
            'BROWSER_ENVIRONMENT': 'true',
            'GITHUB_WORKSPACE': str(self.workspace), 'GITHUB_OUTPUT': str(output),
            'GITHUB_STEP_SUMMARY': str(self.workspace / 'summary'),
        }):
            main()
        lines = output.read_text().splitlines()
        self.assertIn('browser-required=false', lines)
        self.assertIn('pnpm run check:ci', lines)
        # 非 UniAuth 仓库声明了浏览器环境（如 UI 浏览器配置）即需要浏览器。
        self.assertEqual(self.browser_required_for(['web/src/a.tsx'], repository='CUHKSZ-ITSO-Dev/UI'),
                         'browser-required=true')

    def test_ci_only_skips_dependencies_only_for_new_registered_runner(self):
        from selection import selected_command
        package = self.workspace / 'uniauth-vite/package.json'
        package.write_text(json.dumps({'scripts': {'check:ci': 'node scripts/run-checks.mjs --ci'}}))
        paths = ['.github/workflows/ci.yml']
        command = selected_command('CUHKSZ-ITSO-Dev/UniAuth', True, paths, [], 'pnpm run check', self.workspace)
        self.assertTrue(command.startswith("echo 'CI 入口"))
        self.assertEqual(selected_command('CUHKSZ-ITSO-Dev/UniAuth', False, paths, [], 'pnpm run check', self.workspace), 'pnpm run check:ci')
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
    def test_ui_full_emits_weighted_command_without_changing_matrix(self):
        import os
        from unittest.mock import patch
        from selection import main
        command = 'pnpm run test:e2e --browser=firefox --workers=2 --forbid-only --reporter=line,json'
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'output'
            with patch.dict(os.environ, {
                'GITHUB_REPOSITORY': 'CUHKSZ-ITSO-Dev/UI', 'GITHUB_EVENT_NAME': 'workflow_dispatch',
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

    def test_ui_push_runs_core_shards_without_weights(self):
        import os
        from unittest.mock import patch
        from selection import main
        command = 'pnpm run test:e2e --browser=chromium --workers=2 --forbid-only --reporter=line,json'
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'playwright').mkdir()
            (Path(tmp) / 'playwright' / 'new.spec.ts').write_text('test fixture')
            output = Path(tmp) / 'output'
            with patch.dict(os.environ, {
                'GITHUB_REPOSITORY': 'CUHKSZ-ITSO-Dev/UI', 'GITHUB_EVENT_NAME': 'push',
                'PROFILE': 'chromium', 'RELIABLE': 'false', 'FILES_JSON': '[]',
                'CHECK_COMMAND': command + '\n', 'TEST_SHARDS': '2',
                'GITHUB_WORKSPACE': tmp, 'GITHUB_OUTPUT': str(output),
                'GITHUB_STEP_SUMMARY': str(Path(tmp) / 'summary'),
            }):
                main()
            lines = output.read_text().splitlines()
            self.assertIn('selection=core', lines)
            self.assertIn('shard-count=4', lines)
            self.assertIn('shard-matrix={"include":[{"index":1},{"index":2},{"index":3},{"index":4}]}', lines)
            self.assertNotIn('PWTEST_SHARD_WEIGHTS', '\n'.join(lines))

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
