"""Select verified frontend test groups, falling back to the existing full command."""
import json
import os
from pathlib import Path
import re
import shlex
from uuid import uuid4

UI_SPEC = r'playwright/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.spec\.ts'


def matches_group(path, group):
    """sources 里以 / 结尾的条目按目录前缀匹配,其余按精确路径匹配。"""
    return any(path.startswith(source) if source.endswith('/') else path == source
               for source in group['sources'])


def manual_related(files, config, prefix):
    """变更是否触及手册测试的输入面:手册正文、手册解析/示例图代码或手册测试本身。"""
    for group in config.get('groups', []):
        if not group.get('manual'):
            continue
        for original_path in files:
            path = original_path.removeprefix(prefix) if prefix else original_path
            if matches_group(path, group):
                return True
    return any(re.fullmatch(config.get('test-pattern', UI_SPEC),
                            original_path.removeprefix(prefix) if prefix else original_path) and
               (original_path.rsplit('/', 1)[-1].startswith('manual-'))
               for original_path in files)


def core_specs(config, workspace):
    """工作区内全部非手册浏览器用例,按相对路径排序。"""
    root = workspace / 'playwright'
    pattern = re.compile(config.get('manual-test-pattern', r'(?:^|/)manual-[^/]*\.spec\.ts$'))
    return sorted(path.relative_to(workspace).as_posix()
                  for path in root.rglob('*.spec.ts')
                  if not pattern.search(path.relative_to(workspace).as_posix()))


def unit_file(path):
    return re.fullmatch(r'src/(?:[\w-]+/)*[\w-][\w.-]*\.test\.tsx?', path)


def indirect_tests(workspace):
    # Filesystem reads and computed imports may bypass the Vite dependency graph.
    pattern = re.compile(r"""readFile|import\.meta\.glob|(?<![\w.])import\s*\(\s*[^\s)'"]""")
    for test in (workspace / 'src').rglob('*.test.ts*'):
        if test.suffix not in ('.ts', '.tsx'):
            continue
        if test.is_symlink() or not test.is_file():
            raise ValueError('Cannot inspect test source')
        if pattern.search(test.read_text(encoding='utf-8')):
            yield test.relative_to(workspace).as_posix()


def colocated_tests(path, workspace):
    if not re.fullmatch(r'src/(?:components|hooks|pages)/(?:[\w-]+/)*[\w-]+\.tsx?', path):
        return []
    source = workspace / path
    return [source.with_suffix(ext).relative_to(workspace).as_posix()
            for ext in ('.test.ts', '.test.tsx') if source.with_suffix(ext).is_file()]


def ui_unit_command(files, config, workspace, command):
    """Only narrow the last Vitest command for existing, verified PR inputs."""
    prefix, sep, last = command.rstrip().rpartition('\n')
    if not sep or last != 'pnpm run test' or manual_related(files, config, ''):
        return None
    sources = {path for group in config['groups'] if group.get('related')
               for path in group['sources']}
    units = []
    related = False
    has_spec = False
    for path in files:
        if path.endswith('.md') and not path.startswith(('src/', 'public/')):
            continue
        if unit_file(path):
            units.append(path)
        elif re.fullmatch(UI_SPEC, path):
            has_spec = True
        else:
            companions = colocated_tests(path, workspace)
            if path not in sources and not companions:
                return None
            related = True
            units.extend([path, *companions])
        if not (workspace / path).is_file():
            return None
    # Playwright specs are outside the UI Vitest include glob. With only
    # standalone specs changed, the browser profiles exercise those files.
    if not units:
        return (prefix, '仅浏览器测试变更，无单测输入') if has_spec else None
    if related:
        try:
            guards = list(indirect_tests(workspace))
        except (OSError, ValueError):
            return None
        if not all(map(unit_file, guards)):
            return None
        units.extend(guards)
    runner = 'pnpm exec vitest related --run' if related else last
    return prefix + '\n' + runner + ' ' + shlex.join(sorted(set(units))), '定向单测'


def shard_matrix(repository, profile, reliable, count, command, targeted=False):
    # Only split the known, independent UI gates. Keep the complete command
    # as the fallback for other profiles, policy changes and older workflows.
    steps = command.splitlines()
    # A single targeted Vitest run can execute alongside a separate build.
    ui_lint = reliable and repository.casefold() == 'cuhksz-itso-dev/ui' and profile == 'lint'
    if (ui_lint and targeted and count == 1
            and steps[:3] == ['pnpm run lint', 'pnpm run i18n:check', 'pnpm run build']):
        return {'include': [
            {'index': 1, 'command': '\n'.join(steps[:2] + steps[3:])},
            {'index': 2, 'command': steps[2]},
        ]}
    if (ui_lint and count == 2 and steps == ['pnpm run lint', 'pnpm run i18n:check',
                                             'pnpm run build', 'pnpm run test']):
        return {'include': [
            {'index': 1, 'command': '\n'.join([steps[0], steps[1], steps[3]])},
            {'index': 2, 'command': '\n'.join(steps[2:])},
        ]}
    return {'include': [{'index': index} for index in range(1, count + 1)]}


