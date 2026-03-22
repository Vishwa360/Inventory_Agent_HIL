from __future__ import annotations

import json
import os
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from langgraph.types import Command
from pydantic import BaseModel, Field

from inventory_email_agent.agent import build_agent
from inventory_email_agent.models import EmailDraft, build_llm
from inventory_email_agent.mcp_server import get_mcp_http_app


agent_graph = None
conversation_store: dict[str, dict[str, Any]] = {}
CHATBOT_HTML = (Path(__file__).resolve().parent / "chatbot.html").read_text(encoding="utf-8")
mcp_app = get_mcp_http_app(path="/")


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
    return any(
        token in normalized
        for token in ["yes", "approve", "approved", "send it", "go ahead"]
    )


def _is_rejected(text: str) -> bool:
    normalized = text.lower().strip()
    return any(
        token in normalized
        for token in ["no", "reject", "rejected", "do not send", "don't send", "dont send"]
    )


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


def _extract_interrupt_requests(result: dict[str, Any]) -> list[dict[str, Any]]:
    interrupts = result.get("__interrupt__", [])
    requests: list[dict[str, Any]] = []

    for interrupt in interrupts:
        value = getattr(interrupt, "value", interrupt)
        action_requests = value.get("action_requests", [])
        review_configs = value.get("review_configs", [])

        for index, action in enumerate(action_requests):
            review_config = review_configs[index] if index < len(review_configs) else {}
            requests.append(
                {
                    "name": action.get("name"),
                    "args": action.get("args", {}),
                    "description": action.get("description", ""),
                    "allowed_decisions": review_config.get(
                        "allowed_decisions",
                        ["approve", "edit", "reject"],
                    ),
                }
            )

    return requests


def _get_final_text(result: dict[str, Any]) -> str:
    messages = result.get("messages", [])
    for message in reversed(messages):
        content = getattr(message, "content", "")
        if isinstance(content, str) and content:
            return content
    return ""


def _build_summary_response(summary_text: str) -> str:
    return f"{summary_text}\n\nDo you want to draft an email with this summary?"


def _build_draft_response(draft_result: dict[str, Any]) -> str:
    return (
        f"Draft email prepared for {draft_result['recipient_email']}.\n\n"
        f"Subject: {draft_result['subject']}\n\n"
        f"{draft_result['body']}\n\n"
        "Do you want me to send this email?"
    )


def _draft_from_send_interrupt(request: dict[str, Any]) -> dict[str, Any]:
    args = request["args"]
    nested_draft = args.get("email_draft") or {}
    return {
        "recipient_email": args.get("recipient_email", nested_draft.get("recipient_email", "")),
        "recipient_name": args.get("recipient_name", nested_draft.get("recipient_name", "")),
        "sender_name": nested_draft.get("sender_name", "Inventory Assistant"),
        "natural_language_response": nested_draft.get("natural_language_response", ""),
        "subject": args.get("subject", nested_draft.get("subject", "")),
        "body": args.get("body", nested_draft.get("body", "")),
    }


def _apply_edited_draft(draft_result: dict[str, Any], edited_action: dict[str, Any]) -> dict[str, Any]:
    args = edited_action.get("args", {})
    return {
        **draft_result,
        "recipient_email": args.get("recipient_email", draft_result["recipient_email"]),
        "recipient_name": args.get("recipient_name", draft_result["recipient_name"]),
        "subject": args.get("subject", draft_result["subject"]),
        "body": args.get("body", draft_result["body"]),
    }


def _revise_draft_from_instruction(draft_result: dict[str, Any], instruction: str) -> dict[str, Any]:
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


