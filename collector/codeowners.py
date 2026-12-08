"""CODEOWNERS parsing and owner resolution, with the merge gate's semantics."""
from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field

SECTION_TITLE_MAX_CHARS = 60
UNSECTIONED = "未分区"


@dataclass
class Rule:
    """One CODEOWNERS entry (active, TODO, or SKIP)."""

    pattern: str
    owners: list[str] = field(default_factory=list)
    status: str = "active"  # active | todo | skip
    line: int = 0
    section: str = ""


def _normalize_pattern(raw: str) -> str:
    return raw.lstrip("/").rstrip("/")


def _owner(raw: str) -> str:
    return raw.lstrip("@").lower()


def _is_section_title(comment_body: str) -> bool:
    if not comment_body or len(comment_body) > SECTION_TITLE_MAX_CHARS:
        return False
    if comment_body.startswith("/") or "help.github.com" in comment_body:
        return False
    return True


def parse_codeowners(text: str) -> list[Rule]:
    """Parse CODEOWNERS content into rules, honoring TODO/SKIP comment markers."""
    rules: list[Rule] = []
    section = UNSECTIONED
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        comment_body = stripped[1:].strip() if stripped.startswith("#") else ""
        if comment_body.startswith("TODO(owner):"):
            todo_parts = comment_body[len("TODO(owner):") :].split()
            pattern = _normalize_pattern(todo_parts[0])
            owners: list[str] = []
            if i + 1 < len(lines):
                nxt = lines[i + 1].strip()
                if nxt.startswith("# /"):
                    parts = nxt[2:].split()
                    owners = [_owner(p) for p in parts[1:] if p.startswith("@")]
            rules.append(Rule(pattern, owners, "todo", i + 1, section))
            i += 2
            continue
        if comment_body.startswith("SKIP(owner):"):
            pattern = _normalize_pattern(comment_body[len("SKIP(owner):") :].strip())
            rules.append(Rule(pattern, [], "skip", i + 1, section))
            i += 1
            continue
        if not stripped or stripped.startswith("#"):
            if _is_section_title(comment_body):
                section = comment_body
            i += 1
            continue
        parts = stripped.split()
        owners = [_owner(p) for p in parts[1:] if p.startswith("@")]
        rules.append(Rule(_normalize_pattern(parts[0]), owners, "active", i + 1, section))
        i += 1
    return rules


def pattern_matches(pattern: str, path: str) -> bool:
    """CODEOWNERS matching: gitignore-style prefix for dirs, fnmatch for globs."""
    if "*" in pattern:
        pat_parts = pattern.split("/")
        path_parts = path.split("/")
        if len(pat_parts) != len(path_parts):
            return False
        return all(fnmatch.fnmatch(p, g) for p, g in zip(path_parts, pat_parts))
    return path == pattern or path.startswith(pattern + "/")


def resolve_owners(rules: list[Rule], path: str) -> tuple[list[str], bool]:
    """Owners responsible for ``path``, returning ``(owners, skipped)``."""
    owners: list[str] = []
    skipped = False
    for rule in rules:
        if not pattern_matches(rule.pattern, path):
            continue
        if rule.status == "skip":
            owners = []
            skipped = True
        elif rule.status == "active" and rule.owners:
            for o in rule.owners:
                if o not in owners:
                    owners.append(o)
            skipped = False
        elif rule.status == "todo" and not owners and not skipped:
            owners = list(rule.owners)
    return owners, skipped


def owners_ignoring_waivers(rules: list[Rule], path: str) -> list[str]:
    """Owners of ``path`` going by the active rules alone."""
    owners: list[str] = []
    for rule in rules:
        if rule.status == "active" and rule.owners and pattern_matches(rule.pattern, path):
            for owner in rule.owners:
                if owner not in owners:
                    owners.append(owner)
    return owners


def section_of(rules: list[Rule], path: str) -> str:
    """Section of the most specific active rule with owners that matches ``path``."""
    found = ""
    for rule in rules:
        if rule.status == "active" and rule.owners and pattern_matches(rule.pattern, path):
            found = rule.section
    return found


def owner_spellings(text: str) -> dict[str, str]:
    """How each owner login is spelled in the active rules, keyed by lower-case login."""
    spellings: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        for token in stripped.split()[1:]:
            if token.startswith("@"):
                spellings.setdefault(_owner(token), token.lstrip("@"))
    return spellings


def rules_for_owner(rules: list[Rule], target_login: str) -> list[Rule]:
    """All active CODEOWNERS rules that include ``target_login``."""
    target = target_login.lower()
    return [rule for rule in rules if rule.status == "active" and target in rule.owners]


def owned_paths_for_target(files: list[str], rules: list[Rule], target_login: str) -> list[str]:
    """All paths in ``files`` where ``target_login`` is a non-skipped owner."""
    target = target_login.lower()
    out: list[str] = []
    for path in files:
        owners, skipped = resolve_owners(rules, path)
        if not skipped and target in owners:
            out.append(path)
    return out


def matching_rule_patterns(paths: list[str], target_rules: list[Rule]) -> list[str]:
    """Deduplicated patterns in ``target_rules`` matched by any path in ``paths``."""
    patterns: list[str] = []
    for rule in target_rules:
        if any(pattern_matches(rule.pattern, path) for path in paths):
            if rule.pattern not in patterns:
                patterns.append(rule.pattern)
    return patterns
