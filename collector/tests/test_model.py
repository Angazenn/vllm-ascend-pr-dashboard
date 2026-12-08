"""Unit tests for personal PR state model."""
from __future__ import annotations

import unittest

from collector import codeowners, model

RULES = codeowners.parse_codeowners(
    """\
# kv cache
/vllm_ascend/core/kv_cache_interface.py @yzeyu71 @Angazenn
/vllm_ascend/core/sole_file.py @Angazenn
"""
)
NOW = model.iso_ms("2026-12-08T06:00:00Z") or 0


def _detail(**overrides) -> dict:
    base = {
        "n": 1001,
        "title": "feat: update kv cache",
        "created": "2026-12-01T00:00:00Z",
        "updated": "2026-12-05T00:00:00Z",
        "push": "2026-12-05T00:00:00Z",
        "draft": False,
        "mergeable": "MERGEABLE",
        "mergeState": "CLEAN",
        "author": "someone",
        "assoc": "CONTRIBUTOR",
        "add": 20,
        "del": 5,
        "nf": 1,
        "labels": [],
        "requested": [],
        "gate": {"status": "COMPLETED", "conclusion": "SUCCESS", "at": "2026-12-05T00:00:00Z"},
        "jobs": {},
        "dco": "SUCCESS",
        "decision": "APPROVED",
        "unresolved": 0,
        "reviews": [],
        "files": ["vllm_ascend/core/kv_cache_interface.py"],
    }
    base.update(overrides)
    return base


class TestPersonalModel(unittest.TestCase):
    def test_self_authored_excluded(self) -> None:
        self.assertIsNone(model.analyse_personal(_detail(author="Angazenn"), RULES, "Angazenn", NOW))

    def test_non_owned_excluded(self) -> None:
        self.assertIsNone(model.analyse_personal(_detail(files=["README.md"]), RULES, "Angazenn", NOW))

    def test_need_review_sole_owner(self) -> None:
        res = model.analyse_personal(_detail(files=["vllm_ascend/core/sole_file.py"]), RULES, "Angazenn", NOW)
        assert res is not None
        self.assertEqual(res["myState"], "need_review")
        self.assertTrue(res["mySoleOwner"])
        self.assertIn("唯一 owner", res["myReason"])

    def test_recheck_after_new_push(self) -> None:
        res = model.analyse_personal(
            _detail(
                reviews=[["Angazenn", "User", "DISMISSED", "2026-12-04T00:00:00Z", 0, 10]],
                push="2026-12-06T00:00:00Z",
            ),
            RULES,
            "Angazenn",
            NOW,
        )
        assert res is not None
        self.assertEqual(res["myState"], "recheck")
        self.assertIn("批准", res["myReason"])

    def test_waiting_author_by_me(self) -> None:
        res = model.analyse_personal(
            _detail(
                reviews=[["Angazenn", "User", "CHANGES_REQUESTED", "2026-12-06T00:00:00Z", 1, 20]],
                push="2026-12-05T00:00:00Z",
            ),
            RULES,
            "Angazenn",
            NOW,
        )
        assert res is not None
        self.assertEqual(res["myState"], "waiting_author")
        self.assertIn("我已要求修改", res["myReason"])

    def test_approved_by_me(self) -> None:
        res = model.analyse_personal(
            _detail(
                reviews=[["Angazenn", "User", "APPROVED", "2026-12-06T00:00:00Z", 0, 4]],
                push="2026-12-05T00:00:00Z",
            ),
            RULES,
            "Angazenn",
            NOW,
        )
        assert res is not None
        self.assertEqual(res["myState"], "approved_by_me")

    def test_coowner_approved(self) -> None:
        res = model.analyse_personal(
            _detail(
                reviews=[["yzeyu71", "User", "APPROVED", "2026-12-06T00:00:00Z", 0, 4]],
                push="2026-12-05T00:00:00Z",
            ),
            RULES,
            "Angazenn",
            NOW,
        )
        assert res is not None
        self.assertEqual(res["myState"], "coowner_approved")
        self.assertIn("@yzeyu71", res["myReason"])

    def test_conflict_and_draft(self) -> None:
        c = model.analyse_personal(_detail(mergeable="CONFLICTING"), RULES, "Angazenn", NOW)
        d = model.analyse_personal(_detail(draft=True), RULES, "Angazenn", NOW)
        assert c is not None and d is not None
        self.assertEqual(c["myState"], "conflict")
        self.assertEqual(d["myState"], "draft")


if __name__ == "__main__":
    unittest.main()
