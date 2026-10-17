import os

import pytest
from pydantic_ai import models
from pydantic_ai.models.test import TestModel

from hiking_planner.agent import agent


async def test_agent_runs_with_test_model():
    with agent.override(model=TestModel(custom_output_text="ok")):
        result = await agent.run("Easy hike from Bulle on Saturday")
    assert result.output == "ok"


@pytest.mark.llm
@pytest.mark.skipif(not os.getenv("ANTHROPIC_API_KEY"), reason="ANTHROPIC_API_KEY not set")
async def test_agent_real_llm_call(monkeypatch):
    monkeypatch.setattr(models, "ALLOW_MODEL_REQUESTS", True)
    result = await agent.run("Reply with the single word: Grüezi")
    assert "grüezi" in result.output.lower()
