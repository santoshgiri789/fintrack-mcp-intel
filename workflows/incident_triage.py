"""
Incident Triage Workflow (WF-02) — TASK 4: Complete this file.

Triggered during a live incident. Chains 4 MCP calls to diagnose
the probable cause and recommend an action.

Output: A JSON dict matching the IncidentReport schema below.
"""
from __future__ import annotations
import json
import sys
from typing import TypedDict

from mcp import github_tools, db_tools
from workflows.base import BaseWorkflow


class IncidentReport(TypedDict):
    """The exact JSON schema your workflow must return."""
    service:             str
    error_rate_now:      float    # errors/second in last 5 min
    error_rate_30min_avg: float   # errors/second averaged over 30 min
    likely_cause:        str      # Claude's inference (1–2 sentences)
    recent_deploys:      list[str]  # list of "sha: message" strings
    recommended_action:  str      # specific next step
    escalate:            bool     # True if on-call should be paged


# Fallback returned when parsing fails or a critical error occurs
ESCALATE_FALLBACK: IncidentReport = {
    "service":              "unknown",
    "error_rate_now":       -1.0,
    "error_rate_30min_avg": -1.0,
    "likely_cause":         "Triage workflow failed — see stderr for details",
    "recent_deploys":       [],
    "recommended_action":   "Page on-call immediately — automated triage unavailable",
    "escalate":             True,
}

REQUIRED_KEYS = [
    "service", "error_rate_now", "error_rate_30min_avg",
    "likely_cause", "recent_deploys", "recommended_action", "escalate",
]


class IncidentTriageWorkflow(BaseWorkflow):
    name = "incident_triage"

    def execute(self, service_name: str = "payments") -> IncidentReport:
        repo = self.config.GITHUB_REPO

        # 1. Error rate averaged over the last 30 minutes.
        rate_30 = self._safe(lambda: db_tools.get_error_rate(service_name, window_minutes=30),
                             "db_tools.get_error_rate(30min)", default={})

        # 2. Commits touching this service in the last 4 hours.
        commits = self._safe(lambda: github_tools.search_recent_commits(
                                 self.mcp, repo, service_name, hours=4),
                             "github_tools.search_recent_commits", default=[])

        # 3. Open bug issues labelled for this service.
        bugs = self._safe(lambda: github_tools.get_priority_issues(
                              self.mcp, repo, labels=["bug", service_name]),
                          "github_tools.get_priority_issues", default=[])

        # 4. Current snapshot — last 5 minutes. By now Claude will also see
        #    the commits, so it can correlate a spike with a specific deploy.
        rate_now = self._safe(lambda: db_tools.get_error_rate(service_name, window_minutes=5),
                              "db_tools.get_error_rate(5min)", default={})

        # 5–6. Load the prompt template and inject the data.
        template = self._load_prompt("incident_triage.txt")
        prompt = (
            template
            .replace("{{SERVICE_NAME}}", service_name)
            .replace("{{ERROR_RATE_30MIN}}", json.dumps(rate_30, indent=2))
            .replace("{{ERROR_RATE_NOW}}", json.dumps(rate_now, indent=2))
            .replace("{{RECENT_COMMITS}}", json.dumps(commits, indent=2))
            .replace("{{OPEN_BUGS}}", json.dumps(bugs, indent=2))
        )

        # 7. Ask Claude for the triage verdict.
        response = self.mcp.ask(prompt)

        # 8–9. Parse strictly; anything malformed → fail safe.
        report = self._parse_report(response, service_name)
        return report

    # ── helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _safe(fn, label: str, default):
        """Run one MCP/data call; on any exception log to stderr and continue."""
        try:
            return fn()
        except Exception as exc:
            print(f"[incident_triage] WARNING: {label} failed: {exc}", file=sys.stderr)
            return default

    @staticmethod
    def _parse_report(response: str, service_name: str) -> IncidentReport:
        """Parse Claude's response into an IncidentReport, or fail safe."""
        text = (response or "").strip()

        # Claude sometimes wraps JSON in markdown fences despite instructions —
        # strip them before parsing.
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
            text = text.strip()

        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError(f"Expected JSON object, got {type(data).__name__}")
            missing = [k for k in REQUIRED_KEYS if k not in data]
            if missing:
                raise ValueError(f"Missing required keys: {missing}")
            # Normalise numeric types (Claude may emit ints where floats expected).
            data["error_rate_now"] = float(data["error_rate_now"])
            data["error_rate_30min_avg"] = float(data["error_rate_30min_avg"])
            data["escalate"] = bool(data["escalate"])
            return data  # type: ignore[return-value]
        except (json.JSONDecodeError, ValueError, TypeError) as exc:
            print(f"[incident_triage] ERROR: could not parse Claude response as "
                  f"IncidentReport: {exc}", file=sys.stderr)
            print(f"[incident_triage] Raw response was:\n{response}", file=sys.stderr)
            fallback = dict(ESCALATE_FALLBACK)
            fallback["service"] = service_name
            return fallback  # type: ignore[return-value]
