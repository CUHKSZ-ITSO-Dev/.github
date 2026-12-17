"""Keep uncertain change detection conservative; never execute candidate code."""
import json
import os
from pathlib import Path
import re
import subprocess


def verified_push_files(event, files, workspace):
    """Check that the filter saw the whole fast-forward push, including removed paths."""
    repository = event.get('repository')
    branch = repository.get('default_branch') if isinstance(repository, dict) else None
    if not branch or event.get('ref') != f'refs/heads/{branch}' or not workspace:
        return False
    if any(event.get(flag) is not False for flag in ('created', 'deleted', 'forced')):
        return False
    before, after = event.get('before'), event.get('after')
    if not all(isinstance(sha, str) and re.fullmatch(r'[0-9a-f]{40}', sha)
               and sha != '0' * 40 for sha in (before, after)):
        return False

    def git(*args):
        return subprocess.check_output(['git', *args], cwd=workspace, stderr=subprocess.DEVNULL)

    try:
        if git('rev-parse', '--verify', 'HEAD').strip() != after.encode('ascii'):
            return False
        git('merge-base', '--is-ancestor', before, after)
        paths = git('diff', '--no-ext-diff', '--no-renames', '--name-only', '-z',
                    before, after, '--').decode('utf-8')
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        return False
    return set(paths.split('\0')[:-1]) == set(files)


def plan(event_name, event, skip_draft, outcome, changed, always, files,
         verify_push_diff=False, workspace=None):
    if event_name == 'pull_request' and skip_draft and event['pull_request'].get('draft'):
        return False, False, [], '草稿 PR'
    if event_name not in ('pull_request', 'push'):
        return True, False, [], '手动、队列或其他事件：完整检查'
    if outcome != 'success':
        return True, False, [], '路径识别失败：完整检查'
    if not isinstance(files, list) or any(not isinstance(f, str) for f in files):
        return True, False, [], '文件列表无效：完整检查'
    # The API is capped at 3000 entries. Renames can produce two paths, so
    # equality is deliberately conservative as well.
    if event_name == 'pull_request':
        count = event['pull_request'].get('changed_files')
        if count is None or count >= 3000 or len(files) < count or len(files) >= 3000:
            return True, False, [], 'PR 文件列表可能不完整：完整检查'
    if changed not in ('true', 'false') or always not in ('true', 'false'):
        return True, False, [], '路径判断缺失：完整检查'
    if event_name == 'push' and verify_push_diff and not verified_push_files(event, files, workspace):
        return True, False, [], '推送差异无法核实：完整检查'
    run = changed == 'true' or always == 'true'
    return run, True, files, '存在相关变更' if run else '无相关变更'


def main():
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
    try:
        files = json.loads(os.environ.get('FILES_JSON', ''))
    except ValueError:
        files = None
    run, reliable, files, reason = plan(
        os.environ['GITHUB_EVENT_NAME'], event, os.environ['SKIP_DRAFT'] == 'true',
        os.environ['FILTER_OUTCOME'], os.environ['CHANGED'], os.environ['ALWAYS'], files,
        verify_push_diff=os.environ.get('VERIFY_PUSH_DIFF') == 'true',
        workspace=os.environ.get('GITHUB_WORKSPACE'))
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write(f'run={str(run).lower()}\nreliable={str(reliable).lower()}\n')
        output.write('files=' + json.dumps(files, ensure_ascii=True) + '\n')
    print(reason)
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
        summary.write(f'### 检查范围\n\n{reason}；识别文件数：{len(files)}。\n')


if __name__ == '__main__':
    main()
