from pydantic_ai import Agent

from hiking_planner.config import settings

agent = Agent(
    settings.llm_model,
    instructions="You plan day hikes in Switzerland by public transport.",
    defer_model_check=True,
)
