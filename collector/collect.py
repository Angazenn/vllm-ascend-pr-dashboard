"""Collect personal CODEOWNERS PR data for vllm-ascend and write dashboard JSON."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections import Counter

if __package__ in (None, ""):
    raise SystemExit("Run as module from repository root: python3 -m collector.collect --help")

from . import codeowners, fetch, model
from .github import BudgetExhausted, GitHubClient, GitHubError

DEFAULT_OWNER = "vllm-project"
DEFAULT_REPO = "vllm-ascend"
DEFAULT_TARGET_OWNER = "Angazenn"
DEFAULT_DASHBOARD_REPO = "Angazenn/vllm-ascend-pr-dashboard"
CODEOWNERS_PATH = ".github/CODEOWNERS"

STATE_OPEN = "open"
STATE_LIGHT = "light.json"
STATE_FILES_CACHE = "files_cache.json"
STATE_ROSTERS = "rosters.json"
STATE_SYNC = "sync.json"

OUT_PRS = "prs.json"
OUT_SUMMARY = "summary.json"
SCHEDULE_HOURS_UTC8 = [9, 14, 19]
SCHEDULE_TEXT = "每天 09:00、14:00、19:00（UTC+8）更新"
STALE_AFTER_HOURS = 18
LABEL_CHOICES = 8
JSON_SEPARATORS = (",", ":")
log = logging.getLogger("collect")


def _atomic_write(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(tmp, path)


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=JSON_SEPARATORS)


def _read_text(path: str) -> str | None:
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _read_json(path: str, default):
    text = _read_text(path)
    return json.loads(text) if text is not None else default


def _write_json(path: str, value) -> bool:
    text = _dump(value)
    if _read_text(path) != text:
        _atomic_write(path, text)
        return True
    return False


def _read_prs(folder: str) -> dict[int, dict]:
    records: dict[int, dict] = {}
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            if name.endswith(".json"):
                records[int(name[: -len(".json")])] = _read_json(os.path.join(folder, name), {})
    return records


def _write_prs(folder: str, records: dict[int, dict]) -> None:
    os.makedirs(folder, exist_ok=True)
    keep = set()
    for number, record in records.items():
        path = os.path.join(folder, f"{number}.json")
        _write_json(path, record)
        keep.add(path)
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if path not in keep:
            os.remove(path)


def _files_need_refresh(row: dict, cached: dict | None) -> bool:
    if cached is None or not cached.get("full", True):
        return True
    return (
        cached.get("head") != row.get("head")
        or cached.get("base") != row.get("base")
        or cached.get("nf") != row.get("nf")
    )


def _display_names(
    prs_detail: dict[int, dict], light: list[dict], codeowners_text: str
) -> dict[str, str]:
    seen: dict[str, dict[str, int]] = {}

    def note(login: str | None) -> None:
        if login:
            spellings = seen.setdefault(login.lower(), {})
            spellings[login] = spellings.get(login, 0) + 1

    for record in prs_detail.values():
        note(record.get("author"))
        for review in record.get("reviews") or []:
            note(review[model.R_WHO])
    for row in light:
        note(row.get("author"))
    names = {login: max(spellings.items(), key=lambda item: item[1])[0] for login, spellings in seen.items()}
    for login, spelling in codeowners.owner_spellings(codeowners_text).items():
        names.setdefault(login, spelling)
    return names


def build(
    now: int,
    light: list[dict],
    detail: dict[int, dict],
    rules: list[codeowners.Rule],
    target_login: str,
    names: dict[str, str],
    meta: dict,
    excluded_self: int,
) -> tuple[list[dict], dict]:
    """Build ``prs.json`` and ``summary.json`` for the personal dashboard."""
    prs: list[dict] = []
    for record in detail.values():
        analysed = model.analyse_personal(record, rules, target_login, now)
        if analysed is not None:
            prs.append(analysed)

    prs.sort(key=lambda pr: (model.MY_STATE_ORDER.index(pr["myState"]), -pr["waitDays"], pr["n"]))

    my_counts = Counter(pr["myState"] for pr in prs)
    pr_state_counts = Counter(pr["state"] for pr in prs)
    labels: Counter = Counter()
    for pr in prs:
        labels.update(pr["labels"])

    target_key = target_login.lower()
    target_rules = codeowners.rules_for_owner(rules, target_key)
    rule_rows = []
    for rule in target_rules:
        matched_prs = [pr for pr in prs if rule.pattern in pr["myRules"]]
        actionable_prs = [pr for pr in matched_prs if pr["myState"] in model.ACTIONABLE_MY_STATES]
        rule_rows.append(
            {
                "pattern": rule.pattern,
                "section": rule.section,
                "line": rule.line,
                "coOwners": [names.get(o, o) for o in rule.owners if o != target_key],
                "matchedCount": len(matched_prs),
                "actionableCount": len(actionable_prs),
                "oldestDays": max((pr["waitDays"] for pr in actionable_prs), default=0),
            }
        )

    areas: list[str] = []
    for pr in prs:
        for area in pr["myAreas"]:
            if area not in areas:
                areas.append(area)

    summary = {
        "generatedAt": model.ms_iso(now),
        "repo": f"{meta['owner']}/{meta['repo']}",
        "dashboardRepo": meta["dashboard_repo"],
        "targetOwner": target_key,
        "targetOwnerDisplay": names.get(target_key, target_login),
        "scheduleHoursUtc8": SCHEDULE_HOURS_UTC8,
        "scheduleText": SCHEDULE_TEXT,
        "staleAfterHours": STALE_AFTER_HOURS,
        "complete": meta["complete"],
        "notes": meta["notes"],
        "scope": {
            "openTotal": len(light),
            "matchedTotal": len(prs),
            "actionable": my_counts["need_review"] + my_counts["recheck"],
            "excludedSelf": excluded_self,
            "byMyState": {state: my_counts[state] for state in model.MY_STATE_ORDER},
            "byPrState": {state: pr_state_counts[state] for state in model.STATE_ORDER},
        },
        "rules": rule_rows,
        "areas": areas,
        "labels": [name for name, _ in labels.most_common(LABEL_CHOICES)],
        "names": names,
        "sources": {"codeowners": meta["codeowners_sha"]},
    }
    return prs, summary


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, help="directory carried over between runs")
    parser.add_argument("--out", required=True, help="directory that receives summary.json and prs.json")
    parser.add_argument("--owner", default=DEFAULT_OWNER)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--target-owner", default=DEFAULT_TARGET_OWNER)
    parser.add_argument("--dashboard-repo", default=DEFAULT_DASHBOARD_REPO)
    parser.add_argument("--reserve", type=int, default=150, help="GraphQL points reserved")
    parser.add_argument("--offline", action="store_true", help="rebuild from saved state without network")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, client: GitHubClient | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S", stream=sys.stdout)
    started = time.time()
    now = model.now_ms()
    target_key = args.target_owner.lower()

    if client is None:
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token and not args.offline:
            log.error("GH_TOKEN or GITHUB_TOKEN must be set")
            return 2
        client = GitHubClient(token or "", args.owner, args.repo, reserve_points=args.reserve)

    os.makedirs(args.state, exist_ok=True)
    os.makedirs(args.out, exist_ok=True)
    notes: list[str] = []
    problems: list[str] = []

    rosters_path = os.path.join(args.state, STATE_ROSTERS)
    if args.offline:
        saved_rosters = _read_json(rosters_path, {})
        codeowners_text = saved_rosters.get("codeowners")
        codeowners_sha = saved_rosters.get("codeowners_sha", "")
        if codeowners_text is None:
            log.error("--offline needs rosters.json saved by a previous run")
            return 2
    else:
        codeowners_text, codeowners_sha = client.retry(
            lambda: client.file(CODEOWNERS_PATH, "main"), tries=3, delays=(5, 15)
        )
        _write_json(rosters_path, {"codeowners": codeowners_text, "codeowners_sha": codeowners_sha})

    rules = codeowners.parse_codeowners(codeowners_text)
    if not rules:
        log.error("CODEOWNERS parsed to nothing; refusing to publish")
        return 2
    target_rules = codeowners.rules_for_owner(rules, target_key)
    log.info("CODEOWNERS: %d total rules, %d rules for @%s", len(rules), len(target_rules), args.target_owner)

    light_path = os.path.join(args.state, STATE_LIGHT)
    files_cache_path = os.path.join(args.state, STATE_FILES_CACHE)
    open_dir = os.path.join(args.state, STATE_OPEN)

    light: list[dict] = _read_json(light_path, [])
    raw_files_cache = _read_json(files_cache_path, {})
    files_cache: dict[int, dict] = {int(k): v for k, v in raw_files_cache.items()}
    detail: dict[int, dict] = _read_prs(open_dir)

    if not args.offline:
        if not files_cache:
            log.info("cold start: scanning all open PRs with files")
            light, files_cache, overflow = fetch.scan_open_with_files(client, log.info)
            if overflow:
                log.info("fetching overflow files for %d PRs", len(overflow))
                fetch.fill_overflow_files(client, files_cache, overflow, log.info)
        else:
            light = fetch.scan_open(client, log.info)
            open_numbers = {row["n"] for row in light}
            files_cache = {n: entry for n, entry in files_cache.items() if n in open_numbers}
            stale_numbers = [row["n"] for row in light if _files_need_refresh(row, files_cache.get(row["n"]))]
            log.info("warm scan: %d open PRs, %d need file delta", len(light), len(stale_numbers))
            if stale_numbers:
                try:
                    delta, overflow, delta_failed, out_of_budget = fetch.fetch_files_batch(
                        client, stale_numbers, log.info
                    )
                    files_cache.update(delta)
                    if overflow and not out_of_budget:
                        fetch.fill_overflow_files(client, files_cache, overflow, log.info)
                    if delta_failed:
                        problems.append(f"{len(delta_failed)} 个 PR 文件列表读取失败")
                    if out_of_budget:
                        problems.append("API 额度已用尽")
                except BudgetExhausted:
                    problems.append("API 额度已用尽")

        _write_json(light_path, sorted(light, key=lambda r: r["n"]))
        _write_json(files_cache_path, {str(k): v for k, v in sorted(files_cache.items())})

    by_number = {row["n"]: row for row in light}
    matched_numbers: list[int] = []
    excluded_self = 0
    for row in light:
        n = row["n"]
        entry = files_cache.get(n)
        if not entry:
            continue
        owned_paths = codeowners.owned_paths_for_target(entry.get("files") or [], rules, target_key)
        if not owned_paths:
            continue
        if (row.get("author") or "").lower() == target_key:
            excluded_self += 1
            continue
        matched_numbers.append(n)

    log.info("matched %d open PRs for @%s (excluded %d self-authored)", len(matched_numbers), args.target_owner, excluded_self)

    if not args.offline and matched_numbers:
        try:
            fetch.resolve_mergeable(client, matched_numbers, by_number, log.info)
            records, failed, out_of_budget = fetch.fetch_details(client, matched_numbers, log.info)
            detail.update(records)
            if failed:
                problems.append(f"{len(failed)} 个命中 PR 详情读取失败")
            if out_of_budget:
                problems.append("API 额度已用尽")
        except BudgetExhausted:
            problems.append("API 额度已用尽")
        except GitHubError as err:
            log.warning("detail fetch error: %s", err)
            problems.append("命中 PR 详情读取异常")

    matched_set = set(matched_numbers)
    detail = {n: rec for n, rec in detail.items() if n in matched_set}
    for n, rec in detail.items():
        if n in by_number:
            rec["draft"] = by_number[n]["draft"]
            if by_number[n]["mergeable"] != "UNKNOWN":
                rec["mergeable"] = by_number[n]["mergeable"]

    _write_prs(open_dir, detail)
    complete = not problems and all(n in detail for n in matched_numbers)
    if problems:
        notes.append("本轮采集未完全成功（" + "，".join(problems) + "），部分数据沿用上一轮缓存。")

    names = _display_names(detail, light, codeowners_text)
    meta = {
        "owner": args.owner,
        "repo": args.repo,
        "dashboard_repo": args.dashboard_repo,
        "complete": complete,
        "notes": notes,
        "codeowners_sha": codeowners_sha,
    }
    prs, summary = build(now, light, detail, rules, target_key, names, meta, excluded_self)
    _write_json(os.path.join(args.out, OUT_PRS), prs)
    _write_json(os.path.join(args.out, OUT_SUMMARY), summary)

    previous_runs = _read_json(os.path.join(args.state, STATE_SYNC), {}).get("runs", 0)
    _write_json(
        os.path.join(args.state, STATE_SYNC),
        {"lastRun": model.ms_iso(now), "runs": previous_runs + 1, "complete": complete, "targetOwner": target_key},
    )
    log.info(
        "done in %.1fs: %d GraphQL points, %d requests; %d PRs published",
        time.time() - started,
        client.points_spent,
        client.request_count,
        len(prs),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
