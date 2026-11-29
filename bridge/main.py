import logging
import os
import re
from pathlib import Path
from typing import List, Optional

import httpx
from ask_sdk_core.dispatch_components import AbstractExceptionHandler, AbstractRequestHandler
from ask_sdk_core.handler_input import HandlerInput
from ask_sdk_core.skill_builder import SkillBuilder
from ask_sdk_core.utils import is_intent_name, is_request_type
from ask_sdk_model import Response
from ask_sdk_webservice_support.webservice_handler import WebserviceSkillHandler
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("jarvis-bridge")

HA_URL = os.getenv("HA_URL", "http://192.168.31.145:8123").rstrip("/")
HA_TOKEN = os.getenv("HA_TOKEN", "")
HA_AGENT_ID = os.getenv("HA_AGENT_ID", "").strip() or None
HA_LANGUAGE = os.getenv("HA_LANGUAGE", "pt-BR")
HA_TIMEOUT_SECONDS = float(os.getenv("HA_TIMEOUT_SECONDS", "7.0"))
ALEXA_SKILL_ID = os.getenv("ALEXA_SKILL_ID", "").strip() or None
VERIFY_ALEXA_SIGNATURE = os.getenv("VERIFY_ALEXA_SIGNATURE", "true").lower() == "true"
PROJECTS_DIR = Path(os.getenv("PROJECTS_DIR", "/workspace/projects"))
DOCKER_SOCKET = os.getenv("DOCKER_SOCKET", "/var/run/docker.sock")

SERVER_CONTEXT_KEYWORDS = (
    "servidor",
    "server",
    "phos",
    "projeto",
    "projetos",
    "container",
    "containers",
    "docker",
    "serviço",
    "serviços",
    "servico",
    "servicos",
    "aplicação",
    "aplicacao",
    "app",
    "código",
    "codigo",
    "repositório",
    "repositorio",
    "git",
    "rodando",
    "status",
    "desenvolver",
    "stack",
)


def list_projects(projects_dir: Path = PROJECTS_DIR) -> List[str]:
    """Return sorted list of visible project directories."""
    if not projects_dir.exists() or not projects_dir.is_dir():
        return []
    return sorted(
        entry.name
        for entry in projects_dir.iterdir()
        if entry.is_dir() and not entry.name.startswith(".")
    )


def get_project_details(project_name: str, projects_dir: Path = PROJECTS_DIR) -> str:
    """Read lightweight read-only context (top-level files, git branch, README snippet)."""
    proj_path = projects_dir / project_name
    if not proj_path.exists() or not proj_path.is_dir():
        return ""

    parts = []
    # Top-level files/folders
    items = sorted(p.name for p in proj_path.iterdir() if not p.name.startswith("."))[:12]
    if items:
        parts.append(f"arquivos: {', '.join(items)}")

    # Git branch if present
    git_head = proj_path / ".git" / "HEAD"
    if git_head.is_file():
        try:
            head_txt = git_head.read_text(encoding="utf-8", errors="ignore").strip()
            if head_txt.startswith("ref: refs/heads/"):
                parts.append(f"branch: {head_txt.removeprefix('ref: refs/heads/')}")
        except Exception:
            pass

    # Short README snippet if present
    for readme_name in ("README.md", "readme.md"):
        readme_path = proj_path / readme_name
        if readme_path.is_file():
            try:
                snippet = readme_path.read_text(encoding="utf-8", errors="ignore")[:350]
                snippet = re.sub(r"\s+", " ", snippet).strip()
                if snippet:
                    parts.append(f"resumo README: {snippet}")
                break
            except Exception:
                pass

    return "; ".join(parts)


def list_docker_containers(socket_path: str = DOCKER_SOCKET) -> List[str]:
    """Query local Docker Engine API over Unix socket (read-only) for container statuses."""
    if not socket_path or not os.path.exists(socket_path):
        return []
    try:
        transport = httpx.HTTPTransport(uds=socket_path)
        with httpx.Client(transport=transport, timeout=2.0) as client:
            resp = client.get("http://docker/containers/json?all=true")
            resp.raise_for_status()
            containers = []
            for c in resp.json():
                name = (c.get("Names") or ["/unknown"])[0].lstrip("/")
                state = c.get("State", "unknown")
                status = c.get("Status", "")
                containers.append(f"{name} ({state}: {status})")
            return sorted(containers)
    except Exception as exc:
        logger.warning("Could not query Docker socket: %s", exc)
        return []


