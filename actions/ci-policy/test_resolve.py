import json
from fnmatch import fnmatchcase
from pathlib import Path
import re
import unittest
from resolve import resolve


class PolicyTest(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads(Path(__file__).with_name('policy.json').read_text())

    def test_cluster_cannot_override_checks_or_hide_new_scripts(self):
        result = resolve('CUHKSZ-ITSO-Dev/Cluster', 'helm-check',
                         {'check-command': 'true', 'changed-paths': 'never/**',
                          'skip-draft-pr': True}, self.policy)
        self.assertIn("python -m unittest discover", result['check-command'])
        for script in ('check_delivery_scopes.py', 'check_release_manifest.py',
                       'check_retention_policy.py', 'check_resource_naming.py',
                       'check_infrastructure_versions.py', 'check_secret_catalog.py'):
            self.assertIn(script, result['check-command'])
        self.assertIn('scripts/**', result['changed-paths'])
        self.assertFalse(result['skip-draft-pr'])
        self.assertNotIn('check_chart_runtime.py', result['check-command'])

    def test_caller_cannot_disable_race_or_replace_preparation(self):
        result = resolve('CUHKSZ-ITSO-Dev/Chat', 'go-test',
                         {'test-flags': '', 'prepare-command': 'true',
                          'changed-paths': 'never/**', 'clean-unused-sdks': False}, self.policy)
        self.assertIn('-race', result['test-flags'])
        self.assertIn('go generate', result['prepare-command'])
        self.assertIn('**/*.go', result['changed-paths'])
        self.assertTrue(result['clean-unused-sdks'])

    def test_push_test_selection_is_an_explicit_chat_setting(self):
        for repo, config in self.policy['repositories'].items():
            if 'go-test' not in config:
                continue
            profiles = config['go-test'].get('profiles') or {'': ''}
            for profile in profiles:
                with self.subTest(repo=repo, profile=profile):
                    expected = repo == 'CUHKSZ-ITSO-Dev/Chat'
                    result = resolve(repo, 'go-test',
                                     {'test-selection-on-push': not expected}, self.policy,
                                     '' if profile == '' else profile)
                    self.assertIs(result['test-selection-on-push'], expected)

    def test_disk_headroom_is_central_and_repository_specific(self):
        for repo, expected in [('Chat', 20), ('open-platform', 20), ('UniAuth', 8)]:
            result = resolve(f'CUHKSZ-ITSO-Dev/{repo}', 'go-test',
                             {'minimum-free-disk-gib': 1, 'clean-unused-sdks': False}, self.policy)
            self.assertEqual(result['minimum-free-disk-gib'], expected)
            self.assertTrue(result['clean-unused-sdks'])

    def test_repository_case_cannot_bypass_policy(self):
        result = resolve('cuhksz-itso-dev/chat', 'go-test', {'test-flags': ''}, self.policy)
        self.assertIn('-race', result['test-flags'])

    def test_every_default_policy_key_reaches_the_workflow(self):
        text = Path(__file__).with_name('action.yml').read_text()
        block = text.split('outputs:', 1)[1].split('runs:', 1)[0]
        declared = set(re.findall(r'^  ([a-z0-9-]+):', block, re.M))
        for kind, config in self.policy['defaults'].items():
            missing = set(config) - declared
            self.assertFalse(missing, f'{kind} 策略键未声明为 action 输出：{missing}')

    def test_database_integration_is_preserved(self):
        result = resolve('CUHKSZ-ITSO-Dev/UniAuth', 'go-test', {}, self.policy)
        for variable in ['FEEDBACK_TEST_LINK', 'QUOTA_POOL_TEST_LINK',
                         'MIGRATION_TEST_DATABASE_URL', 'PGADAPTER_TEST_DATABASE_URL',
                         'UNIAUTH_DATABASE_TEST', 'PSQL_WATCHER_TEST_DATABASE_URL',
                         'DASHBOARD_TEST_DATABASE_URL']:
            self.assertIn(variable, result['prepare-command'])
        self.assertIn('echo "UNIAUTH_DATABASE_TEST=1" >> "$GITHUB_ENV"', result['prepare-command'])
        self.assertIn('-race', result['test-flags'])

    def test_doubao_migration_round_trip_receives_an_isolated_database(self):
        result = resolve('CUHKSZ-ITSO-Dev/Doubao-Speech-Service', 'go-test',
                         {'database-kind': 'none', 'prepare-command': ''}, self.policy)
        self.assertEqual(result['database-kind'], 'postgres')
        self.assertIn('doubao_migration_test_', result['database-name'])
        self.assertIn('DOUBAO_MIGRATION_TEST_DSN', result['prepare-command'])
        self.assertIn('/' + result['database-name'], result['prepare-command'])
        self.assertIn('"$GITHUB_ENV"', result['prepare-command'])
        for path in ['migrations/postgres/**', 'manifest/migrations/**', 'Dockerfile']:
            self.assertIn(path, result['changed-paths'])

    def test_docs_and_rag_are_not_in_shared_pr_policy(self):
        # 两个仓库只复用镜像发布、GitOps 或清理流程，没有共享 PR 检查。
        for repo in ['CUHKSZ-ITSO-Dev/Docs', 'CUHKSZ-ITSO-Dev/rag']:
            self.assertNotIn(repo, self.policy['repositories'])

    def test_all_shared_pr_callers_are_registered(self):
        expected = {
            'CUHKSZ-ITSO-Dev/Chat': {'go-test', 'golangci-lint', 'migration-check', 'migration-files'},
            'CUHKSZ-ITSO-Dev/UniAuth': {'frontend-check', 'go-test', 'golangci-lint',
                                        'migration-check', 'migration-files'},
            'CUHKSZ-ITSO-Dev/open-platform': {'go-test', 'golangci-lint',
                                              'migration-check', 'migration-files'},
            'CUHKSZ-ITSO-Dev/UI': {'frontend-check'},
            'CUHKSZ-ITSO-Dev/doc-intelligence': {'python-uv-check',
                                                 'python-uv-redis-rabbitmq-check'},
            'CUHKSZ-ITSO-Dev/WebSearch': {'python-uv-check'},
            'CUHKSZ-ITSO-Dev/Cluster': {'helm-check'},
            'CUHKSZ-ITSO-Dev/Doubao-Speech-Service': {'go-test', 'migration-files'},
            'CUHKSZ-ITSO-Dev/Gateway': {'golangci-lint', 'frontend-check'},
            'CUHKSZ-ITSO-Dev/ITSM': {'frontend-check'},
            'CUHKSZ-ITSO-Dev/ModelRouter': {'go-test', 'golangci-lint',
                                            'frontend-check', 'python-uv-check'},
            'CUHKSZ-ITSO-Dev/docparse': {'python-uv-check'},
        }
        self.assertEqual({repo: set(kinds) for repo, kinds in self.policy['repositories'].items()},
                         expected)

    def test_new_pr_database_regressions_export_the_prepared_database(self):
        for repo, variables, database in [
            ('UniAuth', ['PSQL_WATCHER_TEST_DATABASE_URL', 'DASHBOARD_TEST_DATABASE_URL'],
             r'\$\{DB\}'),
            ('open-platform', ['BINDINGS_TEST_DATABASE_URL'], 'open_platform_go_test'),
        ]:
            result = resolve(f'CUHKSZ-ITSO-Dev/{repo}', 'go-test',
                             {'prepare-command': 'true'}, self.policy)
            for variable in variables:
                self.assertRegex(result['prepare-command'],
                                 rf'echo "{variable}=postgres(?:ql)?://[^\n]+/{database}\?sslmode=disable" >> "\$GITHUB_ENV"')

    def test_database_version_uses_one_shared_baseline(self):
        uniauth = resolve('CUHKSZ-ITSO-Dev/UniAuth', 'go-test',
                          {'postgres-image': 'postgres:18'}, self.policy)
        other = resolve('CUHKSZ-ITSO-Dev/open-platform', 'go-test', {}, self.policy)
        self.assertEqual(uniauth['postgres-image'], other['postgres-image'])
        self.assertTrue(other['postgres-image'].startswith('postgres:18.6@sha256:'))

    def test_uniauth_lint_uses_the_checked_out_module_toolchain(self):
        result = resolve('CUHKSZ-ITSO-Dev/UniAuth', 'golangci-lint',
                         {'go-version': '1.26.2', 'go-version-file': ''}, self.policy)
        self.assertEqual(result['go-version-file'], 'uniauth-gf/go.mod')

    def test_lint_analysis_timeout_is_central_and_callers_cannot_override(self):
        result = resolve('CUHKSZ-ITSO-Dev/Chat', 'golangci-lint',
                         {'analysis-timeout': '1m'}, self.policy)
        self.assertEqual(result['analysis-timeout'], '10m')

    def test_uniauth_frontend_caller_cannot_skip_build_or_browser_checks(self):
        result = resolve('CUHKSZ-ITSO-Dev/UniAuth', 'frontend-check',
                         {'check-command': 'pnpm run lint', 'node-version': '20',
                          'pnpm-version': '10.15.1', 'playwright-browsers': '',
                          'changed-paths': 'never/**', 'ignored-paths': '**/*'}, self.policy)
        self.assertEqual(result['check-command'].strip(), 'pnpm run check')
        self.assertEqual(result['playwright-browsers'], 'chromium firefox')
        self.assertEqual(result['node-version'], '26.10.0')
        self.assertEqual(result['pnpm-version'], '12.8.1')
        self.assertEqual(result['ignored-paths'], '')
        patterns = result['changed-paths'].splitlines()
        for changed in ['uniauth-vite/src/pages/Dashboard/index.tsx',
                        'docs/规范/前端/README.md', 'docs/规范/manifest.json',
                        'docs/维护手册.md', 'AGENTS.md',
                        '.github/workflows/frontend-lint.yml',
                        '.github/workflows/frontend-build.yml',
                        '.github/frontend-check-contract.json',
                        'scripts/check_frontend_ci_policy.py',
                        'scripts/test_frontend_ci_policy.py']:
            self.assertTrue(any(fnmatchcase(changed, pattern) for pattern in patterns), changed)

    def test_unknown_managed_profile_fails_closed(self):
        with self.assertRaises(ValueError):
            resolve('CUHKSZ-ITSO-Dev/Chat', 'frontend-check', {'check-command': 'true'}, self.policy)

    def test_unmanaged_repository_keeps_existing_behavior(self):
        result = resolve('CUHKSZ-ITSO-Dev/Example', 'frontend-check',
                         {'check-command': 'pnpm run test:e2e', 'node-version': '24'}, self.policy)
        self.assertEqual(result['check-command'], 'pnpm run test:e2e')
        self.assertEqual(result['node-version'], '24')

    def test_ui_profiles_preserve_checks_and_ignore_caller_overrides(self):
        for profile in ['lint', 'chromium', 'firefox', 'webkit']:
            result = resolve('cuhksz-itso-dev/ui', 'frontend-check',
                             {'check-command': 'true', 'node-version': '99',
                              'ignored-paths': '**/*', 'skip-draft-pr': False,
                              'playwright-image': 'example.com/untrusted:latest'},
                             self.policy, profile)
            self.assertEqual(result['node-version'], '24')
            self.assertEqual(result['pnpm-version'], '12.2.1')
            self.assertEqual(result['ignored-paths'], '**/*.md\n.github/workflows/**\n')
            self.assertEqual(result['always-run-paths'], '')
            self.assertTrue(result['skip-draft-pr'])
            if profile == 'lint':
                # test 必须位于最后一行:vitest 分片时 --shard 后缀追加在命令尾,须落在 vitest 上
                self.assertEqual(result['check-command'].splitlines(),
                                 ['pnpm run lint', 'pnpm run i18n:check',
                                  'pnpm run build', 'pnpm run test'])
                self.assertEqual(result['playwright-browsers'], '')
                self.assertEqual(result['playwright-image'], '')
            else:
                self.assertEqual(result['playwright-browsers'], profile)
                self.assertRegex(result['playwright-image'], r'^mcr\.microsoft\.com/playwright:v1\.62\.1-noble@sha256:[0-9a-f]{64}$')
                self.assertEqual(result['check-command'].strip(),
                                 f'pnpm run test:e2e --browser={profile} --workers=2 --forbid-only --reporter=line,json')

    def test_old_ui_entries_keep_full_chromium_and_other_browsers(self):
        for browser in ['chromium', 'firefox', 'webkit', '']:
            result = resolve('CUHKSZ-ITSO-Dev/UI', 'frontend-check',
                             {'playwright-browsers': browser, 'check-command': 'true'}, self.policy)
            self.assertEqual(result['playwright-browsers'], browser)
            if browser == 'chromium':
                self.assertIn('pnpm run lint', result['check-command'])
                self.assertIn('pnpm run build', result['check-command'])
                self.assertEqual(result['check-command'].splitlines()[-1], 'pnpm run test:e2e --workers=2 --forbid-only --reporter=line,json')
            elif browser:
                self.assertEqual(result['check-command'].strip(), f'pnpm run test:e2e --browser={browser} --workers=2 --forbid-only --reporter=line,json')

    def test_unknown_frontend_profiles_fail_closed(self):
        for repo, profile in [('UI', 'unknown'), ('UI', 'legacy-chromium'),
                              ('UniAuth', 'chromium'), ('Example', 'lint')]:
            with self.assertRaises(ValueError):
                resolve(f'CUHKSZ-ITSO-Dev/{repo}', 'frontend-check', {}, self.policy, profile)
        with self.assertRaises(ValueError):
            resolve('CUHKSZ-ITSO-Dev/UI', 'frontend-check',
                    {'playwright-browsers': 'unknown'}, self.policy)

    def test_migration_guards_remain_enabled(self):
        result = resolve('CUHKSZ-ITSO-Dev/open-platform', 'migration-check',
                         {'immutable-migration-files': False, 'full-rollback': False}, self.policy)
        self.assertTrue(result['immutable-migration-files'])
        self.assertTrue(result['full-rollback'])
        self.assertIn('assert_postgres_schema.sql', result['binary-check-command'])

    def test_python_scope_and_execution_are_central(self):
        for kind, command in [
            ('python-uv-check', 'uv run pytest -q -m unit'),
            ('python-uv-redis-rabbitmq-check', 'uv run pytest -q -m "integration and not slow"'),
        ]:
            result = resolve('CUHKSZ-ITSO-Dev/doc-intelligence', kind,
                             {'changed-paths': 'never/**', 'ignored-paths': '**/*',
                              'skip-draft-pr': False, 'check-command': 'true',
                              'sync-command': 'true', 'python-version': '3.13',
                              'env-vars': 'ENABLE_LLM=false'}, self.policy)
            self.assertIn('app/**', result['changed-paths'])
            self.assertIn('**/*.py', result['changed-paths'])
            self.assertEqual(result['ignored-paths'], '')
            self.assertTrue(result['skip-draft-pr'])
            self.assertEqual(result['check-command'], command)
            self.assertEqual(result['sync-command'], 'uv sync --dev --frozen')
            self.assertEqual(result['python-version'], '3.13')
            self.assertIn('ENABLE_LLM=false', result['env-vars'])

    def test_unmanaged_python_callers_keep_their_scope(self):
        result = resolve('Example/Python', 'python-uv-check',
                         {'changed-paths': 'src/**', 'check-command': 'uv run pytest'}, self.policy)
        self.assertEqual(result['changed-paths'], 'src/**')
        self.assertEqual(result['check-command'], 'uv run pytest')

    def test_websearch_exclusions_use_or_with_excludes(self):
        result = resolve('CUHKSZ-ITSO-Dev/WebSearch', 'python-uv-check', {}, self.policy)
        self.assertEqual(result['predicate-quantifier'], 'some-with-excludes')
        self.assertIn('docs/**', result['ignored-paths'])


    def test_every_managed_check_resolves_without_legacy_inputs(self):
        required = {
            'go-test': ['working-directory', 'changed-paths'],
            'golangci-lint': ['working-directory', 'golangci-version', 'changed-paths'],
            'frontend-check': ['working-directory', 'node-version', 'pnpm-version', 'check-command'],
            'migration-check': ['working-directory', 'migrate-version'],
            'python-uv-check': ['python-version', 'sync-command', 'check-command', 'changed-paths'],
            'python-uv-redis-rabbitmq-check': ['python-version', 'sync-command', 'check-command', 'changed-paths'],
            'helm-check': ['helm-version', 'check-command'],
        }
        for repo, kinds in self.policy['repositories'].items():
            for kind, config in kinds.items():
                if kind == 'migration-files':
                    continue
                with self.subTest(repo=repo, kind=kind):
                    profiles = config.get('profiles') or {'': None}
                    for profile in profiles:
                        if profile == 'legacy-chromium':
                            continue
                        result = resolve(repo, kind, {}, self.policy, profile)
                        for key in required[kind]:
                            self.assertTrue(result.get(key), f'{repo}/{kind}/{profile} 缺少 {key}')

    def test_gateway_and_itsm_frontends_are_central(self):
        for profile, directory in [('login-page', 'resource/template/login-page'),
                                   ('login-legacy', 'resource/template/login-legacy')]:
            result = resolve('CUHKSZ-ITSO-Dev/Gateway', 'frontend-check',
                             {'working-directory': 'other', 'check-command': 'true',
                              'node-version': '20'}, self.policy, profile)
            self.assertEqual(result['working-directory'], directory)
            self.assertEqual(result['node-version'], '22')
            self.assertEqual(result['install-command'], 'npm ci')
            self.assertIn('PARCEL_WORKERS=0 npm run build', result['check-command'])
        lint = resolve('CUHKSZ-ITSO-Dev/Gateway', 'golangci-lint',
                       {'changed-paths': 'never/**', 'golangci-version': 'v1'}, self.policy)
        self.assertIn('.github/workflows/lint.yml', lint['changed-paths'])
        self.assertEqual(lint['golangci-version'], 'v2.14.0')
        itsm = resolve('CUHKSZ-ITSO-Dev/ITSM', 'frontend-check',
                       {'check-command': 'true', 'changed-paths': 'never/**',
                        'playwright-browsers': '', 'node-version': '20'}, self.policy)
        self.assertEqual(itsm['working-directory'], 'frontend')
        self.assertEqual(itsm['playwright-browsers'], 'chromium')
        self.assertEqual(itsm['node-version'], '26')
        self.assertIn('GOTOOLCHAIN=auto go -C .. test -race ./...', itsm['check-command'])

    def test_modelrouter_profiles_by_invocation(self):
        for profile, directory, flags in [
            ('dashboard', 'dashboard/backend', '-timeout 30m'),
            ('operator', 'deploy/operator', '-timeout 15m'),
            ('router', 'src/semantic-router', '-timeout 30m'),
        ]:
            result = resolve('CUHKSZ-ITSO-Dev/ModelRouter', 'go-test',
                             {'working-directory': 'other', 'test-flags': 'true',
                              'changed-paths': 'never/**'}, self.policy, profile)
            self.assertEqual(result['working-directory'], directory)
            self.assertEqual(result['test-flags'], flags)
            self.assertNotEqual(result['changed-paths'], 'never/**')
        for profile, directory in [('router', 'src/semantic-router'),
                                   ('dashboard', 'dashboard/backend')]:
            result = resolve('CUHKSZ-ITSO-Dev/ModelRouter', 'golangci-lint',
                             {'working-directory': 'other', 'changed-paths': 'never/**'},
                             self.policy, profile)
            self.assertEqual(result['working-directory'], directory)
            self.assertNotEqual(result['changed-paths'], 'never/**')
        frontend = resolve('CUHKSZ-ITSO-Dev/ModelRouter', 'frontend-check',
                           {'check-command': 'true', 'working-directory': 'other'}, self.policy)
        self.assertEqual(frontend['working-directory'], 'dashboard/frontend')
        self.assertEqual(frontend['package-manager'], 'npm')
        self.assertIn('npm run lint', frontend['check-command'])
        python = resolve('CUHKSZ-ITSO-Dev/ModelRouter', 'python-uv-check',
                         {'check-command': 'true', 'python-version': '3.10',
                          'changed-paths': 'never/**'}, self.policy)
        self.assertEqual(python['working-directory'], 'src/vllm-sr')
        self.assertEqual(python['python-version'], '3.12')
        self.assertEqual(python['check-command'].strip(), 'uv run pytest -q')

    def test_docparse_lint_and_two_python_test_builds_are_central(self):
        for profile, marker in [('lint', 'ruff check'),
                                ('test-freethreaded', '3.14+freethreaded'),
                                ('test-default', 'uv venv --python 3.14')]:
            result = resolve('CUHKSZ-ITSO-Dev/docparse', 'python-uv-check',
                             {'check-command': 'true', 'sync-command': 'true',
                              'changed-paths': 'never/**'}, self.policy, profile)
            text = result['check-command'] + result['sync-command']
            self.assertIn(marker, text)
            self.assertNotEqual(result['changed-paths'], 'never/**')
        with self.assertRaises(ValueError):
            resolve('CUHKSZ-ITSO-Dev/docparse', 'python-uv-check', {}, self.policy, 'unknown')
        with self.assertRaises(ValueError):
            resolve('CUHKSZ-ITSO-Dev/Gateway', 'frontend-check', {}, self.policy, 'unknown')

    def test_legacy_branches_without_profile_keep_old_behavior(self):
        result = resolve('CUHKSZ-ITSO-Dev/Gateway', 'frontend-check',
                         {'working-directory': 'legacy', 'check-command': 'true'}, self.policy)
        self.assertEqual(result['working-directory'], 'legacy')
        self.assertEqual(result['check-command'], 'true')


if __name__ == '__main__':
    unittest.main()
