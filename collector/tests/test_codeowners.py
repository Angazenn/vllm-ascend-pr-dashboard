"""Unit tests for CODEOWNERS parsing and target-owner resolution."""
from __future__ import annotations

import unittest

from collector import codeowners

SAMPLE_CODEOWNERS = """\
# See https://help.github.com/articles/about-codeowners/ for more info

# kv cache
/vllm_ascend/core/kv_cache_config_builder.py @yzeyu71 @Angazenn @zhenwenqi2024 @@yiz-liu
/vllm_ascend/core/kv_cache_interface.py @yzeyu71 @Angazenn @zhenwenqi2024 @yiz-liu

# Worker V2
/vllm_ascend/worker/v2/attn_utils.py @Angazenn @zzzzwwjj @zhenwenqi2024 @drslark

# tests
# SKIP(owner): /tests/ut/
# TODO(owner): /vllm_ascend/core/experimental.py
# /vllm_ascend/core/experimental.py @Angazenn
"""


class TestCodeowners(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = codeowners.parse_codeowners(SAMPLE_CODEOWNERS)

    def test_parses_double_at_and_sections(self) -> None:
        r0 = self.rules[0]
        self.assertEqual(r0.pattern, "vllm_ascend/core/kv_cache_config_builder.py")
        self.assertEqual(r0.section, "kv cache")
        self.assertIn("angazenn", r0.owners)
        self.assertIn("yiz-liu", r0.owners)

    def test_rules_for_owner(self) -> None:
        mine = codeowners.rules_for_owner(self.rules, "Angazenn")
        self.assertEqual(
            [r.pattern for r in mine],
            [
                "vllm_ascend/core/kv_cache_config_builder.py",
                "vllm_ascend/core/kv_cache_interface.py",
                "vllm_ascend/worker/v2/attn_utils.py",
            ],
        )

    def test_owned_paths_and_skip(self) -> None:
        files = [
            "vllm_ascend/core/kv_cache_config_builder.py",
            "tests/ut/test_kv_cache.py",
            "README.md",
        ]
        owned = codeowners.owned_paths_for_target(files, self.rules, "Angazenn")
        self.assertEqual(owned, ["vllm_ascend/core/kv_cache_config_builder.py"])

    def test_matching_rule_patterns(self) -> None:
        mine = codeowners.rules_for_owner(self.rules, "Angazenn")
        patterns = codeowners.matching_rule_patterns(
            ["vllm_ascend/worker/v2/attn_utils.py", "vllm_ascend/core/kv_cache_interface.py"],
            mine,
        )
        self.assertEqual(
            patterns,
            [
                "vllm_ascend/core/kv_cache_interface.py",
                "vllm_ascend/worker/v2/attn_utils.py",
            ],
        )


if __name__ == "__main__":
    unittest.main()
