"""
GitHub MCP Tool Wrappers — TASK 2: Complete this file.

Each function wraps one or more GitHub MCP tool calls, handles errors
gracefully (returning [] on failure), and logs every call via AuditLogger.

The caller (workflow code) should never see an exception from this module.
"""
from __future__ import annotations
import sys
import time
from datetime import datetime, timezone, timedelta
from typing import TYPE_CHECKING

from mcp.audit import AuditLogger

if TYPE_CHECKING:
    from mcp.client import MCPClient


_audit = AuditLogger()


def _parse_ts(value: str | None) -> datetime | None:
    """Parse an ISO 8601 timestamp like '2026-04-18T10:00:00Z' into a datetime."""
    if not value:
        return None
    try:
        # fromisoformat doesn't accept a trailing 'Z' on older Pythons — normalise it.
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _days_since(created_at: str | None) -> int:
    """How many whole days ago the given ISO timestamp was."""
    created = _parse_ts(created_at)
    if created is None:
        return 0
    return max(0, (datetime.now(timezone.utc) - created).days)


def get_open_prs(mcp: "MCPClient", repo: str, min_age_days: int = 1) -> list[dict]:
    """
    Fetch open, non-draft pull requests older than min_age_days.

    Returns a list of dicts with: number, title, author, days_open, review_count.
    Returns [] on any error (after logging it).
    """
    tool_input = {"repo": repo, "state": "open"}
    start = time.perf_counter()
    try:
        raw = mcp.call("github_pull_requests", tool_input)
        duration_ms = int((time.perf_counter() - start) * 1000)

        prs = raw.get("pull_requests", []) if isinstance(raw, dict) else []
        result: list[dict] = []
        for pr in prs:
            if pr.get("draft"):
                continue  # drafts are not ready for review
            days_open = _days_since(pr.get("created_at"))
            if days_open < min_age_days:
                continue  # too fresh — give the author a day
            result.append({
                "number": pr.get("number"),
                "title": pr.get("title", ""),
                "author": (pr.get("user") or {}).get("login", "unknown"),
                "days_open": days_open,
                "review_count": len(pr.get("reviews") or []),
            })

        _audit.log(workflow="github_tools", tool="github_pull_requests",
                   tool_input=tool_input, status="success", duration_ms=duration_ms)
        return result

    except Exception as exc:
        duration_ms = int((time.perf_counter() - start) * 1000)
        _audit.log(workflow="github_tools", tool="github_pull_requests",
                   tool_input=tool_input, status="error", duration_ms=duration_ms)
        print(f"[github_tools] WARNING: get_open_prs failed: {exc}", file=sys.stderr)
        return []


def get_priority_issues(
    mcp: "MCPClient",
    repo: str,
    labels: list[str] | None = None,
) -> list[dict]:
    """
    Fetch open issues matching any of the given labels.

    Returns a list of dicts with: number, title, priority, assignee, days_open.
    Sorted by priority (P0 first), then by days_open descending.
    Returns [] on any error.
    """
    if labels is None:
        labels = ["P0", "P1"]

    tool_input = {"repo": repo, "state": "open", "labels": labels}
    start = time.perf_counter()
    try:
        raw = mcp.call("github_issues", tool_input)
        duration_ms = int((time.perf_counter() - start) * 1000)

        issues = raw.get("issues", []) if isinstance(raw, dict) else []
        result: list[dict] = []
        for issue in issues:
            issue_labels = [l.get("name") for l in (issue.get("labels") or [])]
            # The issue's priority = the first requested label it carries.
            priority = next((lb for lb in labels if lb in issue_labels), None)
            if priority is None:
                continue  # doesn't match any requested label
            assignee = issue.get("assignee")
            result.append({
                "number": issue.get("number"),
                "title": issue.get("title", ""),
                "priority": priority,
                "assignee": (assignee or {}).get("login", "unassigned")
                            if assignee else "unassigned",
                "days_open": _days_since(issue.get("created_at")),
            })

        # Sort: requested label order first (P0 before P1), oldest first within same priority.
        label_rank = {label: i for i, label in enumerate(labels)}
        result.sort(key=lambda x: (label_rank.get(x["priority"], len(labels)),
                                   -x["days_open"]))

        _audit.log(workflow="github_tools", tool="github_issues",
                   tool_input=tool_input, status="success", duration_ms=duration_ms)
        return result

    except Exception as exc:
        duration_ms = int((time.perf_counter() - start) * 1000)
        _audit.log(workflow="github_tools", tool="github_issues",
                   tool_input=tool_input, status="error", duration_ms=duration_ms)
        print(f"[github_tools] WARNING: get_priority_issues failed: {exc}", file=sys.stderr)
        return []


def search_recent_commits(
    mcp: "MCPClient",
    repo: str,
    service: str,
    hours: int = 4,
) -> list[dict]:
    """
    Find commits touching files under services/{service}/ in the last N hours.

    Returns a list of dicts with: sha_short, author, message, timestamp, files_changed.
    Returns [] on any error.
    """
    tool_input = {"repo": repo, "path": f"services/{service}/"}
    start = time.perf_counter()
    try:
        raw = mcp.call("github_commits", tool_input)
        duration_ms = int((time.perf_counter() - start) * 1000)

        commits = raw.get("commits", []) if isinstance(raw, dict) else []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        result: list[dict] = []
        for c in commits:
            commit_meta = c.get("commit") or {}
            ts_str = (commit_meta.get("author") or {}).get("date")
            ts = _parse_ts(ts_str)
            if ts is None or ts < cutoff:
                continue  # outside the time window
            message = (commit_meta.get("message") or "").split("\n")[0]
            result.append({
                "sha_short": (c.get("sha") or "")[:7],
                "author": (c.get("author") or {}).get("login", "unknown"),
                "message": message,
                "timestamp": ts_str,
                "files_changed": len(c.get("files") or []),
            })

        _audit.log(workflow="github_tools", tool="github_commits",
                   tool_input=tool_input, status="success", duration_ms=duration_ms)
        return result

    except Exception as exc:
        duration_ms = int((time.perf_counter() - start) * 1000)
        _audit.log(workflow="github_tools", tool="github_commits",
                   tool_input=tool_input, status="error", duration_ms=duration_ms)
        print(f"[github_tools] WARNING: search_recent_commits failed: {exc}", file=sys.stderr)
        return []
