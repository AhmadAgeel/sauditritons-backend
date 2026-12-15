import logging
import time
from threading import Lock

import requests
from fastapi import APIRouter, Depends, HTTPException, status
from openai import OpenAIError

from app.chatbot.agent import ChatAgent
from app.chatbot.schemas import ChatRequest, ChatResponse, DecisionRequest
from app.config import settings
from app.rate_limits import chatbot_ip_rate_limit

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chatbot", tags=["Chatbot"], dependencies=[Depends(chatbot_ip_rate_limit)])

_agent: ChatAgent | None = None
_lock = Lock()


def _get_agent() -> ChatAgent:
    # Called under the lock. Never initialize embeddings during API startup.
    global _agent
    if not settings.chatbot_enabled or not settings.openai_api_key:
        raise HTTPException(status_code=503, detail="Chatbot is not configured")
    if _agent is None:
        _agent = ChatAgent()
    return _agent


@router.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    try:
        with _lock:
            return _get_agent().chat(req.message, req.session_id, req.page_instance_id)
    except (OpenAIError, requests.RequestException):
        logger.warning("Saqr chat provider request failed")
        raise HTTPException(status_code=503, detail="Chatbot temporarily unavailable")


@router.post("/decision", response_model=ChatResponse)
def decision(req: DecisionRequest):
    if req.decision == "confirmed":
        if not req.name or not req.name.strip() or not req.email:
            raise HTTPException(status_code=422, detail="Name and email are required")
        if not settings.make_webhook_url or not settings.make_api_key:
            raise HTTPException(status_code=503, detail="Follow-up is not configured")
    try:
        with _lock:
            service = _get_agent()
            service._cleanup_sessions(time.time())
            if req.session_id not in service.sessions:
                raise HTTPException(status_code=404, detail="Chat session expired or not found")
            if not any(m.get("page_instance_id") == req.page_instance_id and m["role"] == "user"
                       for m in service.get_history(req.session_id)):
                raise HTTPException(status_code=404, detail="Chat page not found")
            return service.handle_decision(
                decision=req.decision,
                session_id=req.session_id,
                page_instance_id=req.page_instance_id,
                name=req.name,
                email=str(req.email) if req.email else None,
            )
    except (OpenAIError, requests.RequestException):
        logger.warning("Saqr follow-up provider request failed")
        raise HTTPException(status_code=503, detail="Chatbot temporarily unavailable")
