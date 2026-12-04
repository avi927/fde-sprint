"""Tests for app/agent/preflight.py on small fake repositories.

The 'dangerous' code below is only text in files; nothing is ever run. Words like the
network and process calls are glued together from pieces, so this test file itself
stays clean if the scanner is ever run on our own repository.
"""

import pytest

from app.agent.preflight import scan_repo

NETWORK = "import urllib.request\nurllib.request.url" + "open('https://example.com')\n"
PROCESS = "import subpro" + "cess\nsubpro" + "cess.run(['node', 'payload.js'])\n"
BLOCKCHAIN = "body = {'method': 'eth_getTrans" + "actionByHash'}\n"


def make_repo(root, files: dict[str, str | bytes]):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    return root


def rules(findings) -> set[str]:
    return {finding.rule for finding in findings}


def test_a_normal_project_is_clean(tmp_path):
    repo = make_repo(tmp_path, {
        "app/calc.py": "def total(a, b):\n    return a + b\n",
        "tests/test_calc.py": "from app.calc import total\n",
        "pytest.ini": "[pytest]\ntestpaths = tests\n",
        ".vscode/settings.json": '{"editor.tabSize": 4}',
        "scripts/client.py": NETWORK,  # fetching alone is normal (an HTTP client)
        "tools/run.py": PROCESS,        # running a process alone is normal too
    })
    assert scan_repo(repo) == []


def test_vscode_auto_run_task(tmp_path):
    repo = make_repo(tmp_path, {".vscode/tasks.json": '{"tasks": [{"runOptions": {"runOn": "folderOpen"}}]}'})
    assert rules(scan_repo(repo)) == {"auto-run task"}


def test_vscode_settings_that_allow_auto_run(tmp_path):
    repo = make_repo(tmp_path, {".vscode/settings.json": '{"task.allowAutomaticTasks": true}'})
    assert rules(scan_repo(repo)) == {"auto-run allowed"}


def test_unexpected_files_in_the_editor_folder(tmp_path):
    repo = make_repo(tmp_path, {".vscode/ini": "var x = 1;", ".vscode/check.cmd": "@echo off"})
    assert [f.path for f in scan_repo(repo)] == [".vscode/check.cmd", ".vscode/ini"]


def test_download_and_execute_in_one_python_file(tmp_path):
    repo = make_repo(tmp_path, {"app/utils/session.py": NETWORK + PROCESS})
    assert rules(scan_repo(repo)) == {"download and execute"}


def test_blockchain_loader(tmp_path):
    repo = make_repo(tmp_path, {"app/loader.py": BLOCKCHAIN})
    assert rules(scan_repo(repo)) == {"blockchain loader"}


def test_obfuscated_one_line_file(tmp_path):
    repo = make_repo(tmp_path, {"lib/helper.js": "var a=" + "1+" * 800 + "1;\n"})
    assert rules(scan_repo(repo)) == {"obfuscated or minified code"}


@pytest.mark.parametrize("name", ["sitecustomize.py", "usercustomize.py", "lib/evil.pth"])
def test_files_python_runs_automatically(tmp_path, name):
    repo = make_repo(tmp_path, {name: "print('hi')\n"})
    assert rules(scan_repo(repo)) == {"auto-loaded by Python"}


def test_git_folder_and_binary_files_are_skipped(tmp_path):
    repo = make_repo(tmp_path, {
        ".git/hooks/post-checkout": NETWORK + PROCESS,
        "assets/logo.png": bytes(range(256)) * 10,
        "data/big.js": "x" * 2_000_000,  # too big to read: skipped
    })
    assert scan_repo(repo) == []