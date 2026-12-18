import json

from app.db.records import rows


def items(db, rid):
    result = rows(
        db,
        """SELECT i.*,c.symbol,c.cutoff_ts,c.case_category,c.complexity,c.segment_group_id
        FROM eval_run_items i JOIN eval_cases c ON i.eval_case_id=c.id
        WHERE i.eval_run_id=? ORDER BY i.eval_case_id,i.variant_label,i.repeat_idx""",
        (rid,),
    )
    for r in result:
        r.update(json.loads(r.pop("scores_json") or "{}"))
    return result


def archived_items(path):
    """Use only the complete detail section, not the repeated error examples."""
    from html import unescape

    details = path.read_text(encoding="utf-8").split("## 逐题明细", 1)[1]
    return [
        json.loads("{" + unescape(block.split("\n\n{", 1)[1].split("</pre>", 1)[0]))
        for block in details.split("<details>")[1:]
    ]
