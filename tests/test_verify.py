"""Unit tests for app/agent/verify.py."""

from app.agent.verify import find_symbol, verify_location

SOURCE = '''import re

_PATTERN = re.compile(r"[a-z]+")


def helper(x):
    return x + 1


class Box:
    def size(self):
        return 3
'''
FILES = {"app/demo.py": SOURCE}


def test_find_symbol_function_method_class_and_constant():
    assert find_symbol(SOURCE, "helper") == (6, 7)
    assert find_symbol(SOURCE, "size") == (11, 12)
    assert find_symbol(SOURCE, "Box") == (10, 12)
    assert find_symbol(SOURCE, "_PATTERN") == (3, 3)
    assert find_symbol(SOURCE, "missing") is None


def test_correct_location_has_no_problems():
    assert verify_location("app/demo.py", "helper", 7, 7, FILES) == []
    assert verify_location("app/demo.py", "_PATTERN", 3, 3, FILES) == []


def test_file_not_read_is_a_problem():
    problems = verify_location("app/other.py", "helper", 7, 7, FILES)
    assert problems and "was not read" in problems[0]


def test_unknown_symbol_is_a_problem():
    problems = verify_location("app/demo.py", "helpr", 7, 7, FILES)
    assert any("No function" in p for p in problems)


def test_lines_outside_the_symbol_are_a_problem():
    problems = verify_location("app/demo.py", "helper", 11, 12, FILES)
    assert any("outside helper" in p for p in problems)


def test_lines_outside_the_file_and_reversed_range_are_problems():
    problems = verify_location("app/demo.py", "Box", 12, 99, FILES)
    assert any("has only 12 lines" in p for p in problems)
    assert verify_location("app/demo.py", "helper", 7, 6, FILES)[0] == "start_line is after end_line."