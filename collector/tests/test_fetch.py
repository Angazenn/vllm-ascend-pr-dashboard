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


if __name__ == "__main__":
    unittest.main()