def should_inject_server_context(user_text: str, projects: List[str]) -> bool:
    lower = user_text.lower()
    if any(kw in lower for kw in SERVER_CONTEXT_KEYWORDS):
        return True
    for proj in projects:
        if proj.lower() in lower:
            return True
    return False


def build_enriched_prompt(
    user_text: str,
    projects_dir: Path = PROJECTS_DIR,
    socket_path: str = DOCKER_SOCKET,
) -> str:
    """Inject live phos-server projects and Docker container status when relevant."""
    projects = list_projects(projects_dir)
    if not should_inject_server_context(user_text, projects):
        return user_text

    containers = list_docker_containers(socket_path)
    lower = user_text.lower()

    context_lines = ["[Contexto em tempo real do phos-server]"]
    if projects:
        context_lines.append(f"Projetos em /home/phos/projects: {', '.join(projects)}.")
        for proj in projects:
            if proj.lower() in lower:
                details = get_project_details(proj, projects_dir)
                if details:
                    context_lines.append(f"Detalhes de {proj}: {details}.")
    if containers:
        context_lines.append(f"Containers Docker: {', '.join(containers)}.")

    context_block = "\n".join(context_lines)
    return (
        f"{context_block}\n\n"
        f"Pedido do usuário (responda em voz alta, de forma curta e natural em português, sem markdown): {user_text}"
    )


