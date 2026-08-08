# Mini Project — Answers

**Name:** Santosh
**Date:** 2026-08-08

---

## Q1 — MCP tool call vs regular API call

A regular API call is hardcoded by the developer — my program decides exactly which endpoint to call, when, and in what order, so the logic lives in my code. An MCP tool call is chosen by Claude itself: I only describe what tools exist, and Claude decides which tool to use, with what inputs, based on the question it is answering and the results it has already seen. This matters because Claude can chain tools in orders I never programmed and adapt to what the data shows. One set of tools can therefore answer many different questions without any code changes — the intelligence moves from my code into the model.

## Q2 — Tool call JSON structure sketch

In `mcp/client.py`, the client sends a `messages.create` request that includes an `mcp_servers` list (server name, URL, and authorization token). Claude then responds with a tool-use block that names the tool and its input. For fetching open issues labelled 'P0', the tool call Claude sends to the github-mcp server looks roughly like:

```json
{
  "type": "mcp_tool_use",
  "server_name": "github-mcp",
  "name": "github_issues",
  "input": {
    "repo": "instructor/fintrack-backend-lab",
    "state": "open",
    "labels": ["P0"]
  }
}
```

The server executes it and returns a matching `mcp_tool_result` block, which `client.py` parses back into JSON for the workflow.

## Q3 — Why read-only PAT?

The PAT must be read-only to follow the principle of least privilege — every workflow in this project only queries data, so the token should not be able to do anything more. If a write-enabled token were compromised while an attacker had access to Claude's MCP session, they could push malicious commits, merge unreviewed pull requests, delete branches, or tamper with releases — effectively a supply-chain attack on the whole codebase. With a read-only token, the worst case is information disclosure (they can view repository data), which is a far smaller blast radius.

## Q4 — BaseWorkflow.run() pattern

Before calling `execute()`, `run()` announces the workflow start and records a high-precision start time. After `execute()` returns, it calculates the elapsed milliseconds and prints a completion message; if `execute()` raises, it prints the failure with the elapsed time, dumps the traceback, and re-raises. This is useful for governance because every workflow automatically gets identical timing, logging, and error reporting — no author can forget or skip it, since the pattern lives in the base class rather than in each workflow. It creates one consistent, observable "wrapper" around all business logic, which is exactly where audit and monitoring belong.

## Q5 — AuditLogger fields and input_hash

Every entry must contain: `timestamp` (ISO 8601 UTC), `workflow` (which workflow made the call), `tool` (the MCP tool name), `input_hash` (SHA-256 of the input JSON), `status` ('success' or 'error'), and `duration_ms` (wall-clock time of the call). The raw input is hashed instead of stored because tool inputs may contain sensitive values or PII, and an audit log is long-lived and widely readable — storing raw inputs would turn the governance record itself into a data leak. The SHA-256 digest still lets us prove that a specific call was made with a specific input (by re-hashing and comparing) without ever exposing the input's contents.

## Q6 — FINTRACK_PG_READ_URL naming

It is named READ because the connection string belongs to a read-only database user (the template literally uses `readonly` as the username), so the database itself rejects any write on this connection — the name makes that access level obvious to anyone reading the code. If a query ever genuinely required write access, I would not upgrade this URL; I would add a separate variable such as `FINTRACK_PG_WRITE_URL` backed by a narrowly-scoped write user, keep all read queries on the read-only connection, and make sure every write path is audit-logged. Keeping read and write credentials separate means the common path stays low-risk and the dangerous path stays visible and controllable.

## Q7 — Incident triage — why two DB queries?

The first query measures the error rate over a 30-minute window — the average that tells us how bad the incident has been overall. The second query, over only the last 5 minutes, measures the current pulse: is the service still failing right now, getting worse, or already recovering? By the time Claude makes the second call it has also seen the recent commits and related bug issues, so it can correlate the fresh reading with a specific deploy (for example, "errors began right after commit a3f9c2 touched services/payments"). Comparing `error_rate_now` against `error_rate_30min_avg` is what lets Claude judge the trend and make a sound `escalate` decision instead of reacting to a stale average.

## Q8 — Graceful degradation pseudocode

```
FUNCTION run_workflow_with_degradation:
    results = empty dict
    degraded = false

    FOR EACH step IN [db_error_rate, github_commits, github_issues, db_current_rate]:
        TRY:
            results[step] = call MCP tool for step
            audit.log(step, status="success")
        CATCH tool unavailable / timeout:
            audit.log(step, status="error")
            print warning to stderr ("github-mcp unavailable, continuing")
            results[step] = "UNAVAILABLE"
            degraded = true
            CONTINUE to next step        # never abort the whole workflow

    build final output from results
    FOR EACH section whose data is "UNAVAILABLE":
        mark section as "No data returned from [tool_name]"

    IF degraded AND workflow is incident triage:
        set escalate = true              # missing data during an incident
                                         # means a human must look at it
    RETURN partial result to the user
```

The key ideas: every tool call is individually wrapped, a failure is logged and replaced with a placeholder rather than crashing, the remaining tools still run, the output clearly marks which sections are partial, and when data is missing during an incident we fail safe by escalating to a human.
