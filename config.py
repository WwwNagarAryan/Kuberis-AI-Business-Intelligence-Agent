import os

from dotenv import load_dotenv
from langchain_groq import ChatGroq

load_dotenv()

APP_TITLE = "AI Business Intelligence Agent"
# Uploads are kept in memory only and refused above this size (HTTP 413).
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "20"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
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
