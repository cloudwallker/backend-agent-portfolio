"""Compare one signed handover with the policy library in one read transaction."""
from stays import check_night


def night_change(signed, current):
    if current["eligible_cents"] is None:
        return "needs_review"
    if any(current[k] != signed[k] for k in ("cap_cents", "eligible_cents", "excess_cents")):
        return "amount_changed"
    def by_clause(citation):
        return citation["id"]
    if sorted(signed["citations"], key=by_clause) != sorted(current["citations"], key=by_clause):
        return "evidence_changed"
    return "unchanged"


def compare_handover(app, db, handover):
    rows = []
    for signed in handover["nights"]:
        city, day, paid = (signed[k] for k in ("city", "date", "paid_cents"))
        current = check_night(app, db, city, day, paid, handover["role"], record=False)
        rows.append({"date": day, "city": city, "paid_cents": paid, "signed": signed,
                     "current": current, "change": night_change(signed, current)})
    pending = sum(row["change"] == "needs_review" for row in rows)
    changed = sum(row["change"] != "unchanged" for row in rows)
    current_total = None if pending else sum(row["current"]["eligible_cents"] for row in rows)
    delta = None if pending else current_total - handover["eligible_cents"]
    return {"handover": handover, "nights": rows, "changed_nights": changed, "pending_nights": pending,
            "eligible_cents": current_total, "delta_eligible_cents": delta,
            "next_action": "resolve_evidence" if pending else "review_changes" if changed else "retain_handover"}
