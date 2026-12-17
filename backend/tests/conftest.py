from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from uuid import uuid4

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT))
TEST_RUNTIME = REPOSITORY_ROOT / f".test-runtime-{uuid4().hex[:8]}"
os.environ["QA_OS_RUNTIME_ROOT"] = str(TEST_RUNTIME)

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client
    shutil.rmtree(TEST_RUNTIME, ignore_errors=True)


@pytest.fixture
def created_project(client):
    response = client.post("/projects", json={"name": "Test Workspace", "description": "Local API test"})
    assert response.status_code == 201, response.text
    return response.json()
