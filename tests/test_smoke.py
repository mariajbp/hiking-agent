import os

import pytest
from pydantic_ai import models

from hiking_planner.agent import plan_hike


@pytest.mark.llm
@pytest.mark.skipif(not os.getenv("ANTHROPIC_API_KEY"), reason="ANTHROPIC_API_KEY not set")
async def test_agent_real_llm_call(monkeypatch):
    # Out-of-scope requests need no tool calls, so this stays cheap.
    monkeypatch.setattr(models, "ALLOW_MODEL_REQUESTS", True)
    plan = await plan_hike("Plan a 4-day hut-to-hut trek in the Valais.")
    assert plan.out_of_scope
