from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(min_length=1, max_length=200)
    page_instance_id: str = Field(min_length=1, max_length=200)

class ChatResponse(BaseModel):
    answer: str
    fwd_question: bool
    sources: list[dict] = Field(default_factory=list)

class AgentResponse(BaseModel):
    answer: str
    fwd_question: bool

class DecisionRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=200)
    page_instance_id: str = Field(min_length=1, max_length=200)
    decision: Literal['confirmed', 'refused', 'cancelled']
    name: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
