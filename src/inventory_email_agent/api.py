from __future__ import annotations

import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from inventory_email_agent.models import EmailDraft, build_llm
from inventory_email_agent.mcp_server import (
    data_to_natural_language_response,
    dummy_send_email,
    natural_language_response_to_draft_email,
    natural_query_to_sql_fetcher,
)


conversation_store: dict[str, dict[str, Any]] = {}
CHATBOT_HTML = (Path(__file__).resolve().parent / "chatbot.html").read_text(encoding="utf-8")


class AgentRunRequest(BaseModel):
    query: str | None = Field(default=None, description="User message for the current step.")
    thread_id: str | None = Field(
        default=None,
        description="Conversation id to continue a multi-step workflow.",
    )
    decision_type: str | None = Field(
        default=None,
        description="Optional explicit decision type: approve, edit, or reject.",
    )
    edited_action: dict[str, Any] | None = Field(
        default=None,
        description="Edited action payload that mirrors LangChain HITL edited_action semantics.",
    )
    message: str | None = Field(
        default=None,
        description="Optional feedback for reject or other review flows.",
    )


def _is_approved(text: str) -> bool:
    normalized = text.lower()
    return any(token in normalized for token in ["yes", "approve", "approved", "send it", "go ahead"])


def _is_edit_instruction(text: str) -> bool:
    normalized = text.lower()
    edit_markers = [
        "edit the email",
        "edit email",
        "update the email",
        "update email",
        "modify the email",
        "modify email",
        "rewrite the email",
        "rewrite email",
        "change the email",
        "change email",
        "revise the email",
        "revise email",
        "add ",
        "remove ",
        "replace ",
    ]
    return any(marker in normalized for marker in edit_markers)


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


def _apply_edited_draft(
    draft_result: dict[str, Any],
    edited_action: dict[str, Any],
) -> dict[str, Any]:
    args = edited_action.get("args", {})
    return {
        **draft_result,
        "recipient_email": args.get("recipient_email", draft_result["recipient_email"]),
        "recipient_name": args.get("recipient_name", draft_result["recipient_name"]),
        "subject": args.get("subject", draft_result["subject"]),
        "body": args.get("body", draft_result["body"]),
    }


def _revise_draft_from_instruction(
    draft_result: dict[str, Any],
    instruction: str,
) -> dict[str, Any]:
    llm = build_llm(temperature=0.1).with_structured_output(EmailDraft)
    updated_recipient_email = _extract_email(instruction) or draft_result["recipient_email"]
    prompt = (
        "You are editing an existing email draft based on human review feedback.\n"
        "Apply the instruction conservatively.\n"
        "Keep all unchanged content intact unless the instruction explicitly asks for a change.\n"
        "Return only the updated subject and body.\n"
        f"Current recipient email: {draft_result['recipient_email']}\n"
        f"Current subject: {draft_result['subject']}\n"
        f"Current body:\n{draft_result['body']}\n\n"
        f"Human edit instruction: {instruction}"
    )
    edited = llm.invoke(prompt)
    return {
        **draft_result,
        "recipient_email": updated_recipient_email,
        "subject": edited.subject,
        "body": edited.body,
    }


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield


app = FastAPI(title="Inventory Email Agent API", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
@app.get("/chatbot", response_class=HTMLResponse)
async def chatbot() -> str:
    return CHATBOT_HTML


@app.post("/agent/run")
async def run_agent(request: AgentRunRequest) -> dict[str, Any]:
    if request.query is None and request.decision_type is None:
        return {
            "status": "error",
            "response": "Provide either query text or an explicit decision payload.",
        }

    thread_id = request.thread_id or str(uuid.uuid4())
    state = conversation_store.get(thread_id)
    user_text = (request.query or "").strip()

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
        if _is_edit_instruction(user_text):
            state["draft_result"] = _revise_draft_from_instruction(state["draft_result"], user_text)
            return {
                "thread_id": thread_id,
                "status": "awaiting_send_approval",
                "response": _build_draft_response(state["draft_result"]),
                "draft_email": state["draft_result"],
                "next_action": "Review the updated draft, then approve to send or edit again.",
            }

        if request.decision_type == "edit":
            if not request.edited_action:
                return {
                    "thread_id": thread_id,
                    "status": "awaiting_send_approval",
                    "response": "Edit requested, but no edited_action payload was provided.",
                    "draft_email": state["draft_result"],
                }

            state["draft_result"] = _apply_edited_draft(state["draft_result"], request.edited_action)
            return {
                "thread_id": thread_id,
                "status": "awaiting_send_approval",
                "response": _build_draft_response(state["draft_result"]),
                "draft_email": state["draft_result"],
                "next_action": "Review the updated draft, then approve to send or edit again.",
            }

        if request.decision_type == "reject":
            return {
                "thread_id": thread_id,
                "status": "awaiting_send_approval",
                "response": request.message
                or "Email send rejected. Edit the draft or approve it when ready.",
                "draft_email": state["draft_result"],
                "next_action": "Edit the draft or approve it to send.",
            }

        explicit_approve = request.decision_type == "approve"
        if not _is_approved(user_text):
            if explicit_approve:
                user_text = "approve"
            else:
                return {
                    "thread_id": thread_id,
                    "status": "awaiting_send_approval",
                    "response": "Email send not approved. Do you want me to send the drafted email?",
                    "draft_email": state["draft_result"],
                    "next_action": "Approve to send, edit the draft, or reject sending.",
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