def _build_interrupt_response(thread_id: str, request: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    if request["name"] == "natural_language_response_to_draft_email":
        summary_text = request["args"].get("natural_language_response", "")
        return {
            "thread_id": thread_id,
            "status": "awaiting_draft_approval",
            "response": _build_summary_response(summary_text),
            "summary": summary_text,
            "next_action": "Reply with approval and the recipient email address to draft the email.",
        }

    if request["name"] == "dummy_send_email":
        draft_email = state.get("draft_email") or _draft_from_send_interrupt(request)
        return {
            "thread_id": thread_id,
            "status": "awaiting_send_approval",
            "response": _build_draft_response(draft_email),
            "draft_email": draft_email,
            "next_action": "Reply with approval to send, or provide an edit instruction to revise the draft.",
        }

    return {
        "thread_id": thread_id,
        "status": "interrupted",
        "response": request.get("description", "Tool execution requires review."),
        "interrupts": [request],
    }


async def _resume_agent(thread_id: str, decisions: list[dict[str, Any]]) -> dict[str, Any]:
    await _ensure_agent_graph()
    config = {"configurable": {"thread_id": thread_id}}
    return await agent_graph.ainvoke(Command(resume={"decisions": decisions}), config=config)


async def _invoke_agent(thread_id: str, user_text: str) -> dict[str, Any]:
    await _ensure_agent_graph()
    config = {"configurable": {"thread_id": thread_id}}
    return await agent_graph.ainvoke(
        {"messages": [{"role": "user", "content": user_text}]},
        config=config,
    )


def _save_pending_interrupt_state(thread_id: str, request: dict[str, Any]) -> dict[str, Any]:
    state = conversation_store.setdefault(thread_id, {})
    state["pending_request"] = request
    state.pop("pending_edited_action", None)
    if request["name"] == "dummy_send_email":
        state["draft_email"] = _draft_from_send_interrupt(request)
    return state


async def _maybe_auto_resume_draft_interrupt(
    thread_id: str,
    request: dict[str, Any],
    user_text: str,
) -> dict[str, Any] | None:
    if request["name"] != "natural_language_response_to_draft_email":
        return None
    if not _is_approved(user_text):
        return None
    if not _extract_email(user_text):
        return None
    return await _resume_agent(thread_id, [{"type": "approve"}])


async def _ensure_agent_graph() -> None:
    global agent_graph
    if agent_graph is not None:
        return

    # In the combined deployment, the MCP server is mounted into this FastAPI app on /mcp.
    os.environ.setdefault("MCP_URL", "http://127.0.0.1:8080/mcp")
    agent_graph = await build_agent()


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with mcp_app.lifespan(app):
        yield


app = FastAPI(title="Inventory Email Agent API", lifespan=lifespan)
app.mount("/mcp", mcp_app, name="inventory-mcp")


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
        return {"status": "error", "response": "Provide either query text or an explicit decision payload."}

    thread_id = request.thread_id or str(uuid.uuid4())
    user_text = (request.query or "").strip()
    state = conversation_store.setdefault(thread_id, {})
    pending_request = state.get("pending_request")

    if pending_request:
        if pending_request["name"] == "dummy_send_email":
            current_draft = state.get("draft_email") or _draft_from_send_interrupt(pending_request)

            if _is_edit_instruction(user_text):
                updated_draft = _revise_draft_from_instruction(current_draft, user_text)
                edited_action = {
                    "name": "dummy_send_email",
                    "args": {
                        "recipient_email": updated_draft["recipient_email"],
                        "recipient_name": updated_draft["recipient_name"],
                        "subject": updated_draft["subject"],
                        "body": updated_draft["body"],
                    },
                }
                state["draft_email"] = updated_draft
                state["pending_edited_action"] = edited_action
                return {
                    "thread_id": thread_id,
                    "status": "awaiting_send_approval",
                    "response": _build_draft_response(updated_draft),
                    "draft_email": updated_draft,
                    "next_action": "Review the updated draft, then approve to send or edit again.",
                }

            if request.decision_type == "edit":
                if not request.edited_action:
                    return {
                        "thread_id": thread_id,
                        "status": "awaiting_send_approval",
                        "response": "Edit requested, but no edited_action payload was provided.",
                        "draft_email": current_draft,
                    }
                updated_draft = _apply_edited_draft(current_draft, request.edited_action)
                state["draft_email"] = updated_draft
                state["pending_edited_action"] = request.edited_action
                return {
                    "thread_id": thread_id,
                    "status": "awaiting_send_approval",
                    "response": _build_draft_response(updated_draft),
                    "draft_email": updated_draft,
                    "next_action": "Review the updated draft, then approve to send or edit again.",
                }

        decisions: list[dict[str, Any]]
        if request.decision_type == "reject" or _is_rejected(user_text):
            decisions = [{"type": "reject", "message": request.message or "Rejected by reviewer."}]
        elif request.decision_type == "approve" or _is_approved(user_text):
            if state.get("pending_edited_action"):
                decisions = [{"type": "edit", "edited_action": state["pending_edited_action"]}]
            else:
                decisions = [{"type": "approve"}]
        else:
            return _build_interrupt_response(thread_id, pending_request, state)

        result = await _resume_agent(thread_id, decisions)
        state.pop("pending_request", None)
        state.pop("pending_edited_action", None)
    else:
        result = await _invoke_agent(thread_id, user_text)

    interrupt_requests = _extract_interrupt_requests(result)
    if interrupt_requests:
        active_request = interrupt_requests[0]
        state = _save_pending_interrupt_state(thread_id, active_request)

        auto_resumed = await _maybe_auto_resume_draft_interrupt(thread_id, active_request, user_text)
        if auto_resumed is not None:
            state.pop("pending_request", None)
            interrupt_requests = _extract_interrupt_requests(auto_resumed)
            if interrupt_requests:
                active_request = interrupt_requests[0]
                state = _save_pending_interrupt_state(thread_id, active_request)
                return _build_interrupt_response(thread_id, active_request, state)

            final_text = _get_final_text(auto_resumed)
            return {
                "thread_id": thread_id,
                "status": "completed",
                "response": final_text or "Agent completed.",
            }

        return _build_interrupt_response(thread_id, active_request, state)

    final_text = _get_final_text(result)
    return {
        "thread_id": thread_id,
        "status": "completed" if "email sent" in final_text.lower() else "responded",
        "response": final_text or "Agent completed.",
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
