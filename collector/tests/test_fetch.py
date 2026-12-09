"""Unit tests for fetcher step-down, batch halving, and overflow pagination."""
from __future__ import annotations

import unittest

from collector import fetch
from collector.github import TransientError


class FakeClient:
    def __init__(self, handler):
        self.owner = "vllm-project"
        self.repo = "vllm-ascend"
        self._handler = handler

    def graphql(self, query, variables=None):
        return self._handler(query, variables or {})

    def repository(self, data):
        return data["repository"]

    def retry(self, action, tries=3, delays=(5, 20)):
        return action()


class TestFetch(unittest.TestCase):
    def test_cold_scan_steps_down_on_transient_error(self) -> None:
        seen_sizes = []

        def handler(query, variables):
            first = variables.get("first")
            seen_sizes.append(first)
            if first == 50:
                raise TransientError("timeout")
            return {
                "repository": {
                    "pullRequests": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "number": 10,
                                "createdAt": "2026-12-01T00:00:00Z",
                                "updatedAt": "2026-12-02T00:00:00Z",
                                "isDraft": False,
                                "mergeable": "MERGEABLE",
                                "headRefOid": "abc",
                                "baseRefName": "main",
                                "changedFiles": 1,
                                "author": {"login": "alice"},
                                "labels": {"nodes": []},
                                "files": {
                                    "totalCount": 1,
                                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                                    "nodes": [{"path": "vllm_ascend/core/kv_cache_interface.py"}],
                                },
                            }
                        ],
                    }
                }
            }

        rows, files_cache, overflow = fetch.scan_open_with_files(FakeClient(handler), lambda *a: None)
        self.assertEqual(seen_sizes, [50, 25])
        self.assertEqual(len(rows), 1)
        self.assertEqual(files_cache[10]["files"], ["vllm_ascend/core/kv_cache_interface.py"])
        self.assertEqual(overflow, {})

    def test_scan_open_retries_and_steps_down_on_502(self) -> None:
        seen_sizes = []

        def handler(query, variables):
            first = variables.get("first")
            seen_sizes.append(first)
            if first == 100:
                raise TransientError("HTTP 502: Bad Gateway")
            return {
                "repository": {
                    "pullRequests": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "number": 77,
                                "createdAt": "2026-12-01T00:00:00Z",
                                "updatedAt": "2026-12-02T00:00:00Z",
                                "isDraft": False,
                                "mergeable": "MERGEABLE",
                                "headRefOid": "h77",
                                "baseRefName": "main",
                                "changedFiles": 2,
                                "author": {"login": "bob"},
                                "labels": {"nodes": []},
                            }
                        ],
                    }
                }
            }

        rows = fetch.scan_open(FakeClient(handler))
        self.assertEqual(seen_sizes, [100, 50])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["n"], 77)

    def test_fill_overflow_marks_capped_complete(self) -> None:
        def handler(query, variables):
            return {
                "repository": {
                    "pullRequest": {
                        "files": {
                            "pageInfo": {"hasNextPage": True, "endCursor": "c2"},
                            "nodes": [{"path": "a.py"}],
                        }
                    }
                }
            }

        orig_max = fetch.MAX_FILE_PAGES
        fetch.MAX_FILE_PAGES = 1
        try:
            cache = {1: {"head": "h", "base": "main", "nf": 200, "files": [], "full": False}}
            fetch.fill_overflow_files(FakeClient(handler), cache, {1: "c1"}, lambda *a: None)
            self.assertTrue(cache[1]["full"])
            self.assertTrue(cache[1].get("capped"))
            self.assertEqual(cache[1]["files"], ["a.py"])
        finally:
            fetch.MAX_FILE_PAGES = orig_max


if __name__ == "__main__":
    unittest.main()
