"""Fetch pull request data from GitHub."""
from __future__ import annotations

import time

from . import model, queries
from .github import BudgetExhausted, GitHubClient, GitHubError, TransientError

FILES_BATCH_SIZE = 30
DETAIL_BATCH_SIZE = 25
MAX_REVIEW_PAGES = 10
MAX_FILE_PAGES = 20
MAX_CONTEXT_PAGES = 6
MERGEABLE_RECHECK_BATCH = 100
SINGLE_RETRY_DELAYS_SECONDS = (10, 30)
MERGEABLE_RECHECK_WAITS_SECONDS = (5, 10, 15, 20)
OPEN_PAGE_SIZES = (100, 50, 25)
COLD_PAGE_SIZES = (50, 25, 10)
SCAN_RETRY_DELAYS_SECONDS = (5, 15, 30)


def _light_row(node: dict) -> dict:
    return {
        "n": node["number"],
        "created": node["createdAt"],
        "updated": node["updatedAt"],
        "draft": bool(node["isDraft"]),
        "mergeable": node.get("mergeable") or "UNKNOWN",
        "head": node.get("headRefOid") or "",
        "base": node.get("baseRefName") or "",
        "nf": node.get("changedFiles") or 0,
        "author": (node.get("author") or {}).get("login"),
        "labels": sorted(label["name"] for label in (node.get("labels") or {}).get("nodes", [])),
    }


def scan_open(client: GitHubClient, log=None) -> list[dict]:
    """Lightweight scan of every open PR, retrying and stepping down on transient errors."""
    rows: list[dict] = []
    after: str | None = None
    size_index = 0
    while True:
        size = OPEN_PAGE_SIZES[size_index]
        try:
            def _fetch_page():
                page = client.graphql(
                    queries.OPEN_PAGE,
                    {"owner": client.owner, "repo": client.repo, "after": after, "first": size},
                )
                return client.repository(page)["pullRequests"]

            connection = client.retry(_fetch_page, tries=3, delays=(5, 15))
        except TransientError as err:
            if size_index + 1 < len(OPEN_PAGE_SIZES):
                size_index += 1
                if log:
                    log(
                        "open scan failed at %d PRs/page, retrying with %d: %s",
                        size,
                        OPEN_PAGE_SIZES[size_index],
                        str(err)[:120],
                    )
                continue
            raise
        for node in connection["nodes"]:
            rows.append(_light_row(node))
        if log and len(rows) % 1000 < size:
            log("open scan: %d PRs read", len(rows))
        if not connection["pageInfo"]["hasNextPage"]:
            if log:
                log("open scan complete: %d PRs read", len(rows))
            return rows
        after = connection["pageInfo"]["endCursor"]


def scan_open_with_files(client: GitHubClient, log) -> tuple[list[dict], dict[int, dict], dict[int, str]]:
    """Cold-start scan of every open PR including first 100 changed files."""
    rows: list[dict] = []
    files_entries: dict[int, dict] = {}
    overflow_cursors: dict[int, str] = {}
    after: str | None = None
    size_index = 0
    while True:
        size = COLD_PAGE_SIZES[size_index]
        try:
            def _fetch_cold_page():
                page = client.graphql(
                    queries.OPEN_PAGE_WITH_FILES,
                    {"owner": client.owner, "repo": client.repo, "after": after, "first": size},
                )
                return client.repository(page)["pullRequests"]

            connection = client.retry(
                _fetch_cold_page,
                tries=3 if size_index == len(COLD_PAGE_SIZES) - 1 else 2,
                delays=SCAN_RETRY_DELAYS_SECONDS,
            )
        except TransientError as err:
            if size_index + 1 < len(COLD_PAGE_SIZES):
                size_index += 1
                log("cold scan timed out at %d PRs/page, retrying with %d", size, COLD_PAGE_SIZES[size_index])
                continue
            raise err
        for node in connection["nodes"]:
            row = _light_row(node)
            rows.append(row)
            fconn = node.get("files") or {"nodes": [], "pageInfo": {}}
            fpaths = [item["path"] for item in fconn.get("nodes", [])]
            has_next = bool((fconn.get("pageInfo") or {}).get("hasNextPage"))
            files_entries[row["n"]] = {
                "head": row["head"],
                "base": row["base"],
                "nf": row["nf"],
                "files": fpaths,
                "full": not has_next,
            }
            if has_next:
                cursor = (fconn.get("pageInfo") or {}).get("endCursor")
                if cursor:
                    overflow_cursors[row["n"]] = cursor
        log("cold scan: %d open PRs read", len(rows))
        if not connection["pageInfo"]["hasNextPage"]:
            return rows, files_entries, overflow_cursors
        after = connection["pageInfo"]["endCursor"]


