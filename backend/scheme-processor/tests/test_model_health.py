"""/health/model, which deploy.sh calls on a new revision before it takes traffic. No network."""

from unittest.mock import MagicMock

import openai
import pytest
from app.content_check import REVIEW_MODEL
from app.main import app
from fastapi.testclient import TestClient


@pytest.fixture
def azure(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "service-model")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY_SEA", "test-key")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT_SEA", "https://sea.example")
    client = MagicMock()
    client.__enter__.return_value = client
    monkeypatch.setattr(openai, "AzureOpenAI", MagicMock(return_value=client))
    return client.chat.completions.create


def test_answers_when_every_model_answers(azure):
    response = TestClient(app).get("/health/model")

    assert response.status_code == 200
    assert sorted(call.kwargs["model"] for call in azure.call_args_list) == sorted(["service-model", REVIEW_MODEL])


def test_a_retired_deployment_fails_the_check_without_the_key(azure):
    request = MagicMock()
    azure.side_effect = openai.NotFoundError("DeploymentNotFound test-key", response=MagicMock(request=request), body=None)

    response = TestClient(app).get("/health/model")

    assert response.status_code == 503
    assert response.json()["detail"].endswith(": NotFoundError")
    assert "test-key" not in response.text
