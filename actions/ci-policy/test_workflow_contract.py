import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]


class WorkflowContractTest(unittest.TestCase):
    def test_existing_workflow_and_job_names_remain_stable(self):
        identities = json.loads(Path(__file__).with_name('workflow-identities.json').read_text())
        for path, expected in identities.items():
            source = (ROOT / path).read_text()
            self.assertEqual(re.search(r'^name: (.+)$', source, re.M).group(1), expected['name'])
            for job, name in expected['jobs'].items():
                block = re.search(r'^  ' + re.escape(job) + r':\n(.*?)(?=^  \w[^\n]*:|\Z)',
                                  source, re.M | re.S)
                self.assertIsNotNone(block, f'{path}/{job}')
                self.assertEqual(re.search(r'^    name: (.+)$', block.group(1), re.M).group(1), name)

    def test_service_job_only_skips_for_explicit_successful_scope(self):
        source = (ROOT / '.github/workflows/python-uv-redis-rabbitmq-check.yml').read_text()
        predicate = re.search(r'^    if: (.+)$', source, re.M).group(1)
        self.assertIn('!cancelled()', predicate)
        self.assertIn("needs.scope.result != 'success'", predicate)
        self.assertIn("needs.scope.outputs.run != 'false'", predicate)
        # Truth table for the declared contract, including absent outputs.
        for result, run, expected in [('success', 'false', False), ('success', 'true', True),
                                      ('success', '', True), ('failure', '', True),
                                      ('skipped', '', True)]:
            expression = predicate.removeprefix('${{').removesuffix('}}').strip()
            expression = expression.replace('!cancelled()', 'True')
            expression = expression.replace('needs.scope.result', repr(result))
            expression = expression.replace('needs.scope.outputs.run', repr(run))
            expression = expression.replace('&&', ' and ').replace('||', ' or ')
            self.assertEqual(eval(expression, {'__builtins__': {}}, {}), expected)
        cancelled = predicate.removeprefix('${{').removesuffix('}}').strip()
        cancelled = cancelled.replace('!cancelled()', 'False')
        cancelled = cancelled.replace('needs.scope.result', repr('failure'))
        cancelled = cancelled.replace('needs.scope.outputs.run', repr(''))
        cancelled = cancelled.replace('&&', ' and ').replace('||', ' or ')
        self.assertFalse(eval(cancelled, {'__builtins__': {}}, {}))

    def test_release_workflows_verify_draft_manifest_before_publish(self):
        for name in ('release-service.yml', 'release-uniauth.yml', 'release-sandbox.yml'):
            source = (ROOT / '.github/workflows' / name).read_text()
            prepare_at = source.index('mode: prepare')
            upload_at = source.index('mode: upload')
            publish_at = source.index('mode: publish')
            self.assertLess(prepare_at, upload_at)
            self.assertLess(upload_at, publish_at)
            self.assertNotIn('mode: resolve', source)
            self.assertNotIn('mode: check', source)
            self.assertNotIn('mode: verify-asset', source)
            self.assertNotIn('gh release upload', source)
            self.assertNotIn('--clobber', source)

    def test_docker_publication_and_explicit_ref_are_not_path_filtered(self):
        source = (ROOT / '.github/workflows/docker-build-push.yml').read_text()
        self.assertIn("if: github.event_name == 'pull_request' && inputs.push == false && inputs.checkout-ref == ''", source)

    def test_frontend_sharded_evidence_is_split_and_bounded(self):
        source = (ROOT / '.github/workflows/frontend-check.yml').read_text()
        report_at = source.index('      - name: 保存浏览器测试报告')
        evidence_at = source.index('      - name: 保存浏览器失败证据')
        # 证据上传发生在两条执行路径之后，报告先于失败证据。
        self.assertGreater(report_at, source.index('      - name: 执行前端检查'))
        self.assertGreater(report_at, source.index('      - name: 在预装浏览器环境执行完整检查'))
        self.assertGreater(evidence_at, report_at)
        report = source.split('      - name: 保存浏览器测试报告\n', 1)[1].split('      - name:', 1)[0]
        evidence = source.split('      - name: 保存浏览器失败证据\n', 1)[1].split('      - name:', 1)[0]
        # 成功只保留小型 JSON 报告；完整 trace 证据只在失败时上传。
        self.assertIn('test-results/results.json', report)
        self.assertNotIn('playwright-report', report)
        self.assertNotIn('include-hidden-files', report)
        self.assertIn('failure()', evidence)
        self.assertIn('/.playwright/results', evidence)
        self.assertIn('include-hidden-files: true', evidence)
        # 并行分片共用同名制品会冲突，制品名必须带分片序号；取消的运行不上传部分结果。
        for block in [report, evidence]:
            self.assertIn('${{ matrix.index }}', block)
            self.assertIn('!cancelled()', block)
            predicate = re.search(r'^        if: (.+)$', block, re.M).group(1)
            for browser_required, run, expected in [('true', 'true', True), ('false', 'true', False),
                                                    ('', 'true', False), ('true', 'false', False)]:
                expression = predicate.replace('always()', 'True').replace('!cancelled()', 'True').replace('failure()', 'True')
                expression = expression.replace('needs.plan.outputs.browser-required', repr(browser_required))
                expression = expression.replace('needs.plan.outputs.run', repr(run))
                expression = expression.replace('&&', ' and ').replace('||', ' or ')
                self.assertEqual(eval(expression, {'__builtins__': {}}, {}), expected)

    def test_workflow_security_audit_is_central_and_pinned(self):
        source = (ROOT / '.github/workflows/ci-policy-check.yml').read_text()
        self.assertIn('zizmor-x86_64-unknown-linux-gnu.tar.gz', source)
        self.assertIn('sha256sum --check', source)
        self.assertIn('.github/zizmor.yml', source)
        action = (ROOT / 'actions/check-workflows/action.yml').read_text()
        self.assertIn('zizmor-x86_64-unknown-linux-gnu.tar.gz', action)
        self.assertIn('sha256sum --check', action)
        self.assertEqual((ROOT / 'actions/check-workflows/zizmor.yml').read_text(),
                         (ROOT / '.github/zizmor.yml').read_text())

    def test_frontend_browser_steps_require_selected_browser_environment(self):
        source = (ROOT / '.github/workflows/frontend-check.yml').read_text()
        blocks = {}
        for name in ['安装 Playwright 浏览器', '在预装浏览器环境执行完整检查', '执行前端检查']:
            blocks[name] = source.split('      - name: ' + name + '\n', 1)[1].split('      - name:', 1)[0]

        def evaluate(name, **values):
            predicate = re.search(r'^        if: (.+)$', blocks[name], re.M).group(1)
            expression = predicate
            for key, value in values.items():
                expression = expression.replace('needs.plan.outputs.' + key, repr(value))
                expression = expression.replace('steps.policy.outputs.' + key, repr(value))
            expression = expression.replace('&&', ' and ').replace('||', ' or ')
            return eval(expression, {'__builtins__': {}}, {})

        for run in ['true', 'false']:
            for browser_required in ['true', 'false']:
                for image in ['', 'image@sha256:hash']:
                    for browsers in ['', 'chromium']:
                        values = {'run': run, 'browser-required': browser_required,
                                  'playwright-image': image, 'playwright-browsers': browsers}
                        running = run == 'true'
                        browser_run = running and browser_required == 'true'
                        self.assertEqual(evaluate('安装 Playwright 浏览器', **values),
                                         browser_run and browsers != '' and image == '', values)
                        self.assertEqual(evaluate('在预装浏览器环境执行完整检查', **values),
                                         browser_run and image != '', values)
                        self.assertEqual(evaluate('执行前端检查', **values),
                                         running and (not browser_run or image == ''), values)

    def test_frontend_shard_concurrency_and_command_are_matrix_aware(self):
        source = (ROOT / '.github/workflows/frontend-check.yml').read_text()
        # 分片并发组缺少 matrix.index 时并行分片会互相取消。
        self.assertIn('-shard-${{ matrix.index }}', source)
        self.assertIn('matrix: ${{ fromJSON(needs.plan.outputs.index-matrix) }}', source)
        # 分片序号只能通过集中命令尾部的 --shard 注入，且只在多片时追加。
        self.assertIn("--shard={0}/{1}", source)
        self.assertIn("needs.plan.outputs.shard-count != '1'", source)
        # 两条执行路径都必须优先使用矩阵命令，否则矩阵拆分只对原生执行生效。
        native = source.split('      - name: 执行前端检查\n', 1)[1].split('      - name: ', 1)[0]
        container = source.split('      - name: 在预装浏览器环境执行完整检查\n', 1)[1].split('      - name: ', 1)[0]
        for step in [native, container]:
            self.assertIn('steps.params.outputs.command || needs.plan.outputs.command', step)
        # 空执行防护在两条执行路径之后、制品上传之前。
        coverage_at = source.index('      - name: 校验分片执行覆盖')
        self.assertGreater(coverage_at, source.index('      - name: 执行前端检查'))
        self.assertGreater(coverage_at, source.index('      - name: 在预装浏览器环境执行完整检查'))
        self.assertGreater(source.index('      - name: 保存浏览器测试报告'), coverage_at)

    def test_always_paths_are_independent_of_and_predicate(self):
        source = (ROOT / 'actions/ci-scope/action.yml').read_text()
        block = source.split('    - id: always\n', 1)[1].split('    - id: plan\n')[0]
        self.assertNotIn('predicate-quantifier:', block)

    def test_external_actions_are_pinned_and_consistent(self):
        versions = {}
        paths = [*(ROOT / '.github/workflows').glob('*.yml'),
                 *(ROOT / 'actions').glob('*/action.yml')]
        for path in sorted(paths):
            source = path.read_text()
            for match in re.finditer(r'^\s*(?:-\s+)?uses:\s*(\S+)\s*$', source, re.M):
                action = match.group(1)
                if action.startswith(('./', 'CUHKSZ-ITSO-Dev/.github/')):
                    continue
                repo, sep, ref = action.rpartition('@')
                self.assertTrue(sep, f'{path.relative_to(ROOT)} 引用了未指定版本的 Action：{action}')
                self.assertRegex(ref, r'^(?:v\d+|main)$',
                                 f'{path.relative_to(ROOT)} 的 Action 应使用自动更新的主版本标签或 main：{action}')
                versions.setdefault(repo, {}).setdefault(ref, []).append(
                    path.relative_to(ROOT).as_posix())
        self.assertTrue(versions)
        for repo, refs in versions.items():
            self.assertEqual(len(refs), 1, f'{repo} 在多个版本间漂移：{refs}')


if __name__ == '__main__':
    unittest.main()
