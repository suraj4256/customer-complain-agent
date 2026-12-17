import os
from pathlib import Path

from dotenv import load_dotenv


# Load the real .env first so live tests get real keys. The dummy values
# below only fill gaps, which lets unit tests run on a machine without .env.
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

os.environ.setdefault("OPENAI_API_KEY", "test-key")
os.environ.setdefault("PINECONE_API_KEY", "test-key")
os.environ.setdefault("PINECONE_HOST", "test-host")