def clean_speech_text(text: str) -> str:
    """Remove Markdown formatting and normalize whitespace for natural Alexa TTS."""
    if not text:
        return "Não recebi uma resposta do sistema."
    # Strip code blocks and inline code
    cleaned = re.sub(r"```[\s\S]*?```", " ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    # Strip markdown links [label](url) -> label
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    # Strip bold/italic/headings/bullets
    cleaned = re.sub(r"[*_#~>]+", "", cleaned)
    cleaned = re.sub(r"^\s*[-•]\s+", "", cleaned, flags=re.MULTILINE)
    # Escape XML/SSML sensitive characters
    cleaned = cleaned.replace("&", " e ").replace("<", "").replace(">", "")
    # Collapse whitespace
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "Feito."


def query_home_assistant(text: str, conversation_id: Optional[str] = None) -> str:
    """Send transcribed user speech to Home Assistant Assist / Gemini Conversation API."""
    if not HA_TOKEN:
        logger.error("HA_TOKEN is not configured.")
        return "O token do Home Assistant ainda não foi configurado no servidor."

    payload = {
        "text": text,
        "language": HA_LANGUAGE,
    }
    if conversation_id:
        payload["conversation_id"] = conversation_id
    if HA_AGENT_ID:
        payload["agent_id"] = HA_AGENT_ID

    headers = {
        "Authorization": f"Bearer {HA_TOKEN}",
        "Content-Type": "application/json",
    }

    url = f"{HA_URL}/api/conversation/process"
    try:
        with httpx.Client(timeout=HA_TIMEOUT_SECONDS) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            speech = (
                data.get("response", {})
                .get("speech", {})
                .get("plain", {})
                .get("speech", "")
            )
            return clean_speech_text(speech)
    except httpx.TimeoutException:
        logger.warning("Home Assistant Assist timed out after %.1fs", HA_TIMEOUT_SECONDS)
        return "O servidor demorou para responder. Tente novamente em instantes."
    except httpx.HTTPStatusError as exc:
        logger.error("Home Assistant HTTP error %s: %s", exc.response.status_code, exc.response.text)
        return "Houve um erro de comunicação com o Home Assistant."
    except Exception as exc:
        logger.exception("Unexpected error calling Home Assistant: %s", exc)
        return "Não consegui me conectar ao servidor da casa agora."


class LaunchRequestHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("LaunchRequest")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        return (
            handler_input.response_builder
            .speak("Jarvis online. Em que posso ajudar?")
            .ask("Pode falar o que precisa.")
            .response
        )


class JarvisQueryIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("JarvisQueryIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        slots = handler_input.request_envelope.request.intent.slots or {}
        query_slot = slots.get("query")
        user_text = query_slot.value.strip() if query_slot and query_slot.value else ""

        if not user_text:
            return (
                handler_input.response_builder
                .speak("Não entendi o pedido. Pode repetir?")
                .ask("O que você gostaria que eu fizesse?")
                .response
            )

        session_id = None
        if handler_input.request_envelope.session:
            session_id = handler_input.request_envelope.session.session_id

        logger.info("Alexa -> HA Assist: %r (session=%s)", user_text, session_id)
        enriched_text = build_enriched_prompt(user_text)
        if enriched_text != user_text:
            logger.info("Injected phos-server context for query")
        reply = query_home_assistant(enriched_text, conversation_id=session_id)
        logger.info("HA Assist -> Alexa: %r", reply)

        return (
            handler_input.response_builder
            .speak(reply)
            .ask("Mais alguma coisa?")
            .response
        )


class HelpIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("AMAZON.HelpIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        return (
            handler_input.response_builder
            .speak("Você pode pedir para controlar luzes, ar-condicionado, ligar o computador ou tirar dúvidas sobre a casa.")
            .ask("O que deseja fazer?")
            .response
        )


class CancelOrStopIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (
            is_intent_name("AMAZON.CancelIntent")(handler_input)
            or is_intent_name("AMAZON.StopIntent")(handler_input)
        )

    def handle(self, handler_input: HandlerInput) -> Response:
        return (
            handler_input.response_builder
            .speak("Até logo.")
            .set_should_end_session(True)
            .response
        )


class FallbackIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("AMAZON.FallbackIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        return (
            handler_input.response_builder
            .speak("Não consegui entender. Pode repetir de outra forma?")
            .ask("Pode repetir?")
            .response
        )


class SessionEndedRequestHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("SessionEndedRequest")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        return handler_input.response_builder.response


class CatchAllExceptionHandler(AbstractExceptionHandler):
    def can_handle(self, handler_input: HandlerInput, exception: Exception) -> bool:
        return True

    def handle(self, handler_input: HandlerInput, exception: Exception) -> Response:
        logger.exception("Unhandled Alexa skill exception: %s", exception)
        return (
            handler_input.response_builder
            .speak("Desculpe, ocorreu um erro interno ao processar seu pedido.")
            .set_should_end_session(True)
            .response
        )


sb = SkillBuilder()
if ALEXA_SKILL_ID:
    sb.skill_id = ALEXA_SKILL_ID

sb.add_request_handler(LaunchRequestHandler())
sb.add_request_handler(JarvisQueryIntentHandler())
sb.add_request_handler(HelpIntentHandler())
sb.add_request_handler(CancelOrStopIntentHandler())
sb.add_request_handler(FallbackIntentHandler())
sb.add_request_handler(SessionEndedRequestHandler())
sb.add_exception_handler(CatchAllExceptionHandler())

webservice_handler = WebserviceSkillHandler(
    skill=sb.create(),
    verify_signature=VERIFY_ALEXA_SIGNATURE,
    verify_timestamp=VERIFY_ALEXA_SIGNATURE,
)

app = FastAPI(title="Jarvis Alexa-to-HomeAssistant Bridge")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "ha_url": HA_URL,
        "ha_token_configured": bool(HA_TOKEN),
        "verify_alexa_signature": VERIFY_ALEXA_SIGNATURE,
        "projects_detected": len(list_projects()),
        "docker_socket_available": os.path.exists(DOCKER_SOCKET),
    }


@app.post("/alexa")
async def alexa_webhook(request: Request):
    body = (await request.body()).decode("utf-8")
    headers = dict(request.headers)
    try:
        response_json = webservice_handler.verify_request_and_dispatch(headers, body)
        return JSONResponse(content=response_json)
    except Exception as exc:
        logger.warning("Alexa request verification/dispatch failed: %s", exc)
        raise HTTPException(status_code=400, detail="Invalid Alexa request")
