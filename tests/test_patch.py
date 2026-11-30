"""Unit tests for app/agent/patch.py (no LLM, no network)."""

import pytest

from app.agent.patch import (
    Edit, FixProposal, PatchError, apply_edits, build_patch, changed_line_count, make_diff,
)

SOURCE = '''def total(items):
    result = 0
    for item in items:
        result += item
    return result - 1
'''


def proposal(*edits: Edit, file: str = "app/calc.py") -> FixProposal:
    return FixProposal(file=file, edits=list(edits), explanation="remove the - 1", confidence="high")


FIX = Edit(old="    return result - 1\n", new="    return result\n")


def test_good_fix_gives_a_small_diff():
    patch = build_patch(proposal(FIX), SOURCE)
    assert "-    return result - 1" in patch.diff
    assert "+    return result" in patch.diff
    assert patch.diff.startswith("--- a/app/calc.py\n+++ b/app/calc.py")
    assert patch.changed_lines == 2
    assert patch.after.endswith("    return result\n")


def test_old_text_must_exist():
    with pytest.raises(PatchError, match="not found"):
        apply_edits(SOURCE, [Edit(old="return result + 1", new="return result")])


def test_old_text_must_be_unique():
    with pytest.raises(PatchError, match="appears 3 times"):
        apply_edits(SOURCE, [Edit(old="result", new="value")])


def test_edit_that_changes_nothing_is_rejected():
    with pytest.raises(PatchError, match="changes nothing"):
        apply_edits(SOURCE, [Edit(old="return", new="return")])


def test_tests_folder_is_never_patched():
    with pytest.raises(PatchError) as error:
        build_patch(proposal(FIX, file="tests/test_calc.py"), SOURCE)
    assert any("may not change" in problem for problem in error.value.problems)


def test_path_escape_is_rejected():
    with pytest.raises(PatchError, match="Unsafe path"):
        build_patch(proposal(FIX, file="app/../tests/test_calc.py"), SOURCE)


def test_broken_python_is_rejected():
    broken = Edit(old="    return result - 1\n", new="    return result -\n")
    with pytest.raises(PatchError, match="not valid Python"):
        build_patch(proposal(broken), SOURCE)


def test_big_changes_are_rejected():
    many = "\n".join(f"x{n} = {n}" for n in range(30)) + "\n"
    big = Edit(old="    return result - 1\n", new="    return result\n" + many)
    with pytest.raises(PatchError, match="limit is 20"):
        build_patch(proposal(big), SOURCE)


def test_changed_line_count_ignores_file_headers():
    diff = make_diff("app/x.py", "a = 1\n", "a = 2\n")
    assert changed_line_count(diff) == 2




def test_windows_line_endings_are_matched_and_kept():
    windows = SOURCE.replace("\n", "\r\n")
    patch = build_patch(proposal(FIX), windows)  # the model writes \n, the file has \r\n
    assert "\r" not in patch.diff  # the diff is clean to read
    assert patch.changed_lines == 2
    assert patch.after == windows.replace("return result - 1", "return result")  # only the code changed


def test_mixed_line_endings_are_refused():
    mixed = "a = 1\r\nb = 2\n"
    with pytest.raises(PatchError, match="mixes"):
        build_patch(proposal(Edit(old="a = 1", new="a = 2")), mixed)