def _page(client: GitHubClient, number: int, query: str, path: list[str], cursor: str) -> dict:
    def _fetch():
        data = client.graphql(
            query, {"owner": client.owner, "repo": client.repo, "number": number, "cursor": cursor}
        )
        return client.repository(data).get("pullRequest")

    connection = client.retry(_fetch, tries=3, delays=(5, 15))
    for key in path:
        if not isinstance(connection, dict):
            raise TransientError(
                f"no page for PR #{number}" + (f" ({client.last_field_error})" if client.last_field_error else "")
            )
        connection = connection.get(key)
    if not isinstance(connection, dict):
        raise TransientError(f"no page for PR #{number}")
    return connection


def _paged(
    client: GitHubClient,
    number: int,
    first: dict,
    query: str,
    path: list[str],
    max_pages: int,
    backwards: bool = False,
) -> tuple[list, bool]:
    nodes = list(first["nodes"])
    page = first["pageInfo"]
    more = page["hasPreviousPage"] if backwards else page["hasNextPage"]
    cursor = page["startCursor"] if backwards else page["endCursor"]
    reached_start = True
    used = 0
    while more:
        if used >= max_pages:
            reached_start = False
            break
        connection = _page(client, number, query, path, cursor)
        nodes.extend(connection["nodes"])
        page = connection["pageInfo"]
        more = page["hasPreviousPage"] if backwards else page["hasNextPage"]
        cursor = page["startCursor"] if backwards else page["endCursor"]
        used += 1
    return nodes, reached_start


def _halves(batch: list[int]) -> list[list[int]]:
    middle = len(batch) // 2
    return [batch[:middle], batch[middle:]]


def fetch_files_batch(
    client: GitHubClient, numbers: list[int], log
) -> tuple[dict[int, dict], dict[int, str], dict[int, str], bool]:
    """Fetch changed files for ``numbers`` in batches, halving on timeout."""
    entries: dict[int, dict] = {}
    overflow_cursors: dict[int, str] = {}
    failed: dict[int, str] = {}
    numbers = list(numbers)
    queue: list[list[int]] = [
        numbers[start : start + FILES_BATCH_SIZE] for start in range(0, len(numbers), FILES_BATCH_SIZE)
    ]
    try:
        while queue:
            batch = [n for n in queue.pop(0) if n not in entries and n not in failed]
            if not batch:
                continue
            single = len(batch) == 1
            try:
                page = client.retry(
                    lambda: client.graphql(queries.files_batch_query(batch), {"owner": client.owner, "repo": client.repo}),
                    tries=3 if single else 1,
                    delays=SINGLE_RETRY_DELAYS_SECONDS,
                )
                repository = client.repository(page)
            except TransientError as err:
                if single:
                    failed[batch[0]] = f"timed out: {err}"
                else:
                    queue[0:0] = _halves(batch)
                continue
            except BudgetExhausted:
                raise
            except GitHubError as err:
                if single:
                    failed[batch[0]] = str(err)
                else:
                    queue[0:0] = [[n] for n in batch]
                continue
            for index, number in enumerate(batch):
                node = repository.get(f"p{index}")
                if node is None:
                    failed[number] = "GitHub returned nothing for this PR"
                    continue
                fconn = node.get("files") or {"nodes": [], "pageInfo": {}}
                has_next = bool((fconn.get("pageInfo") or {}).get("hasNextPage"))
                entries[number] = {
                    "head": node.get("headRefOid") or "",
                    "base": node.get("baseRefName") or "",
                    "nf": node.get("changedFiles") or 0,
                    "files": [item["path"] for item in fconn.get("nodes", [])],
                    "full": not has_next,
                }
                if has_next:
                    cursor = (fconn.get("pageInfo") or {}).get("endCursor")
                    if cursor:
                        overflow_cursors[number] = cursor
            log("files delta %d/%d", len(entries) + len(failed), len(numbers))
    except BudgetExhausted:
        return entries, overflow_cursors, failed, True
    return entries, overflow_cursors, failed, False


