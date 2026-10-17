from pydantic_ai import models

# Safety net: any test that reaches a real LLM fails instead of spending money.
models.ALLOW_MODEL_REQUESTS = False
