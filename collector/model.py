"""The PR state model: upstream gate states + personal CODEOWNERS action states."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Iterable

from . import codeowners

ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
MS_PER_SECOND = 1000
MS_PER_MINUTE = 60 * MS_PER_SECOND
MS_PER_HOUR = 60 * MS_PER_MINUTE
MS_PER_DAY = 24 * MS_PER_HOUR
STALE_DAYS = 90

STATES = {
    "first_review": "待首审",
    "reviewed": "已审未批",
    "author": "待作者修改",
    "ci_trigger": "待触发 CI",
    "ci_running": "CI 进行中",
    "ci_failed": "CI 未过",
    "ready": "待合并",
}
STATE_ORDER = ("first_review", "reviewed", "author", "ci_trigger", "ci_running", "ci_failed", "ready")
WAITING_STATES = ("first_review", "reviewed")

MY_STATES = {
    "need_review": "待我 Review",
    "recheck": "需再次查看",
    "waiting_author": "待作者修改",
    "approved_by_me": "我已 Approve",
    "coowner_approved": "其他 Owner 已批",
    "conflict": "合并冲突",
    "draft": "Draft",
}
MY_STATE_ORDER = (
    "need_review",
    "recheck",
    "waiting_author",
    "approved_by_me",
    "coowner_approved",
    "conflict",
    "draft",
)
ACTIONABLE_MY_STATES = ("need_review", "recheck")

CI_LABELS = ("ci-run", "ready-precise", "main2main", "ready-a5")
GATE_LABELS = ("ready-precise", "main2main")

GATE_CHECK = "ci-gate"
DCO_STATUS = "DCO"
E2E_JOB_NAMES = ("pre-commit", "select-tests")
E2E_JOB_PREFIXES = ("cpu-ut", "run-selected-tests")
CHECK_RUNNING = ("IN_PROGRESS", "QUEUED", "PENDING", "WAITING", "REQUESTED")
CHECK_PASSED = ("SUCCESS", "SKIPPED", "NEUTRAL", "NONE", "", None)
NEEDS_LABEL = "NEEDS_LABEL"

AUTOMATION_ACCOUNTS = ("vllm-ascend-ci",)
COUNTED_REVIEW_STATES = ("APPROVED", "CHANGES_REQUESTED", "COMMENTED")
ASSOCIATION_ALIASES = {"FIRST_TIME_CONTRIBUTOR": "NONE", "FIRST_TIMER": "NONE", "OWNER": "MEMBER"}

SOURCE_PATHS = (
    "vllm_ascend/**",
    "setup.py",
    "csrc/**",
    "packages.txt",
    "requirements.txt",
    "requirements-dev.txt",
    "pyproject.toml",
    "cmake/**",
    "tests/ut/**",
    "tests/e2e/pull_request/**",
    "tests/e2e/*.py",
    "tests/e2e/*.sh",
    "tools/**",
    "CMakeLists.txt",
    ".github/workflows/scripts/test_selector.py",
    ".github/workflows/pr_test.yaml",
    ".github/workflows/_selected_tests.yaml",
    ".github/workflows/_selected_tests_upstream.yaml",
    ".github/workflows/_ensure_csrc_cache.yaml",
    ".github/workflows/_build_csrc_cache.yaml",
    ".github/workflows/scripts/csrc_cache_targets.json",
    ".github/workflows/scripts/resolve_csrc_cache_targets.py",
    ".github/workflows/scripts/select_tests.py",
    ".github/workflows/scripts/run_selected_tests.sh",
    ".github/workflows/scripts/test_config.yaml",
    ".github/workflows/scripts/runner_label.json",
    ".github/workflows/scripts/coverage.py",
)
SOURCE_EXCLUSIONS = ("**/*.md", "vllm_ascend/patch/__init__.py", "tools/collect_contributors.py")

R_WHO, R_KIND, R_STATE, R_AT, R_INLINE, R_BODY = range(6)
FRACTIONAL_SECONDS = re.compile(r"\.\d+")


def iso_ms(value: str | None) -> int | None:
    """Epoch milliseconds of a GitHub timestamp (``2026-12-07T10:10:39Z``)."""
    if not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(FRACTIONAL_SECONDS.sub("", text))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * MS_PER_SECOND)


def ms_iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / MS_PER_SECOND, tz=timezone.utc).strftime(ISO_FORMAT)


def now_ms() -> int:
    return iso_ms(datetime.now(timezone.utc).strftime(ISO_FORMAT)) or 0


def association(value: str | None) -> str:
    return ASSOCIATION_ALIASES.get(value or "", value or "NONE")


def is_human(login: str | None, kind: str | None) -> bool:
    return bool(login) and kind == "User" and login.lower() not in AUTOMATION_ACCOUNTS


def reviews_of(reviews: Iterable[list], author: str | None) -> list[dict]:
    """Reviews by people other than the PR author, oldest first."""
    author_key = (author or "").lower()
    out = []
    for raw in reviews:
        login = raw[R_WHO]
        if not login or login.lower() == author_key or not is_human(login, raw[R_KIND]):
            continue
        out.append({"who": login.lower(), "state": raw[R_STATE], "t": iso_ms(raw[R_AT]) or 0})
    out.sort(key=lambda r: r["t"])
    return out


def latest_states(reviews: list[dict]) -> dict[str, dict]:
    """Latest APPROVED / CHANGES_REQUESTED per reviewer, mapping DISMISSED -> APPROVED."""
    latest: dict[str, dict] = {}
    for review in reviews:
        state = "APPROVED" if review["state"] == "DISMISSED" else review["state"]
        if state in ("APPROVED", "CHANGES_REQUESTED"):
            latest[review["who"]] = {"state": state, "t": review["t"]}
    return latest


def build_groups(
    files: list[str], rules: list[codeowners.Rule], author: str | None, latest: dict[str, dict]
) -> list[dict]:
    """Group the PR's files by owner set and gate status."""
    author_key = (author or "").lower()
    never_reviewed = {"state": "", "t": 0}
    merged: dict[tuple, dict] = {}
    order: list[tuple] = []
    for path in files:
        owners, skipped = codeowners.resolve_owners(rules, path)
        if skipped or not owners:
            continue
        eligible = [owner for owner in owners if owner != author_key]
        if not eligible:
            continue
        if any(latest.get(owner, never_reviewed)["state"] == "CHANGES_REQUESTED" for owner in eligible):
            status = "blocked"
        elif any(latest.get(owner, never_reviewed)["state"] == "APPROVED" for owner in eligible):
            status = "ok"
        else:
            status = "wait"
        key = (tuple(eligible), status)
        group = merged.get(key)
        if group is None:
            group = merged[key] = {"paths": [], "owners": eligible, "st": status}
            order.append(key)
        group["paths"].append(path)
    return [merged[key] for key in order]