def fill_overflow_files(
    client: GitHubClient, files_cache: dict[int, dict], overflow_cursors: dict[int, str], log
) -> None:
    """Paginate ``FILES_AFTER`` for any PR whose changed files exceeded 100."""
    total = len(overflow_cursors)
    for idx, (number, cursor) in enumerate(overflow_cursors.items(), 1):
        entry = files_cache.get(number)
        if not entry or entry.get("full"):
            continue
        try:
            more_nodes, reached_end = _paged(
                client,
                number,
                {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": cursor}},
                queries.FILES_AFTER,
                ["files"],
                MAX_FILE_PAGES,
            )
            entry["files"].extend(item["path"] for item in more_nodes)
            entry["full"] = True
            if not reached_end:
                entry["capped"] = True
        except BudgetExhausted:
            raise
        except Exception as err:
            log("overflow files for PR #%d failed: %s", number, str(err)[:120])
        if idx % 10 == 0 or idx == total:
            log("overflow files %d/%d", idx, total)


def resolve_mergeable(client: GitHubClient, numbers: list[int], by_number: dict[int, dict], log) -> int:
    """Resolve ``mergeable == UNKNOWN`` for matched non-draft PRs only."""
    resolved = 0
    for wait in MERGEABLE_RECHECK_WAITS_SECONDS:
        unknown = [n for n in numbers if not by_number[n]["draft"] and by_number[n]["mergeable"] == "UNKNOWN"]
        if not unknown:
            break
        time.sleep(wait)
        for start in range(0, len(unknown), MERGEABLE_RECHECK_BATCH):
            batch = unknown[start : start + MERGEABLE_RECHECK_BATCH]
            page = client.retry(
                lambda: client.graphql(queries.mergeable_query(batch), {"owner": client.owner, "repo": client.repo}),
                tries=3,
                delays=(5, 15),
            )
            repository = client.repository(page)
            for index, number in enumerate(batch):
                state = (repository.get(f"p{index}") or {}).get("mergeable")
                if state and state != "UNKNOWN":
                    by_number[number]["mergeable"] = state
                    resolved += 1
        left = sum(1 for n in numbers if not by_number[n]["draft"] and by_number[n]["mergeable"] == "UNKNOWN")
        log("mergeability: %d resolved, %d still unknown", resolved, left)
    return resolved


def _review_raw(node: dict) -> list:
    author = node.get("author") or {}
    return [
        author.get("login") or "",
        author.get("__typename"),
        node.get("state"),
        node.get("submittedAt"),
        (node.get("comments") or {}).get("totalCount") or 0,
        len((node.get("body") or "").strip()),
    ]


def _reviews_raw(nodes: list) -> list:
    return [_review_raw(node) for node in nodes if (node.get("author") or {}).get("login")]


def _requested(node: dict) -> list[str]:
    requested: list[str] = []
    for item in node["reviewRequests"]["nodes"]:
        reviewer = item.get("requestedReviewer") or {}
        login = reviewer.get("login")
        entry = login.lower() if login else (f"@{reviewer['name']}" if reviewer.get("name") else None)
        if entry and entry not in requested:
            requested.append(entry)
    return requested


def summarise_checks(contexts: list) -> dict:
    """The gate check, E2E job results, and DCO status among a commit's checks."""
    gate: dict | None = None
    jobs: dict[str, dict] = {}
    dco: dict | None = None
    runs = sorted(
        (c for c in contexts if c.get("__typename") == "CheckRun"),
        key=lambda c: c.get("databaseId") or 0,
    )
    for run in runs:
        name = run.get("name") or ""
        if name == model.GATE_CHECK:
            gate = {"status": run.get("status"), "conclusion": run.get("conclusion"), "at": run.get("startedAt")}
        elif model.is_e2e_job(name):
            jobs[name] = {"status": run.get("status"), "conclusion": run.get("conclusion")}
    for context in contexts:
        if context.get("__typename") == "StatusContext" and context.get("context") == model.DCO_STATUS:
            if dco is None or (context.get("createdAt") or "") >= dco["at"]:
                dco = {"state": context.get("state"), "at": context.get("createdAt") or ""}
    return {"gate": gate, "jobs": jobs, "dco": dco["state"] if dco else None, "checks": len(contexts)}


def _last_push(node: dict, commits: list) -> str:
    moments = [
        model.iso_ms(commit.get("pushedDate")) or model.iso_ms(commit.get("committedDate"))
        for commit in commits
        if commit
    ]
    newest = max((moment for moment in moments if moment is not None), default=None)
    return model.ms_iso(newest) if newest is not None else node["createdAt"]


def _complete(client: GitHubClient, node: dict) -> dict:
    reviews, reached_start = _paged(
        client, node["number"], node["reviews"], queries.REVIEWS_BEFORE, ["reviews"], MAX_REVIEW_PAGES, backwards=True
    )
    files, _ = _paged(client, node["number"], node["files"], queries.FILES_AFTER, ["files"], MAX_FILE_PAGES)
    rollup = node.get("statusCheckRollup") or {}
    connection = rollup.get("contexts") or {"nodes": [], "pageInfo": {}}
    if connection.get("pageInfo", {}).get("hasNextPage"):
        contexts, _ = _paged(
            client,
            node["number"],
            connection,
            queries.CONTEXTS_AFTER,
            ["statusCheckRollup", "contexts"],
            MAX_CONTEXT_PAGES,
        )
    else:
        contexts = connection["nodes"]
    commits = [item["commit"] for item in node["commits"]["nodes"] if item.get("commit")]
    return {
        "n": node["number"],
        "title": node.get("title") or "",
        "created": node["createdAt"],
        "updated": node["updatedAt"],
        "draft": bool(node["isDraft"]),
        "mergeable": node.get("mergeable") or "UNKNOWN",
        "mergeState": node.get("mergeStateStatus"),
        "author": (node.get("author") or {}).get("login"),
        "assoc": node.get("authorAssociation") or "NONE",
        "add": node.get("additions") or 0,
        "del": node.get("deletions") or 0,
        "nf": node.get("changedFiles") or 0,
        "labels": sorted(label["name"] for label in node["labels"]["nodes"]),
        "requested": _requested(node),
        "push": _last_push(node, commits),
        "head": node.get("headRefOid") or "",
        "base": node.get("baseRefName") or "",
        **summarise_checks(contexts),
        "decision": node.get("reviewDecision") or "",
        "unresolved": sum(
            1 for thread in (node.get("reviewThreads") or {}).get("nodes", []) if not thread.get("isResolved")
        ),
        "reviews": _reviews_raw(reviews),
        "files": [item["path"] for item in files],
        "full": reached_start,
    }


def _detail_batch(client: GitHubClient, batch: list[int]) -> dict[int, dict]:
    page = client.graphql(queries.detail_query(batch), {"owner": client.owner, "repo": client.repo})
    repository = client.repository(page)
    return {index: repository[f"p{index}"] for index in range(len(batch)) if repository.get(f"p{index}") is not None}


def fetch_details(client: GitHubClient, numbers: list[int], log) -> tuple[dict[int, dict], dict[int, str], bool]:
    """Full records for ``numbers``."""
    records: dict[int, dict] = {}
    failed: dict[int, str] = {}
    numbers = list(numbers)
    queue: list[list[int]] = [
        numbers[start : start + DETAIL_BATCH_SIZE] for start in range(0, len(numbers), DETAIL_BATCH_SIZE)
    ]
    try:
        while queue:
            batch = [n for n in queue.pop(0) if n not in records and n not in failed]
            if not batch:
                continue
            single = len(batch) == 1
            try:
                nodes = client.retry(
                    lambda: _detail_batch(client, batch), tries=3 if single else 1, delays=SINGLE_RETRY_DELAYS_SECONDS
                )
            except TransientError as err:
                if single:
                    failed[batch[0]] = f"timed out: {err}"
                else:
                    queue[0:0] = _halves(batch)
                continue
            except BudgetExhausted:
                raise
            except GitHubError as err:
                if single:
                    failed[batch[0]] = str(err)
                else:
                    queue[0:0] = [[n] for n in batch]
                continue
            except Exception as err:
                if single:
                    failed[batch[0]] = f"{type(err).__name__}: {err}"
                else:
                    queue[0:0] = [[n] for n in batch]
                continue
            log("detail %d/%d", len(records) + len(failed), len(numbers))
            for index, number in enumerate(batch):
                node = nodes.get(index)
                if node is None:
                    failed[number] = "GitHub returned nothing for this PR"
                    continue
                try:
                    records[number] = _complete(client, node)
                except TransientError as err:
                    failed[number] = f"timed out: {err}"
                except BudgetExhausted:
                    raise
                except GitHubError as err:
                    failed[number] = str(err)
                except Exception as err:
                    failed[number] = f"{type(err).__name__}: {err}"
    except BudgetExhausted:
        return records, failed, True
    return records, failed, False
