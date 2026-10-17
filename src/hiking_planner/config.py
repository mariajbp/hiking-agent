from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

ZURICH = ZoneInfo("Europe/Zurich")

# Pydantic AI reads the provider key (ANTHROPIC_API_KEY) from os.environ, not from Settings.
load_dotenv()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HP_", env_file=".env", extra="ignore")

    llm_model: str = "anthropic:claude-opus-5-5"


settings = Settings()
