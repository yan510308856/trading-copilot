import json

import pytest
from app.db.repositories import jobs


class Fake:
    def __init__(self, *script):
        self.script = list(script)
        self.calls = []

    def check(self, provider):
        pass

    async def send(self, provider, body):
        self.calls.append(body)
        value = self.script.pop(0)
        if isinstance(value, Exception):
            raise value
        return {
            "usage": {"prompt_tokens": 60, "completion_tokens": 20},
            "choices": [{"message": {"content": json.dumps(value)}}],
        }


@pytest.fixture
def fake():
    return Fake


@pytest.fixture
def queued(db, plan, manifest):
    return jobs.start(db, plan["id"], plan["current_version_id"], manifest["id"])


@pytest.fixture
def blind():
    return dict(
        schema_version="1.0",
        references=[],
        trend_context=dict(regime="range", summary="横盘", evidence_refs=["AAPL/D/2024-01-01"]),
        pattern=dict(
            name="double_bottom",
            structure_status="candidate",
            components=[],
            key_level_behavior="待确认",
            supporting_reasons=[],
            counter_reasons=[],
            rule_version_ids=[],
            data_gaps=[],
        ),
    )


@pytest.fixture
def comparison():
    return dict(
        schema_version="1.0",
        references=[],
        advice=[],
        clarification_question=None,
        pattern_verdict=dict(
            final_pattern_name="double_bottom",
            final_structure_status="candidate",
            unchanged_from_stage1=True,
            objective_delta_reason=None,
            new_evidence_or_rule_refs=[],
        ),
        conditions=[
            dict(
                condition_id=k,
                description="条件",
                status="met",
                program_fact_check="",
                explanation="核对",
                evidence_refs=["AAPL/D/2024-01-01"],
                rule_version_ids=[],
            )
            for k in ("e", "x")
        ],
    )
