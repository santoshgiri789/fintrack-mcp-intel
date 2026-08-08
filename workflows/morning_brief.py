"""
Morning Intelligence Brief Workflow (WF-01) — TASK 3: Complete this file.

This workflow runs every morning and gives the FinTrack engineering team
a concise, data-driven overview of what needs attention.

Data sources:
  - GitHub: open PRs needing review, open P0/P1 issues
  - PostgreSQL: services with elevated error rates overnight

Output: A markdown string with 4 required sections (see task description).
"""
from __future__ import annotations
import json

from mcp import github_tools, db_tools
from workflows.base import BaseWorkflow


class MorningBriefWorkflow(BaseWorkflow):
    name = "morning_brief"

    def execute(self) -> str:
        repo = self.config.GITHUB_REPO

        # 1–3. Gather the three data sources (each returns [] on failure,
        #      so the brief degrades gracefully instead of crashing).
        prs = github_tools.get_open_prs(self.mcp, repo)
        issues = github_tools.get_priority_issues(self.mcp, repo)
        alerts = db_tools.get_overnight_alerts()

        # 4. Load the prompt template.
        template = self._load_prompt("morning_brief.txt")

        # 5. Inject the data. We use .replace() rather than str.format()
        #    because the template contains literal {braces} in its JSON
        #    examples, which would confuse format().
        prompt = (
            template
            .replace("{{PRS_DATA}}", self._format_block(prs, "github_pull_requests"))
            .replace("{{ISSUES_DATA}}", self._format_block(issues, "github_issues"))
            .replace("{{ALERTS_DATA}}", self._format_block(alerts, "get_overnight_alerts"))
        )

        # 6–7. Ask Claude to compose the brief and return it.
        return self.mcp.ask(prompt)

    @staticmethod
    def _format_block(data: list[dict], source_name: str) -> str:
        """Render a data source as JSON, or an explicit no-data marker."""
        if not data:
            return f"NO_DATA (source: {source_name})"
        return json.dumps(data, indent=2)
