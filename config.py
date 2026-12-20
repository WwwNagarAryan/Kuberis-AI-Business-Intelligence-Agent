import os
import tempfile

from dotenv import load_dotenv
from langchain_groq import ChatGroq

load_dotenv()

APP_TITLE = "AI Business Intelligence Agent"
# Uploads are refused above this size (HTTP 413). v1 keeps them in memory; v2 saves the
# typed table as Parquet under DATA_DIR/<random session id>/, never under the sent name.
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "20"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
# v2 sessions: each table is kept here as Parquet for 24 hours of no use.
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(tempfile.gettempdir(), "kuberis-sessions")
# Comma-separated origins allowed to call the API from another site. Empty: same site only.
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
MODEL_NAME = "openai/gpt-oss-120b"
TEMPERATURE = 0
# Groq's free tier rate-limits per minute; let the client ride out a 429
# rather than surfacing it as a failed request.
MAX_RETRIES = 4

def get_llm(
    model_name: str = MODEL_NAME,
    temperature: float = TEMPERATURE,
    max_retries: int = MAX_RETRIES,
) -> ChatGroq:
    """Create a ChatGroq LLM instance. Requires GROQ_API_KEY to already be set in the environment."""
    if not os.environ.get("GROQ_API_KEY"):
        raise EnvironmentError(
            "GROQ_API_KEY is not set. Add it to your .env file (see .env.example)."
        )
    return ChatGroq(model=model_name, temperature=temperature, max_retries=max_retries)


# python -m pip install -r requirements.txt
# uvicorn main:app --reload
