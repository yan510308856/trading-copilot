TRANSITIONS = {
    "queued": {"stage1", "failed"},
    "stage1": {"stage2", "failed"},
    "stage2": {"awaiting_clarification", "completed", "partial_stage1_only", "failed"},
    "awaiting_clarification": {"stage2"},
}


def allowed(current, target):
    return current in TRANSITIONS and (
        target in TRANSITIONS[current] or target in {"cancelled", "superseded", "expired"}
    )
