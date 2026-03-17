from __future__ import annotations

from typing import Any

from langchain.chat_models import init_chat_model
from pydantic import BaseModel, Field

from inventory_email_agent.config import get_agent_model, validate_model_environment


class SQLQueryPlan(BaseModel):
    sql: str = Field(description="A safe SQLite SELECT query answering the user request.")
    rationale: str = Field(description="Short explanation of why this query answers the request.")


class NaturalLanguageSummary(BaseModel):
    answer: str = Field(description="Natural language summary grounded in the dataset output.")
    key_points: list[str] = Field(description="Key facts included in the answer.")


class EmailDraft(BaseModel):
    subject: str = Field(description="Short clear subject line for the inventory email.")
    body: str = Field(description="Professional plain text email body.")


def build_llm(temperature: float = 0.0) -> Any:
    validate_model_environment()
    return init_chat_model(model=get_agent_model(), temperature=temperature)