def areas_of(files: list[str], rules: list[codeowners.Rule]) -> list[str]:
    areas: list[str] = []
    for path in files:
        owners, skipped = codeowners.resolve_owners(rules, path)
        if skipped or not owners:
            continue
        section = codeowners.section_of(rules, path)
        if section and section not in areas:
            areas.append(section)
    return areas


def is_e2e_job(name: str) -> bool:
    return name in E2E_JOB_NAMES or name.startswith(E2E_JOB_PREFIXES)


def _glob_to_regex(pattern: str) -> re.Pattern:
    parts = ["^"]
    i = 0
    while i < len(pattern):
        rest = pattern[i:]
        if rest.startswith("**/"):
            parts.append("(?:.*/)?")
            i += 3
        elif rest.startswith("**"):
            parts.append(".*")
            i += 2
        elif rest[0] == "*":
            parts.append("[^/]*")
            i += 1
        elif rest[0] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(rest[0]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


_SOURCE_MATCHERS = tuple(_glob_to_regex(p) for p in SOURCE_PATHS)
_SOURCE_EXCLUSIONS = tuple(_glob_to_regex(p.lstrip("!")) for p in SOURCE_EXCLUSIONS)


def touches_source(files: Iterable[str]) -> bool:
    return any(
        not any(excluded.match(path) for excluded in _SOURCE_EXCLUSIONS)
        and any(included.match(path) for included in _SOURCE_MATCHERS)
        for path in files
    )


def ci_status(gate: dict | None, jobs: dict[str, dict], labels: list[str], files: list[str]) -> dict:
    label = next((name for name in CI_LABELS if name in labels), None)
    if gate is None:
        if any(job["status"] in CHECK_RUNNING for job in jobs.values()):
            return {"ci": "IN_PROGRESS", "ciLabel": label, "ciWhy": "E2E 运行中"}
        return {"ci": None, "ciLabel": label, "ciWhy": "最新提交未运行 E2E；需 maintainer 添加标签或执行 /run"}
    if gate["status"] in CHECK_RUNNING:
        return {"ci": "IN_PROGRESS", "ciLabel": label, "ciWhy": "ci-gate 尚未出结果"}
    if gate["conclusion"] == "SUCCESS":
        return {"ci": "SUCCESS", "ciLabel": label, "ciWhy": ""}

    failing = sorted(
        name
        for name, job in jobs.items()
        if job["status"] not in CHECK_RUNNING and job["conclusion"] not in CHECK_PASSED
    )
    if not failing and not any(name in labels for name in GATE_LABELS) and touches_source(files):
        return {
            "ci": NEEDS_LABEL,
            "ciLabel": label,
            "ciWhy": "源码已变更但缺少 ready-precise 或 main2main 标签，E2E 未运行",
        }
    if failing:
        shown = "、".join(failing[:3]) + ("…" if len(failing) > 3 else "")
        why = f"未通过：{shown}"
    else:
        why = "ci-gate 未通过"
    return {"ci": gate["conclusion"] or "FAILURE", "ciLabel": label, "ciWhy": why}


def merge_hints(
    state: str,
    *,
    dco: str | None,
    merge_state: str | None,
    unresolved: int = 0,
    decision: str = "",
    gate_ok: bool = False,
    has_owners: bool = False,
) -> list[str]:
    hints = []
    if state in WAITING_STATES and decision == "REVIEW_REQUIRED" and gate_ok:
        hints.append(
            "owner 已批准；GitHub 另需具备写权限账号的批准"
            if has_owners
            else "无需 owner 批准；需具备写权限账号的批准"
        )
    if state == "ready":
        if unresolved:
            hints.append(f"{unresolved} 条评论未解决")
        if decision == "CHANGES_REQUESTED":
            hints.append("仍有评审人要求修改")
        if dco and dco != "SUCCESS":
            hints.append("DCO 未通过")
        if merge_state == "BEHIND":
            hints.append("分支落后于 main")
        elif merge_state == "BLOCKED":
            hints.append("其他合并条件未满足")
        elif merge_state == "UNSTABLE":
            hints.append("有非必需检查失败")
    return hints


def _review_label(state: str) -> str:
    if state in ("APPROVED", "DISMISSED"):
        return "批准"
    if state == "CHANGES_REQUESTED":
        return "要求修改"
    return "仅评论"


def analyse_personal(
    detail: dict, rules: list[codeowners.Rule], target_login: str, now: int
) -> dict | None:
    """Analyse one open PR from ``target_login``'s CODEOWNERS perspective."""
    target_key = target_login.lower()
    author_key = (detail.get("author") or "").lower()
    if author_key == target_key:
        return None

    files = detail.get("files") or []
    my_files = codeowners.owned_paths_for_target(files, rules, target_key)
    if not my_files:
        return None

    target_rules = codeowners.rules_for_owner(rules, target_key)
    my_rules = codeowners.matching_rule_patterns(my_files, target_rules)
    my_areas = areas_of(my_files, rules)

    reviews = reviews_of(detail.get("reviews") or [], author_key)
    latest = latest_states(reviews)
    groups = build_groups(files, rules, author_key, latest)
    gate_ok = all(group["st"] == "ok" for group in groups)
    ci = ci_status(detail.get("gate"), detail.get("jobs") or {}, detail.get("labels") or [], files)
    decision = detail.get("decision") or ""
    needs_approval = gate_ok and decision == "REVIEW_REQUIRED"

    created = iso_ms(detail.get("created")) or now
    updated = iso_ms(detail.get("updated")) or created
    last_push = iso_ms(detail.get("push")) or created
    changes_requested = [entry["t"] for entry in latest.values() if entry["state"] == "CHANGES_REQUESTED"]
    blocking_t = max(changes_requested, default=0)
    if blocking_t and last_push <= blocking_t:
        pr_state = "author"
    elif not gate_ok or needs_approval:
        pr_state = "reviewed" if reviews else "first_review"
    elif ci["ci"] in (None, NEEDS_LABEL):
        pr_state = "ci_trigger"
    elif ci["ci"] == "IN_PROGRESS":
        pr_state = "ci_running"
    elif ci["ci"] != "SUCCESS":
        pr_state = "ci_failed"
    else:
        pr_state = "ready"

    owners: list[str] = []
    for group in groups:
        for owner in group["owners"]:
            if owner not in owners:
                owners.append(owner)
    ost: dict[str, dict] = {}
    for owner in owners:
        mine = [group for group in groups if owner in group["owners"]]
        all_ok = all(group["st"] == "ok" for group in mine)
        seen = any(review["who"] == owner for review in reviews)
        ost[owner] = {
            "st": "ok" if all_ok else ("seen" if seen else "none"),
            "waiting": sum(1 for group in mine if group["st"] != "ok"),
            "total": len(mine),
        }

    my_groups = [group for group in groups if target_key in group["owners"]]
    my_waiting_groups = [group for group in my_groups if group["st"] != "ok"]
    my_sole_owner = any(len(group["owners"]) == 1 for group in my_waiting_groups)
    my_reviews = [review for review in reviews if review["who"] == target_key]
    my_last_review = my_reviews[-1] if my_reviews else None
    my_latest_state = (latest.get(target_key) or {}).get("state") or ""
    pushed_since_my_review = bool(my_last_review) and last_push > my_last_review["t"]

    is_draft = bool(detail.get("draft"))
    mergeable = detail.get("mergeable") or "UNKNOWN"

    if is_draft:
        my_state = "draft"
        my_reason = "草稿 PR，尚未就绪"
    elif mergeable == "CONFLICTING":
        my_state = "conflict"
        my_reason = "存在合并冲突，待作者解决"
    elif pushed_since_my_review and pr_state != "author":
        my_state = "recheck"
        my_reason = f"有新提交待复审（上次：{_review_label(my_last_review['state'])}）"
    elif my_latest_state == "CHANGES_REQUESTED":
        my_state = "waiting_author"
        my_reason = "我已要求修改，待作者更新"
    elif my_latest_state == "APPROVED":
        my_state = "approved_by_me"
        my_reason = "我已批准，待合并" if pr_state == "ready" else "我已批准"
    elif pr_state == "author":
        my_state = "waiting_author"
        my_reason = "他人已要求修改，待作者更新"
    elif my_waiting_groups:
        my_state = "need_review"
        waiting_file_count = sum(len(group["paths"]) for group in my_waiting_groups)
        base_label = "已评论未批" if my_last_review else "待首审"
        sole_label = "（唯一 owner）" if my_sole_owner else ""
        my_reason = f"{base_label}{sole_label} · {waiting_file_count} 个文件"
    else:
        my_state = "coowner_approved"
        approvers: list[str] = []
        for group in my_groups:
            for owner in group["owners"]:
                if owner != target_key and (latest.get(owner) or {}).get("state") == "APPROVED":
                    if owner not in approvers:
                        approvers.append(owner)
        if approvers:
            shown = "、".join(f"@{o}" for o in approvers[:2])
            if len(approvers) > 2:
                shown += f" 等 {len(approvers)} 人"
            my_reason = f"已由 {shown} 批准"
        else:
            my_reason = "其他 owner 已批准"

    age_days = max(0, (now - created) // MS_PER_DAY)
    push_days = max(0, round((now - last_push) / MS_PER_DAY))
    wait_days = push_days if my_state == "recheck" else age_days
    decisive_t = [entry["t"] for entry in latest.values()]

    return {
        "n": detail["n"],
        "title": detail.get("title") or "",
        "author": author_key or None,
        "assoc": association(detail.get("assoc")),
        "draft": is_draft,
        "mergeable": mergeable,
        "createdAt": created,
        "updatedAt": updated,
        "lastPush": last_push,
        "ageDays": age_days,
        "pushDays": push_days,
        "waitDays": wait_days,
        "isStale90": age_days > STALE_DAYS,
        "myState": my_state,
        "myReason": my_reason,
        "mySoleOwner": my_sole_owner,
        "myFiles": my_files,
        "myAreas": my_areas,
        "myRules": my_rules,
        "myLastReview": my_last_review,
        "pushedSinceMyReview": pushed_since_my_review,
        "state": pr_state,
        "ci": ci["ci"],
        "ciLabel": ci["ciLabel"],
        "ciWhy": ci["ciWhy"],
        "hints": merge_hints(
            pr_state,
            dco=detail.get("dco"),
            merge_state=detail.get("mergeState"),
            unresolved=detail.get("unresolved") or 0,
            decision=decision,
            gate_ok=gate_ok,
            has_owners=bool(groups),
        ),
        "areas": areas_of(files, rules),
        "add": detail.get("add") or 0,
        "del": detail.get("del") or 0,
        "nf": detail.get("nf") or len(files),
        "labels": detail.get("labels") or [],
        "reviews": reviews,
        "groups": groups,
        "owners": owners,
        "ost": ost,
        "sinceReview": bool(decisive_t) and last_push > max(decisive_t),
    }
