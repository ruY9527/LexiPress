"""v2.2 LocalSchedulerKit 回归测试（BUG-01 / BUG-03）。

覆盖：PowerShell 语法解析、--trigger 与 CLI choices 一致、AutoPush 白名单、
safe.directory、commit 失败不得 push。
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "run_daily.ps1"


@pytest.fixture(scope="module")
def script_text() -> str:
    return SCRIPT.read_text(encoding="utf-8-sig")


def test_powershell_script_parses_with_parser_api():
    """调用 PowerShell 的 [Parser]::ParseFile 做真实语法校验。"""

    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        pytest.skip("本机未找到 PowerShell")
    command = (
        "$tokens = $null; $errors = $null; "
        f"[System.Management.Automation.Language.Parser]::ParseFile('{SCRIPT.as_posix()}', [ref]$tokens, [ref]$errors) | Out-Null; "
        "if ($errors.Count -gt 0) { $errors | ForEach-Object { $_.ToString() }; exit 1 }"
    )
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_trigger_matches_cli_choices(script_text):
    from main import build_parser

    match = re.search(r"\$arguments\s*\+=\s*@\('--trigger',\s*'([^']+)'\)", script_text)
    assert match, "未找到 run_daily.ps1 传给 --trigger 的值"
    trigger = match.group(1)

    parser = build_parser()
    action = next(a for a in parser._actions if "--trigger" in a.option_strings)
    assert trigger in action.choices
    # 实跑参数解析（不执行流水线），确认该组合不会 argparse 报错。
    args = parser.parse_args(["--build-only", "--trigger", trigger])
    assert args.trigger == trigger


def test_autopush_uses_whitelist_and_safe_directory(script_text):
    assert "git add -A" not in script_text
    assert "git push --force" not in script_text
    for required in (
        "safe.directory=$gitSafe",
        "diff --cached --name-only",
        "diff --cached --quiet",
        "data/index.json",
        "data/parsed/",
        "config/feeds.yaml",
        "config/settings.yaml",
    ):
        assert required in script_text

    git_lines = [line for line in script_text.splitlines() if re.search(r"&\s+git\s", line)]
    assert len(git_lines) >= 5
    assert all('-c "safe.directory=$gitSafe"' in line for line in git_lines), git_lines


def test_autopush_never_pushes_after_failed_commit(script_text):
    autopush_at = script_text.index("AutoPush：提交并推送")
    commit_match = re.search(r"&\s+git\s+-c[^\n]*\bcommit\b", script_text[autopush_at:])
    assert commit_match
    commit_at = autopush_at + commit_match.start()
    push_match = re.search(r"&\s+git\s+-c[^\n]*\bpush\b", script_text[commit_at:])
    assert push_match
    push_at = commit_at + push_match.start()
    between = script_text[commit_at:push_at]
    assert "if ($LASTEXITCODE -ne 0)" in between
    assert "else" in between
    assert "已跳过 git push" in between
