"""Pytest fixtures: isolated data directory, live mock LLM, Flask test client."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

for key in list(os.environ):
    if key.endswith("_API_KEY") or key.startswith("PAPERWEAVE_"):
        del os.environ[key]

# Must be set before importing app.py (it initialises storage at import time).
os.environ["PAPERWEAVE_DATA"] = tempfile.mkdtemp(prefix="paperweave_test_")
os.environ["PAPERWEAVE_NO_SEED"] = "1"
os.environ["PAPERWEAVE_NO_BROWSER"] = "1"

import pytest  # noqa: E402

from tests import mock_llm  # noqa: E402


@pytest.fixture(scope="session")
def mock_llm_server():
    server = mock_llm.start_background(port=0)
    port = server.server_address[1]
    yield f"http://127.0.0.1:{port}/v1"
    server.shutdown()


@pytest.fixture(scope="session")
def client():
    import app as appmod
    appmod.app.config.update(TESTING=True)
    return appmod.app.test_client()


@pytest.fixture(autouse=True)
def _clean_mock_requests():
    mock_llm.REQUESTS.clear()
    yield


@pytest.fixture
def configured(client, mock_llm_server):
    r = client.post("/api/settings", json={
        "provider": "custom",
        "base_url": mock_llm_server,
        "model": "mock-translator",
        "api_key": "mock-only",
        "auto_sync": True,
        "sync_delay_ms": 300,
        "concurrency": 2,
        "context_paragraphs": 1,
    })
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["configured"] is True
    return mock_llm_server
