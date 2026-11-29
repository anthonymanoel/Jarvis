import json
from unittest.mock import patch

from fastapi.testclient import TestClient

import main as bridge_main

# Disable Amazon signature & skill_id verification during unit tests
bridge_main.sb.skill_id = None
bridge_main.webservice_handler = bridge_main.WebserviceSkillHandler(
    skill=bridge_main.sb.create(),
    verify_signature=False,
    verify_timestamp=False,
)

client = TestClient(bridge_main.app)


def test_health():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_clean_speech_text():
    raw = "**Luz da sala** ligada! Veja [status](http://ha.local) & `ok` <tag>"
    cleaned = bridge_main.clean_speech_text(raw)
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert "<" not in cleaned
    assert "Luz da sala ligada!" in cleaned


def test_launch_request():
    payload = {
        "version": "1.0",
        "session": {"new": True, "sessionId": "amzn1.echo-api.session.test-1"},
        "request": {"type": "LaunchRequest", "requestId": "req-1", "locale": "pt-BR"},
    }
    resp = client.post("/alexa", content=json.dumps(payload))
    assert resp.status_code == 200
    data = resp.json()
    assert "Jarvis online" in data["response"]["outputSpeech"]["ssml"]
    assert data["response"]["shouldEndSession"] is False


def test_jarvis_query_intent():
    payload = {
        "version": "1.0",
        "session": {"new": False, "sessionId": "amzn1.echo-api.session.test-2"},
        "request": {
            "type": "IntentRequest",
            "requestId": "req-2",
            "locale": "pt-BR",
            "intent": {
                "name": "JarvisQueryIntent",
                "slots": {
                    "query": {
                        "name": "query",
                        "value": "liga o ar condicionado em 22 graus",
                    }
                },
            },
        },
    }

    with patch.object(
        bridge_main,
        "query_home_assistant",
        return_value="Ar condicionado ajustado para 22 graus.",
    ) as mock_ha:
        resp = client.post("/alexa", content=json.dumps(payload))
        assert resp.status_code == 200
        mock_ha.assert_called_once_with(
            "liga o ar condicionado em 22 graus",
            conversation_id="amzn1.echo-api.session.test-2",
        )
        data = resp.json()
        assert "Ar condicionado ajustado para 22 graus." in data["response"]["outputSpeech"]["ssml"]
        assert data["response"]["shouldEndSession"] is False


def test_stop_intent():
    payload = {
        "version": "1.0",
        "session": {"new": False, "sessionId": "amzn1.echo-api.session.test-3"},
        "request": {
            "type": "IntentRequest",
            "requestId": "req-3",
            "locale": "pt-BR",
            "intent": {"name": "AMAZON.StopIntent"},
        },
    }
    resp = client.post("/alexa", content=json.dumps(payload))
    assert resp.status_code == 200
    data = resp.json()
    assert "Até logo." in data["response"]["outputSpeech"]["ssml"]
    assert data["response"]["shouldEndSession"] is True


def test_server_context_injection(tmp_path):
    (tmp_path / "Jarvis").mkdir()
    (tmp_path / "Jarvis" / "README.md").write_text("Assistente da casa inteligente")
    (tmp_path / "Matter").mkdir()

    # Non-server query should remain unchanged
    plain = bridge_main.build_enriched_prompt(
        "liga a luz da sala", projects_dir=tmp_path, socket_path="/nonexistent.sock"
    )
    assert plain == "liga a luz da sala"

    # Server/project query should inject project list and README details
    with patch.object(
        bridge_main,
        "list_docker_containers",
        return_value=["homeassistant (running: Up 2 days)", "jarvis-bridge (running: Up 1 hour)"],
    ):
        enriched = bridge_main.build_enriched_prompt(
            "qual o status do projeto Jarvis no servidor",
            projects_dir=tmp_path,
            socket_path="/fake.sock",
        )
        assert "Contexto em tempo real do phos-server" in enriched
        assert "Jarvis" in enriched
        assert "Matter" in enriched
        assert "Assistente da casa inteligente" in enriched
        assert "homeassistant (running: Up 2 days)" in enriched
