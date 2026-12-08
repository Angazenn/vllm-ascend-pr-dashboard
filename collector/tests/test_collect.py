"""End-to-end offline tests for collector.collect."""
from __future__ import annotations

import json
import os
import tempfile
import unittest

from collector import collect

CODEOWNERS = """\
# kv cache
/vllm_ascend/core/kv_cache_interface.py @yzeyu71 @Angazenn
"""


class FakeCollectClient:
    def __init__(self):
        self.owner = "vllm-project"
        self.repo = "vllm-ascend"
        self.points_spent = 2
        self.request_count = 3
        self.points_remaining = 4998
        self.points_limit = 5000

    def file(self, path, ref):
        return CODEOWNERS, "deadbeef"

    def graphql(self, query, variables=None):
        if "files(first: 100)" in query and "pullRequests(states: [OPEN]" in query:
            return {
                "repository": {
                    "pullRequests": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "number": 42,
                                "createdAt": "2026-12-01T00:00:00Z",
                                "updatedAt": "2026-12-02T00:00:00Z",
                                "isDraft": False,
                                "mergeable": "MERGEABLE",
                                "headRefOid": "h42",
                                "baseRefName": "main",
                                "changedFiles": 1,
                                "author": {"login": "bob"},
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
        return {
            "repository": {
                "p0": {
                    "number": 42,
                    "title": "fix: kv cache",
                    "createdAt": "2026-12-01T00:00:00Z",
                    "updatedAt": "2026-12-02T00:00:00Z",
                    "isDraft": False,
                    "mergeable": "MERGEABLE",
                    "mergeStateStatus": "CLEAN",
                    "author": {"login": "bob", "__typename": "User"},
                    "authorAssociation": "CONTRIBUTOR",
                    "additions": 10,
                    "deletions": 2,
                    "changedFiles": 1,
                    "headRefOid": "h42",
                    "baseRefName": "main",
                    "labels": {"nodes": []},
                    "reviewRequests": {"nodes": []},
                    "commits": {"nodes": [{"commit": {"committedDate": "2026-12-02T00:00:00Z", "pushedDate": "2026-12-02T00:00:00Z"}}]},
                    "statusCheckRollup": {"contexts": {"totalCount": 0, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}},
                    "reviews": {"totalCount": 0, "pageInfo": {"hasPreviousPage": False, "startCursor": None}, "nodes": []},
                    "reviewThreads": {"nodes": []},
                    "reviewDecision": "REVIEW_REQUIRED",
                    "files": {"totalCount": 1, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [{"path": "vllm_ascend/core/kv_cache_interface.py"}]},
                }
            }
        }

    def repository(self, data):
        return data["repository"]

    def retry(self, action, tries=3, delays=(5, 20)):
        return action()


class TestCollect(unittest.TestCase):
    def test_cold_and_offline_rebuild(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = os.path.join(tmp, "state")
            out_dir = os.path.join(tmp, "out")
            rc = collect.main(["--state", state_dir, "--out", out_dir, "--target-owner", "Angazenn"], client=FakeCollectClient())
            self.assertEqual(rc, 0)
            with open(os.path.join(out_dir, "summary.json"), encoding="utf-8") as f:
                summary = json.load(f)
            with open(os.path.join(out_dir, "prs.json"), encoding="utf-8") as f:
                prs = json.load(f)
            self.assertEqual(summary["targetOwner"], "angazenn")
            self.assertEqual(summary["scheduleHoursUtc8"], [9, 14, 19])
            self.assertEqual(summary["scheduleText"], "每天 09:00、14:00、19:00（UTC+8）更新")
            self.assertEqual(summary["staleAfterHours"], 18)
            self.assertEqual(summary["scope"]["matchedTotal"], 1)
            self.assertEqual(prs[0]["n"], 42)
            self.assertEqual(prs[0]["myState"], "need_review")

            rc2 = collect.main(["--state", state_dir, "--out", out_dir, "--target-owner", "Angazenn", "--offline"])
            self.assertEqual(rc2, 0)


if __name__ == "__main__":
    unittest.main()
