from __future__ import annotations

import re
import uuid
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel, Field

from inventory_email_agent.mcp_server import (
    data_to_natural_language_response,
    dummy_send_email,
    natural_language_response_to_draft_email,
    natural_query_to_sql_fetcher,
)


conversation_store: dict[str, dict[str, Any]] = {}


class AgentRunRequest(BaseModel):
    query: str = Field(description="User message for the current step.")
    thread_id: str | None = Field(
        default=None,
        description="Conversation id to continue a multi-step workflow.",
    )


def _is_approved(text: str) -> bool:
    normalized = text.lower()
    return any(token in normalized for token in ["yes", "approve", "approved", "send it", "go ahead"])


def _extract_email(text: str) -> str | None:
    match = re.search(r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})", text)
    return match.group(1) if match else None


def _build_summary_response(summary_result: dict[str, Any]) -> str:
    return (
        f"{summary_result['answer']}\n\n"
        "Do you want to draft an email with this summary?"
    )


def _build_draft_response(draft_result: dict[str, Any]) -> str:
    return (
        f"Draft email prepared for {draft_result['recipient_email']}.\n\n"
        f"Subject: {draft_result['subject']}\n\n"
        f"{draft_result['body']}\n\n"
        "Do you want me to send this email?"
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield


app = FastAPI(title="Inventory Email Agent API", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/agent/run")
async def run_agent(request: AgentRunRequest) -> dict[str, Any]:
    thread_id = request.thread_id or str(uuid.uuid4())
    state = conversation_store.get(thread_id)
    user_text = request.query.strip()

    if state is None:
        sql_result = natural_query_to_sql_fetcher(user_text)
        summary_result = data_to_natural_language_response(
            question=sql_result["question"],
            sql=sql_result["sql"],
            rows=sql_result["rows"],
        )
        conversation_store[thread_id] = {
            "stage": "awaiting_draft_approval",
            "question": user_text,
            "sql_result": sql_result,
            "summary_result": summary_result,
        }
        return {
            "thread_id": thread_id,
            "status": "awaiting_draft_approval",
            "response": _build_summary_response(summary_result),
            "summary": summary_result["answer"],
            "next_action": "Reply with approval and the recipient email address to draft the email.",
        }

    if state["stage"] == "awaiting_draft_approval":
        if not _is_approved(user_text):
            return {
                "thread_id": thread_id,
                "status": "awaiting_draft_approval",
                "response": "Draft creation not approved. Do you want to draft an email with the summary?",
            }

        recipient_email = _extract_email(user_text)
        if not recipient_email:
            return {
                "thread_id": thread_id,
                "status": "awaiting_draft_approval",
                "response": "Approval received. Please provide the recipient email address to create the draft.",
            }

        draft_result = natural_language_response_to_draft_email(
            recipient_email=recipient_email,
            natural_language_response=state["summary_result"]["answer"],
            recipient_name="Operations Team",
            subject_hint=f"Inventory Summary for {state['sql_result']['rows'][0]['product_name']}"
            if state["sql_result"]["rows"] and "product_name" in state["sql_result"]["rows"][0]
            else "Inventory Summary",
        )
        state["stage"] = "awaiting_send_approval"
        state["recipient_email"] = recipient_email
        state["draft_result"] = draft_result
        return {
            "thread_id": thread_id,
            "status": "awaiting_send_approval",
            "response": _build_draft_response(draft_result),
            "draft_email": draft_result,
            "next_action": "Reply with approval to send the email.",
        }

    if state["stage"] == "awaiting_send_approval":
        if not _is_approved(user_text):
            return {
                "thread_id": thread_id,
                "status": "awaiting_send_approval",
                "response": "Email send not approved. Do you want me to send the drafted email?",
                "draft_email": state["draft_result"],
            }

        send_result = dummy_send_email(
            recipient_email=state["draft_result"]["recipient_email"],
            subject=state["draft_result"]["subject"],
            body=state["draft_result"]["body"],
            recipient_name=state["draft_result"]["recipient_name"],
        )
        conversation_store[thread_id] = {
            **state,
            "stage": "completed",
            "send_result": send_result,
        }
        return {
            "thread_id": thread_id,
            "status": "completed",
            "response": f"Email sent to {send_result['recipient_email']}.",
            "send_result": send_result,
        }

    return {
        "thread_id": thread_id,
        "status": state["stage"],
        "response": "This conversation is already completed. Start a new request without a thread_id for a new query.",
    }


def main() -> None:
    uvicorn.run(
        "inventory_email_agent.api:app",
        host="127.0.0.1",
        port=8080,
        reload=False,
    )


if __name__ == "__main__":
    main()
