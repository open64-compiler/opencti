"""Read-only presentation of recorded run state; never manufacture final totals."""


def run_presentation(run):
    raw_state = run.get("state")
    state = raw_state if isinstance(raw_state, str) and raw_state else "unknown"
    totals = run.get("totals")
    coherent = (isinstance(totals, list) and len(totals) == 3
                and all(type(value) is int and value >= 0 for value in totals)
                and totals[0] == totals[1] + totals[2])
    issues = []
    if not isinstance(raw_state, str) or not raw_state:
        issues.append("Recorded run state is missing or invalid.")
    if run.get("normalization") == "unreconciled":
        issues.append("Recorded counts have not been reconciled.")
    if totals is not None and not coherent:
        issues.append("Recorded totals are inconsistent; inspect the original log.")
    if state == "completed" and totals is None:
        issues.append("Final totals are unavailable.")
    complete = state == "completed" and coherent and not issues
    label = {
        "planned": "Queued", "collecting": "Collecting evidence", "incomplete": "Incomplete",
        "unknown": "Unknown - last observation only", "stale": "Stale observation",
        "unavailable": "Unavailable", "recovering": "Recovering", "cancelled": "Cancelled",
    }.get(state, str(state).replace("_", " ").capitalize())
    if state == "completed" and issues:
        label = "Needs reconciliation"
    return {"label": label, "complete": complete, "totals": totals if complete else None,
            "observed_totals": totals if coherent else None, "issues": issues}
