# CLAUDE.md — FinTrack MCP Engineering Intelligence Platform

## System Purpose

The FinTrack MCP Engineering Intelligence Platform is a Claude Code-powered
operational tool for FinTrack's 60-person engineering team. It connects
Claude to live business data sources (GitHub and PostgreSQL) via MCP and
answers operational questions — "what needs review this morning?", "why is
the payments service failing?" — in under 60 seconds instead of the 20–35
minutes of manual tool-switching they previously required. It is used daily
by engineers for standup preparation (WF-01) and on-demand during live
incidents (WF-02). All access is read-only, every tool call is audited, and
all outputs are grounded strictly in the retrieved data.

## MCP Server Registry

| Server      | URL                             | Access    | Owner            |
|-------------|---------------------------------|-----------|------------------|
| github-mcp  | https://api.github.com/mcp/sse  | Read-only | Platform team    |
| pg-mcp      | https://mcp.postgres.io/sse     | Read-only | Data engineering |

## Workflows

### WF-01: Morning Intelligence Brief
- **Trigger:** `python main.py --workflow morning-brief`
- **MCP tools (in order):**
  1. `github_pull_requests` (via `github_tools.get_open_prs`) — open, non-draft PRs older than 1 day
  2. `github_issues` (via `github_tools.get_priority_issues`) — open P0/P1 issues
  3. `db_tools.get_overnight_alerts()` — services with elevated overnight error rates
- **Output:** A markdown string with exactly four sections in fixed order:
  `## PRs_NEEDING_REVIEW`, `## OPEN_P0_P1`, `## OVERNIGHT_DB_ALERTS`,
  `## ACTION_ITEMS` (exactly 3 bullets). Empty data sources render as
  "No data returned from [source_name]" under their section header.

### WF-02: Incident Triage
- **Trigger:** `python main.py --workflow incident-triage --service <name>`
- **MCP tools (in order):**
  1. `db_tools.get_error_rate(service, window_minutes=30)` — 30-minute average
  2. `github_commits` (via `github_tools.search_recent_commits`) — commits to `services/<name>/` in last 4 hours
  3. `github_issues` (via `github_tools.get_priority_issues`, labels `['bug', <service>]`) — known bugs
  4. `db_tools.get_error_rate(service, window_minutes=5)` — current snapshot for trend comparison
- **Output:** A JSON object matching the `IncidentReport` schema:
  `{"service": str, "error_rate_now": float, "error_rate_30min_avg": float,
  "likely_cause": str, "recent_deploys": list[str], "recommended_action": str,
  "escalate": bool}`. Escalates when the current rate exceeds 3× the 30-minute
  average, or when data is too incomplete to rule out an incident. If Claude
  returns malformed JSON, the workflow returns `ESCALATE_FALLBACK`
  (escalate=true) and logs the raw response to stderr.

## Architecture Rules

1. All tokens via environment variables only — NEVER hardcode credentials
2. Every MCP tool call must be logged via audit.log()
3. No PII flows through any prompt — use aggregated data only
4. Tool wrappers must degrade gracefully — on any error they log a warning
   and return empty data ([] or {}); exceptions never propagate to callers,
   and a workflow must always produce a (possibly partial) result
5. LLM output consumed by machines is untrusted input — it must be
   schema-validated (required keys and types) before use, and any
   validation failure must fail safe (escalate=true), never fail silent

## Prompt Templates

### morning_brief.txt

```
You are the engineering operations assistant for FinTrack, a real-time
financial monitoring SaaS. Every morning you produce the Morning
Intelligence Brief that the engineering team reads before standup.

Below are three data blocks gathered from live systems. Use ONLY this
data — never invent PRs, issues, or alerts that are not listed.

=== OPEN PULL REQUESTS (github_pull_requests) ===
{{PRS_DATA}}

=== OPEN P0/P1 ISSUES (github_issues) ===
{{ISSUES_DATA}}

=== OVERNIGHT DB ALERTS (get_overnight_alerts) ===
{{ALERTS_DATA}}

Produce a markdown brief with EXACTLY these four sections, using these
EXACT headers, in this EXACT order, and nothing before or after them:

## PRs_NEEDING_REVIEW
## OPEN_P0_P1
## OVERNIGHT_DB_ALERTS
## ACTION_ITEMS

Formatting rules — follow every one:
1. Under PRs_NEEDING_REVIEW: one bullet per PR — "#<number> <title> — @<author>, open <days_open> days, <review_count> reviews".
2. Under OPEN_P0_P1: one bullet per issue — "[<priority>] #<number> <title> — assignee: <assignee>, open <days_open> days". List P0 items before P1.
3. Under OVERNIGHT_DB_ALERTS: one bullet per alert — "<service>: error rate <error_rate>% at hour <hour_utc> UTC (baseline <baseline>%, +<delta_pct>%)". Order by delta_pct descending.
4. Under ACTION_ITEMS: EXACTLY 3 bullet points. Each must be a concrete, prioritised action derived from the data above (e.g. review the oldest PR, assign the unassigned P0, investigate the worst overnight alert). Never more than 3, never fewer than 3.
5. If a data block above says NO_DATA, the section must still appear and contain exactly one line: "No data returned from <source name>" — using the source name shown in that block's parentheses.
6. Keep each bullet to one line. No introduction, no sign-off, no commentary outside the four sections.
```

### incident_triage.txt

```
You are the automated incident triage system for FinTrack, a real-time
financial monitoring SaaS with a 99.95% uptime SLA. An engineer has
triggered triage for a service that may be experiencing an incident.

Analyse ONLY the data below. Never invent commits, bugs, or numbers
that are not present in the data.

SERVICE UNDER INVESTIGATION: {{SERVICE_NAME}}

=== ERROR RATE — LAST 30 MINUTES (average) ===
{{ERROR_RATE_30MIN}}

=== ERROR RATE — LAST 5 MINUTES (current snapshot) ===
{{ERROR_RATE_NOW}}

=== COMMITS TO THIS SERVICE IN THE LAST 4 HOURS ===
{{RECENT_COMMITS}}

=== OPEN BUG ISSUES FOR THIS SERVICE ===
{{OPEN_BUGS}}

Your job:
1. Compare the current 5-minute error rate against the 30-minute average
   to judge the trend (worsening, stable, or recovering).
2. Correlate any error spike with the recent commits — a deploy shortly
   before the spike is the strongest signal of cause.
3. Check whether an open bug already describes this problem.
4. Produce a triage verdict.

Return a JSON object matching EXACTLY this schema:
{
  "service": str,
  "error_rate_now": float,
  "error_rate_30min_avg": float,
  "likely_cause": str,
  "recent_deploys": list[str],
  "recommended_action": str,
  "escalate": bool
}

Escalation rule: set escalate to true if error_rate_now is greater than
3 times error_rate_30min_avg. Also set escalate to true if the data is
too incomplete to rule out an ongoing incident. Otherwise set it false.

If a data block is empty ([] or {}), state in likely_cause that the
corresponding signal was unavailable, and factor that uncertainty into
your escalate decision.

Return ONLY the JSON object. No preamble, no explanation, no markdown.
```
