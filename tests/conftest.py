import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


@pytest.fixture(autouse=True)
def no_groq_key(monkeypatch):
    """Tests never call the model: run every test with no Groq key."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    import main

    main.SESSIONS.clear()
    with TestClient(main.app) as c:
        yield c
