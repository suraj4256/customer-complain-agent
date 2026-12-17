from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    OPENAI_API_KEY: str
    OPENAI_MODEL: str = "gpt-4o-mini"

    PINECONE_API_KEY: str
    PINECONE_HOST: str
    PINECONE_NAMESPACE: str = "northstar-evidence"

    # Lets a request ask for a fake search outage, for demos and evaluation.
    # Turn off anywhere real users can reach the API.
    ALLOW_FAILURE_SIMULATION: bool = True

    # Absolute path so the app also works when started from another folder,
    # e.g. `streamlit run frontend/streamlit_app.py`.
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
