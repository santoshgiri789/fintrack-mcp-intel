"""
Integration tests for workflows — TASK 5: Write 3 tests here.

Use unittest.mock to mock MCP calls — never make real API calls in tests.
"""
import json
import pytest
from unittest.mock import MagicMock, patch

from workflows.morning_brief import MorningBriefWorkflow
from workflows.incident_triage import IncidentTriageWorkflow, ESCALATE_FALLBACK


# ── shared fakes ─────────────────────────────────────────────────────────────

def _make_mcp_and_config():
    """A fake MCPClient and Config, good enough for any workflow."""
    mcp = MagicMock()
    config = MagicMock()
    config.GITHUB_REPO = "owner/repo"
    return mcp, config


SAMPLE_PRS = [
    {"number": 42, "title": "Fix payments timeout", "author": "alice",
     "days_open": 3, "review_count": 1},
]
SAMPLE_ISSUES = [
    {"number": 100, "title": "Payment crash", "priority": "P0",
     "assignee": "eve", "days_open": 2},
]
SAMPLE_ALERTS = [
    {"service": "payments", "hour_utc": 3, "error_rate": 0.9,
     "baseline": 0.3, "delta_pct": 200.0},
]
SAMPLE_COMMITS = [
    {"sha_short": "abc123d", "author": "grace", "message": "Fix retry logic",
     "timestamp": "2026-08-08T05:00:00Z", "files_changed": 2},
]


# ── Test 1: morning brief structure ──────────────────────────────────────────

def test_morning_brief_structure():
    """Mock all MCP calls; the returned brief must contain all 4 section headers."""
    mcp, config = _make_mcp_and_config()

    fake_brief = (
        "## PRs_NEEDING_REVIEW\n- #42 Fix payments timeout — @alice, open 3 days, 1 reviews\n"
        "## OPEN_P0_P1\n- [P0] #100 Payment crash — assignee: eve, open 2 days\n"
        "## OVERNIGHT_DB_ALERTS\n- payments: error rate 0.9% at hour 3 UTC (baseline 0.3%, +200.0%)\n"
        "## ACTION_ITEMS\n- Review PR #42\n- Assign P0 #100\n- Investigate payments alert\n"
    )
    mcp.ask.return_value = fake_brief

    with patch("workflows.morning_brief.github_tools.get_open_prs",
               return_value=SAMPLE_PRS), \
         patch("workflows.morning_brief.github_tools.get_priority_issues",
               return_value=SAMPLE_ISSUES), \
         patch("workflows.morning_brief.db_tools.get_overnight_alerts",
               return_value=SAMPLE_ALERTS):
        workflow = MorningBriefWorkflow(mcp=mcp, config=config)
        result = workflow.execute()

    assert isinstance(result, str)
    for header in ["## PRs_NEEDING_REVIEW", "## OPEN_P0_P1",
                   "## OVERNIGHT_DB_ALERTS", "## ACTION_ITEMS"]:
        assert header in result, f"Missing section header: {header}"

    # The prompt sent to Claude must contain the injected sample data.
    prompt_sent = mcp.ask.call_args[0][0]
    assert "Fix payments timeout" in prompt_sent
    assert "Payment crash" in prompt_sent


# ── Test 2: incident triage returns valid schema ─────────────────────────────

def test_incident_triage_valid_json():
    """Mock MCP calls; execute() must return a dict with all required keys and types."""
    mcp, config = _make_mcp_and_config()

    claude_reply = json.dumps({
        "service": "payments",
        "error_rate_now": 1.2,
        "error_rate_30min_avg": 0.3,
        "likely_cause": "Spike began after deploy abc123d touched retry logic.",
        "recent_deploys": ["abc123d: Fix retry logic"],
        "recommended_action": "Roll back commit abc123d",
        "escalate": True,
    })
    mcp.ask.return_value = claude_reply

    with patch("workflows.incident_triage.db_tools.get_error_rate",
               return_value={"service": "payments", "error_rate": 0.3}), \
         patch("workflows.incident_triage.github_tools.search_recent_commits",
               return_value=SAMPLE_COMMITS), \
         patch("workflows.incident_triage.github_tools.get_priority_issues",
               return_value=[]):
        workflow = IncidentTriageWorkflow(mcp=mcp, config=config)
        result = workflow.execute(service_name="payments")

    assert isinstance(result, dict)
    expected_types = {
        "service": str,
        "error_rate_now": float,
        "error_rate_30min_avg": float,
        "likely_cause": str,
        "recent_deploys": list,
        "recommended_action": str,
        "escalate": bool,
    }
    for key, expected_type in expected_types.items():
        assert key in result, f"Missing key: {key}"
        assert isinstance(result[key], expected_type), (
            f"Key {key} has type {type(result[key]).__name__}, "
            f"expected {expected_type.__name__}"
        )
    assert result["service"] == "payments"


# ── Test 3: incident triage degrades gracefully ──────────────────────────────

def test_incident_triage_degraded():
    """First db_tools call raises; execute() must return a fallback with
    escalate=True — never an unhandled exception."""
    mcp, config = _make_mcp_and_config()

    # Claude's reply is garbage too — the workflow must survive both failures.
    mcp.ask.return_value = "SYSTEM ERROR: cannot analyse"

    with patch("workflows.incident_triage.db_tools.get_error_rate",
               side_effect=RuntimeError("pg-mcp connection refused")), \
         patch("workflows.incident_triage.github_tools.search_recent_commits",
               return_value=[]), \
         patch("workflows.incident_triage.github_tools.get_priority_issues",
               return_value=[]):
        workflow = IncidentTriageWorkflow(mcp=mcp, config=config)
        result = workflow.execute(service_name="payments")  # must NOT raise

    assert isinstance(result, dict)
    assert result["escalate"] is True, "Degraded triage must escalate to a human"
    assert result["service"] == "payments", "Fallback must carry the service name"
    # Everything else matches the documented fallback shape.
    for key in ESCALATE_FALLBACK:
        assert key in result, f"Fallback missing key: {key}"