def select(event, repository, profile, reliable, files, config, workspace):
    expected_repository = config.get('repository', 'cuhksz-itso-dev/ui').casefold()
    profiles = config.get('profiles', ('chromium', 'firefox', 'webkit'))
    prefix = config.get('path-prefix', '')
    is_ui = repository.casefold() == expected_repository and profile in profiles
    fallback = None
    if event != 'pull_request' or not reliable:
        fallback = '非 PR 或变更证据不足:全量 E2E'
    elif not is_ui:
        fallback = '未配置经过验证的映射:全量 E2E'
    elif not files:
        fallback = '变更列表为空:全量 E2E'
    if fallback is None:
        tests = set(config['smoke'])
        groups = set()
        focused = False
        unit_only_input = False
        for original_path in files:
            path = original_path.removeprefix(prefix) if prefix else original_path
            documentation = original_path.endswith('.md') and not (prefix and path.startswith(('src/', 'public/')))
            matched = False
            for group in config['groups']:
                if matches_group(path, group):
                    if group.get('related'):
                        if not (workspace / path).is_file():
                            return [], '变更源码缺失:全量 E2E', 'full'
                        focused = True
                    tests.update(group['tests'])
                    groups.add(group['name'])
                    matched = True
            if re.fullmatch(config.get('test-pattern', UI_SPEC), path):
                tests.add(path)
                matched = True
            if (not matched and repository.casefold() == 'cuhksz-itso-dev/ui'
                    and unit_file(path) and (workspace / path).is_file()):
                unit_only_input = True
                continue
            if not matched and (original_path.startswith('.github/workflows/') or documentation
                                or (prefix and original_path == 'AGENTS.md')):
                continue
            if not matched:
                fallback = f'未映射路径 {path!r}'
                break
        if fallback is None:
            if (focused or unit_only_input) and manual_related(files, config, prefix):
                return [], '手册与其他模块同时变更:全量 E2E', 'full'
            # Old branches, renamed/deleted tests and incomplete mappings cannot turn
            # into an empty green run. A missing file means the full suite is required.
            if any(not (workspace / prefix / path).is_file() for path in tests):
                fallback = '选中用例不存在'
            else:
                lane = 'focused' if focused else 'targeted'
                return sorted(tests), '定向 E2E + ' + config.get('smoke-name', '应用壳冒烟') + '：' + ', '.join(sorted(groups) or ['测试文件变更']), lane
    # 手册视觉用例约占全量时长六成,且输入面可枚举(手册正文与 src/manual)。
    # 仅"变更已知但未映射"一种回退进核心车道:选中缺失、证据不足等不确定情形保持真全量;
    # 未触及手册输入面时按正向清单执行核心套件,触及或非 PR 事件保持真正全量。
    unmapped = fallback is not None and fallback.startswith('未映射路径')
    has_manual_lane = any(group.get('manual') for group in config.get('groups', []))
    if (unmapped and has_manual_lane and event == 'pull_request' and reliable and files and is_ui
            and not manual_related(files, config, prefix)):
        core = core_specs(config, workspace)
        if core:
            return core, fallback + ':核心 E2E(手册视觉用例不随本轮执行)', 'core'
    return [], fallback + ':全量 E2E', 'full'


def ci_only(files):
    return bool(files) and all(path.startswith('.github/') or path in (
        'scripts/check_frontend_ci_policy.py', 'scripts/test_frontend_ci_policy.py') for path in files)


def browser_required(event, repository, reliable, files):
    # Normative documents still run static gates, but do not need a browser install.
    def static_only(path):
        return (path.startswith('.github/') or
                path in ('scripts/check_frontend_ci_policy.py', 'scripts/test_frontend_ci_policy.py') or
                (path.endswith('.md') and not path.startswith(('uniauth-vite/src/', 'uniauth-vite/public/'))) or
                path == 'AGENTS.md')

    return not (repository.casefold() == 'cuhksz-itso-dev/uniauth' and
                event == 'pull_request' and reliable and files and all(map(static_only, files)))


def selected_command(repository, reliable, files, tests, command, workspace):
    if repository.casefold() == 'cuhksz-itso-dev/uniauth':
        package = workspace / 'uniauth-vite/package.json'
        # Older branches have no CI mode; preserve their full command.
        if reliable and package.is_file() and json.loads(package.read_text()).get('scripts', {}).get('check:ci') == 'node scripts/run-checks.mjs --ci':
            if ci_only(files):
                return "echo 'CI 入口已由前置配置契约和公共工作流语法检查验证。'"
            return ('UNIAUTH_CHECK_PATHS_JSON=' + shlex.quote(json.dumps(files)) +
                    ' UNIAUTH_UI_TESTS_JSON=' + shlex.quote(json.dumps(tests)) + ' pnpm run check:ci')
        return command
    if tests:
        return command.rstrip() + ' ' + ' '.join(
            shlex.quote(r'(^|/)' + re.escape(path) + '$') for path in tests) + '\n'
    return command


MAX_SHARDS = 4


