"""Unit tests for app/agent/compact.py."""

import json

from app.agent.compact import compact_file, compact_for_llm, compact_listing, estimate_tokens

LISTING = json.dumps(
    [
        {"type": "file", "size": 6655, "name": "rag.py", "path": "app/rag.py",
         "sha": "abc", "url": "https://api.github.com/very/long/url", "html_url": "https://github.com/x"},
        {"type": "dir", "size": 0, "name": "agent", "path": "app/agent",
         "sha": "def", "url": "https://api.github.com/another/long/url"},
        {"type": "file", "size": 0, "name": "__init__.py", "path": "app/__init__.py",
         "sha": "ghi", "url": "https://api.github.com/third/url"},
    ]
)


def test_listing_keeps_only_paths_and_sizes_dirs_first():
    assert compact_listing(LISTING) == (
        "dir   app/agent/\n"
        "file  app/__init__.py  (0 bytes)\n"
        "file  app/rag.py  (6655 bytes)"
    )


def test_listing_is_much_shorter_than_raw():
    assert len(compact_listing(LISTING)) < len(LISTING) / 3


def test_listing_that_is_not_json_is_returned_cut():
    assert compact_listing("not json") == "not json"


def test_file_drops_download_note_and_numbers_lines():
    raw = "successfully downloaded text file (SHA: 123)\ndef f():\n    return 1"
    assert compact_file(raw, "app/x.py") == "# app/x.py\n   1| def f():\n   2|     return 1"


def test_long_file_is_truncated_with_a_note():
    raw = "\n".join(f"line {n}" for n in range(1, 1001))
    result = compact_file(raw, "app/big.py", max_chars=200)
    assert len(result) <= 200 + 60
    assert "[truncated at line" in result
    assert "of 1000]" in result


def test_compact_for_llm_picks_listing_or_file():
    assert compact_for_llm("get_file_contents", {"path": "app/"}, LISTING).startswith("dir   app/agent/")
    assert compact_for_llm("get_file_contents", {"path": "app/x.py"}, "x = 1").startswith("# app/x.py")


def test_estimate_tokens_is_about_four_chars_per_token():
    assert estimate_tokens("a" * 400) == 101