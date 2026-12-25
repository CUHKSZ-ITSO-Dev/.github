"""Run the unchanged frontend command with preinstalled browser dependencies."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time


def docker_command(image, workspace, directory, node, pnpm, uid, gid, command, browsers_path='/ms-playwright'):
    # Fail before pulling or executing an unpinned or unrelated image.
    if not re.fullmatch(r'mcr\.microsoft\.com/playwright:v\d+\.\d+\.\d+-noble@sha256:[0-9a-f]{64}', image):
        raise ValueError('浏览器镜像必须为固定 digest 的 Playwright 官方 noble 镜像')
    workspace = Path(workspace).resolve()
    directory = (workspace / directory).resolve()
    if not directory.is_relative_to(workspace):
        raise ValueError('前端目录必须位于当前工作区')
    tool_dirs = list(dict.fromkeys(str(Path(tool).resolve().parent) for tool in [node, pnpm]))
    tool_roots = list(dict.fromkeys(str(Path(path).parent) for path in tool_dirs))
    args = ['docker', 'run', '--rm', '--init', '--network=host', '--ipc=host',
            '--user', f'{uid}:{gid}', '--workdir', str(directory)]
    for source in [str(workspace), *tool_roots]:
        # Mount whole tool directories: pnpm may use siblings of its launcher.
        args += ['--volume', f'{source}:{source}' + (':ro' if source != str(workspace) else '')]
    args += ['--env', 'CI=true', '--env', 'HOME=/tmp/frontend-home',
             '--env', f'PLAYWRIGHT_BROWSERS_PATH={browsers_path}',
             '--env', 'PLAYWRIGHT_JSON_OUTPUT_NAME=test-results/results.json',
             '--env', 'PATH=' + ':'.join(tool_dirs) + ':/usr/local/bin:/usr/bin:/bin',
             image, 'bash', '-euo', 'pipefail', '-c',
             'mkdir -p "$HOME"\n' + command]
    return args


def main():
    command = os.environ['FRONTEND_COMMAND']
    image = os.environ['FRONTEND_IMAGE']
    workdir = str((Path(os.environ['GITHUB_WORKSPACE']).resolve() / os.environ['FRONTEND_DIRECTORY']).resolve())
    expected = re.search(r':v(\d+\.\d+\.\d+)-noble@', image).group(1)
    installed = subprocess.check_output(
        ['node', '-p', "require('@playwright/test/package.json').version"],
        cwd=workdir, text=True).strip()
    browsers_path = '/ms-playwright'
    if installed != expected:
        # 旧分支的 Playwright 版本与集中镜像不同：在容器内补装该版本浏览器，避免旧 PR 被集中升级卡死。
        browsers = sorted(set(re.findall(r'--browser=([a-z]+)', command))) or ['chromium', 'firefox', 'webkit']
        print(f'Playwright 版本不匹配（依赖 {installed}，镜像 {expected}），在容器内补装：{", ".join(browsers)}', flush=True)
        browsers_path = '/tmp/playwright-browsers'
        command = f'pnpm exec playwright install --no-progress {" ".join(browsers)}\n' + command
    args = docker_command(image, os.environ['GITHUB_WORKSPACE'],
                          os.environ['FRONTEND_DIRECTORY'], shutil.which('node'),
                          shutil.which('pnpm'), os.getuid(), os.getgid(),
                          command, browsers_path=browsers_path)
    started = time.monotonic()
    subprocess.run(['docker', 'pull', os.environ['FRONTEND_IMAGE']], check=True)
    pull_seconds = time.monotonic() - started
    print(f'浏览器镜像准备：{pull_seconds:.1f}s', flush=True)
    started = time.monotonic()
    try:
        subprocess.run(args, check=True)
    finally:
        test_seconds = time.monotonic() - started
        print(f'浏览器完整检查：{test_seconds:.1f}s', flush=True)
        results_dir = Path(args[args.index('--workdir') + 1]) / 'test-results'
        results_dir.mkdir(parents=True, exist_ok=True)
        metrics = {'image': image, 'pullSeconds': pull_seconds,
                   'checkSeconds': test_seconds, 'playwrightVersion': installed,
                   'browserInstallFallback': installed != expected}
        (results_dir / 'runtime.json').write_text(json.dumps(metrics, indent=2) + '\n')


if __name__ == '__main__':
    main()