def shard_count(lane, tests, requested, core_requested):
    """定向小用例集单片执行;核心套件与全量按各自配置分片,避免小用例集空转和分片空执行。"""
    if not 1 <= requested <= MAX_SHARDS:
        raise ValueError(f'分片数必须位于 1 到 {MAX_SHARDS}:{requested}')
    if not 1 <= core_requested <= MAX_SHARDS:
        raise ValueError(f'核心套件分片数必须位于 1 到 {MAX_SHARDS}:{core_requested}')
    if lane == 'targeted':
        return 1 if len(tests) <= 4 else 2
    if lane in ('core', 'focused'):
        return core_requested
    return requested


def shard_weights(repository, profile, lane, count, config):
    # 全量前半段集中手册视觉测试。只调整 Playwright 自身的分片边界，
    # 片数变化时恢复等分，避免权重与 --shard 的分母不匹配。
    if (repository.casefold() != 'cuhksz-itso-dev/ui' or lane != 'full'
            or profile not in ('chromium', 'firefox', 'webkit') or count < 2):
        return None
    weights = config.get('full-shard-weights', [])
    if len(weights) != count:
        return None
    if not all(type(weight) is int and weight > 0 for weight in weights):
        raise ValueError('全量分片权重必须为正整数')
    return ':'.join(map(str, weights))


def main():
    repository = os.environ['GITHUB_REPOSITORY']
    config_name = 'uniauth.json' if repository.casefold() == 'cuhksz-itso-dev/uniauth' else 'ui.json'
    config = json.loads(Path(__file__).with_name(config_name).read_text())
    files = json.loads(os.environ['FILES_JSON'])
    workspace = Path(os.environ['GITHUB_WORKSPACE'])
    tests, reason, lane = select(os.environ['GITHUB_EVENT_NAME'], repository,
                                 os.environ['PROFILE'], os.environ['RELIABLE'] == 'true',
                                 files, config, workspace)
    reliable = os.environ['RELIABLE'] == 'true' and os.environ['GITHUB_EVENT_NAME'] == 'pull_request'
    command = selected_command(repository, reliable, files, tests, os.environ['CHECK_COMMAND'], workspace)
    if repository.casefold() == 'cuhksz-itso-dev/ui' and os.environ['PROFILE'] == 'lint':
        selected = ui_unit_command(files, config, workspace, command) if reliable else None
        if selected:
            command, reason = selected
            lane = 'targeted'
            reason += '，保留静态检查、国际化和构建'
        else:
            reason = '按原配置执行全部单测'
    # 核心车道剔除了手册用例,也就失去了它们空转等待提供的 CPU 余量:双 worker 持续满负载时,
    # 滚动帧率、画布交互这类渲染性能敏感用例在 WebKit 上饥饿超时(首轮实测两片独立失败)。
    # 全量车道的手册用例天然提供余量,不受影响;核心车道按配置对指定浏览器收窄 worker 数。
    if lane in ('core', 'focused'):
        workers = config.get('core-workers', {}).get(os.environ['PROFILE'])
        if workers:
            command = re.sub(r'--workers=\d+', f'--workers={workers}', command)
    ci_without_dependencies = reliable and repository.casefold() == 'cuhksz-itso-dev/uniauth' and ci_only(files) and command.startswith("echo 'CI 入口")
    needs_browser = browser_required(os.environ['GITHUB_EVENT_NAME'], repository, reliable, files)
    legacy_uniauth = repository.casefold() == 'cuhksz-itso-dev/uniauth' and not command.endswith('pnpm run check:ci')
    count = shard_count(lane, tests, int(os.environ.get('TEST_SHARDS') or '1'),
                        int(config.get('core-shards') or MAX_SHARDS))
    weights = shard_weights(repository, os.environ['PROFILE'], lane, count, config)
    if weights:
        command = f'PWTEST_SHARD_WEIGHTS={weights} {command}'
        reason += f'，Playwright 分片权重 {weights}'
    delimiter = 'command_' + uuid4().hex
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write('dependencies-required=' + str(not ci_without_dependencies).lower() + '\n')
        output.write('browser-required=' + str(not ci_without_dependencies and (needs_browser or legacy_uniauth)).lower() + '\n')
        output.write(f'command<<{delimiter}\n{command.rstrip()}\n{delimiter}\n')
        output.write('selection=' + {'targeted': 'selected'}.get(lane, lane) + '\n')
        output.write(f'shard-count={count}\n')
        matrix = shard_matrix(repository, os.environ['PROFILE'], reliable, count, command,
                              targeted=lane == 'targeted' and os.environ['PROFILE'] == 'lint')
        output.write('shard-matrix=' + json.dumps(matrix, separators=(',', ':')) + '\n')
    print(reason)
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
        title = '前端检查范围' if os.environ['PROFILE'] == 'lint' else '浏览器用例选择'
        summary.write(f'### {title}\n\n' + reason.replace('\n', ' ') + '\n\n')
        summary.write('```json\n' + json.dumps(tests, ensure_ascii=True, indent=2) + '\n```\n')


if __name__ == '__main__':
    main()
