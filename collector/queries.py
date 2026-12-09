"""The GraphQL documents the collector sends."""
from __future__ import annotations

RATE_LIMIT = "rateLimit { limit cost remaining resetAt }"

REVIEW_FIELDS = "databaseId state submittedAt body author { login __typename } comments { totalCount }"
CONTEXT_FIELDS = (
    "__typename ... on CheckRun { databaseId name status conclusion startedAt }"
    " ... on StatusContext { context state createdAt }"
)

REVIEW_FRAGMENT = f"fragment reviewNode on PullRequestReview {{ {REVIEW_FIELDS} }}"

DETAIL_FRAGMENT = f"""
fragment pr on PullRequest {{
  number title createdAt updatedAt isDraft mergeable mergeStateStatus
  author {{ login __typename }}
  authorAssociation additions deletions changedFiles
  headRefOid baseRefName
  labels(first: 30) {{ nodes {{ name }} }}
  reviewRequests(first: 50) {{ nodes {{ requestedReviewer {{ __typename ... on User {{ login }} ... on Team {{ name }} }} }} }}
  commits(last: 5) {{ nodes {{ commit {{ committedDate pushedDate }} }} }}
  statusCheckRollup {{
    contexts(first: 100) {{ totalCount pageInfo {{ hasNextPage endCursor }} nodes {{ {CONTEXT_FIELDS} }} }}
  }}
  reviews(last: 100) {{ totalCount pageInfo {{ hasPreviousPage startCursor }} nodes {{ {REVIEW_FIELDS} }} }}
  reviewThreads(first: 100) {{ nodes {{ isResolved }} }}
  reviewDecision
  files(first: 100) {{ totalCount pageInfo {{ hasNextPage endCursor }} nodes {{ path }} }}
}}
"""

OPEN_PAGE = """
query($owner: String!, $repo: String!, $after: String, $first: Int!) {
  rateLimit { limit cost remaining resetAt }
  repository(owner: $owner, name: $repo) {
    pullRequests(states: [OPEN], first: $first, after: $after, orderBy: {field: CREATED_AT, direction: DESC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes {
        number createdAt updatedAt isDraft mergeable headRefOid baseRefName changedFiles
        author { login }
        labels(first: 30) { nodes { name } }
      }
    }
  }
}
"""

OPEN_PAGE_WITH_FILES = """
query($owner: String!, $repo: String!, $after: String, $first: Int!) {
  rateLimit { limit cost remaining resetAt }
  repository(owner: $owner, name: $repo) {
    pullRequests(states: [OPEN], first: $first, after: $after, orderBy: {field: CREATED_AT, direction: DESC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes {
        number createdAt updatedAt isDraft mergeable headRefOid baseRefName changedFiles
        author { login }
        labels(first: 30) { nodes { name } }
        files(first: 100) { totalCount pageInfo { hasNextPage endCursor } nodes { path } }
      }
    }
  }
}
"""

OVERFLOW_HEAD = """
query($owner: String!, $repo: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
"""
OVERFLOW_TAIL = """
    }
  }
}
"""
REVIEWS_BEFORE = (
    OVERFLOW_HEAD
    + "reviews(last: 100, before: $cursor) { pageInfo { hasPreviousPage startCursor } nodes { ...reviewNode } }"
    + OVERFLOW_TAIL
    + REVIEW_FRAGMENT
)
FILES_AFTER = (
    OVERFLOW_HEAD
    + "files(first: 100, after: $cursor) { totalCount pageInfo { hasNextPage endCursor } nodes { path } }"
    + OVERFLOW_TAIL
)
CONTEXTS_AFTER = (
    OVERFLOW_HEAD
    + "statusCheckRollup { contexts(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor } nodes { "
    + CONTEXT_FIELDS
    + " } } }"
    + OVERFLOW_TAIL
)


def document(*parts: str) -> str:
    """Join query fragments and check that every brace is closed where it opens."""
    text = "\n".join(part.strip("\n") for part in parts)
    depth = 0
    for char in text:
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        if depth < 0:
            raise ValueError(f"unbalanced GraphQL document: {text[:80]!r}")
    if depth != 0:
        raise ValueError(f"unbalanced GraphQL document ({depth} unclosed): {text[:80]!r}")
    return text


def files_batch_query(numbers: list[int]) -> str:
    """One query fetching changed files for several PRs, addressed as ``p0..pN``."""
    aliases = " ".join(
        f"p{i}: pullRequest(number: {number}) {{ number headRefOid baseRefName changedFiles "
        "files(first: 100) { totalCount pageInfo { hasNextPage endCursor } nodes { path } } }"
        for i, number in enumerate(numbers)
    )
    return document(
        "query($owner: String!, $repo: String!) {",
        RATE_LIMIT,
        "repository(owner: $owner, name: $repo) {",
        aliases,
        "}",
        "}",
    )


def detail_query(numbers: list[int]) -> str:
    """One query carrying the full record of several PRs, addressed as ``p0..pN``."""
    aliases = " ".join(f"p{i}: pullRequest(number: {number}) {{ ...pr }}" for i, number in enumerate(numbers))
    return document(
        "query($owner: String!, $repo: String!) {",
        RATE_LIMIT,
        "repository(owner: $owner, name: $repo) {",
        aliases,
        "}",
        "}",
        DETAIL_FRAGMENT,
    )


def mergeable_query(numbers: list[int]) -> str:
    aliases = " ".join(f"p{i}: pullRequest(number: {number}) {{ number mergeable }}" for i, number in enumerate(numbers))
    return document(
        "query($owner: String!, $repo: String!) {",
        "repository(owner: $owner, name: $repo) {",
        aliases,
        "}",
        "}",
    )


OPEN_PAGE = document(OPEN_PAGE)
OPEN_PAGE_WITH_FILES = document(OPEN_PAGE_WITH_FILES)
REVIEWS_BEFORE = document(REVIEWS_BEFORE)
FILES_AFTER = document(FILES_AFTER)
CONTEXTS_AFTER = document(CONTEXTS_AFTER)
