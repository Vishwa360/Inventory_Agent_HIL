from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from fastmcp import FastMCP

from inventory_email_agent.config import (
    get_database_path,
    get_mcp_host,
    get_mcp_port,
    get_sent_email_log_path,
)
from inventory_email_agent.db import get_schema_text, initialize_database
from inventory_email_agent.models import EmailDraft, NaturalLanguageSummary, SQLQueryPlan, build_llm


mcp = FastMCP("inventory-email-tools")


def _ensure_database() -> None:
    initialize_database(db_path=get_database_path())


def get_mcp_http_app(path: str = "/mcp"):
    _ensure_database()
    return mcp.http_app(path=path, transport="streamable-http")


def _run_select_query(sql: str) -> dict[str, Any]:
    normalized = sql.strip().lower()
    if not normalized.startswith("select"):
        raise ValueError("Only SELECT queries are allowed.")
    if ";" in sql.strip().rstrip(";"):
        raise ValueError("Only a single SELECT statement is allowed.")

    with sqlite3.connect(get_database_path()) as connection:
        connection.row_factory = sqlite3.Row
        cursor = connection.execute(sql)
        rows = [dict(row) for row in cursor.fetchall()]

    return {"row_count": len(rows), "rows": rows}


@mcp.tool()
def natural_query_to_sql_fetcher(question: str, row_limit: int = 25) -> dict[str, Any]:
    """Convert a natural language inventory question into SQL and fetch matching rows."""
    _ensure_database()

    llm = build_llm().with_structured_output(SQLQueryPlan)
    prompt = (
        "You write safe SQLite SELECT queries for the following schema.\n"
        f"{get_schema_text()}\n"
        f"Always return exactly one SELECT query and cap results at {row_limit} rows.\n"
        "Never modify data. Prefer explicit column names.\n"
        "If the user mentions a product or model name, filter on the `product_name` column.\n"
        "Treat `product_name` as the CSV/ProductName field.\n"
        "For an exact product/model request such as `Asus RAMPAGE V EXTREME`, use `WHERE product_name = 'Asus RAMPAGE V EXTREME'`.\n"
        "Only use LIKE when the user clearly asked for a partial or fuzzy product match.\n"
        f"User question: {question}"
    )
    query_plan = llm.invoke(prompt)
    sql = query_plan.sql.strip().rstrip(";")

    if "limit" not in sql.lower():
        sql = f"{sql} LIMIT {row_limit}"

    results = _run_select_query(sql)
    return {
        "question": question,
        "sql": sql,
        "rationale": query_plan.rationale,
        "row_count": results["row_count"],
        "rows": results["rows"],
    }


@mcp.tool()
def data_to_natural_language_response(
    question: str = "",
    sql: str = "",
    rows: list[dict[str, Any]] | None = None,
    query_result: Any = None,
) -> dict[str, Any]:
    """Turn SQL result rows into a natural language answer for the user."""
    query_result_dict = query_result if isinstance(query_result, dict) else {}
    query_result_rows = query_result if isinstance(query_result, list) else None

    resolved_question = question or query_result_dict.get("question", "")
    resolved_sql = sql or query_result_dict.get("sql", "")
    resolved_rows = (
        rows
        if rows is not None
        else query_result_dict.get("rows", query_result_rows or [])
    )

    llm = build_llm(temperature=0.2).with_structured_output(NaturalLanguageSummary)
    prompt = (
        "You summarize inventory query results for operations users.\n"
        "Ground every statement in the provided rows. If rows are empty, say that clearly.\n"
        f"Original question: {resolved_question}\n"
        f"SQL used: {resolved_sql}\n"
        f"Rows: {json.dumps(resolved_rows, indent=2)}"
    )
    summary = llm.invoke(prompt)
    return {
        "question": resolved_question,
        "sql": resolved_sql,
        "answer": summary.answer,
        "key_points": summary.key_points,
    }


@mcp.tool()
def natural_language_response_to_draft_email(
    recipient_email: str,
    natural_language_response: str = "",
    recipient_name: str = "",
    sender_name: str = "Inventory Assistant",
    subject_hint: str = "Inventory update",
    summary_result: Any = None,
) -> dict[str, Any]:
    """Convert a natural language inventory answer into a professional draft email."""
    summary_result_dict = summary_result if isinstance(summary_result, dict) else {}
    resolved_response = natural_language_response or summary_result_dict.get("answer", "")
    llm = build_llm(temperature=0.3).with_structured_output(EmailDraft)
    prompt = (
        "Create a concise plain text business email draft.\n"
        "Use the supplied inventory summary as the factual basis.\n"
        f"Recipient email: {recipient_email}\n"
        f"Recipient name: {recipient_name or 'Not provided'}\n"
        f"Sender name: {sender_name}\n"
        f"Subject hint: {subject_hint}\n"
        f"Inventory summary: {resolved_response}"
    )
    draft = llm.invoke(prompt)
    return {
        "recipient_email": recipient_email,
        "recipient_name": recipient_name,
        "sender_name": sender_name,
        "natural_language_response": resolved_response,
        "subject": draft.subject,
        "body": draft.body,
    }


@mcp.tool()
def dummy_send_email(
    recipient_email: str = "",
    subject: str = "",
    body: str = "",
    recipient_name: str = "",
    email_draft: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Dummy email sender that logs the outgoing email instead of sending it."""
    resolved_recipient_email = recipient_email or (email_draft or {}).get("recipient_email", "")
    resolved_subject = subject or (email_draft or {}).get("subject", "")
    resolved_body = body or (email_draft or {}).get("body", "")
    resolved_recipient_name = recipient_name or (email_draft or {}).get("recipient_name", "")

    log_path = get_sent_email_log_path()
    payload = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "recipient_email": resolved_recipient_email,
        "recipient_name": resolved_recipient_name,
        "subject": resolved_subject,
        "body": resolved_body,
        "status": "queued_dummy_send",
    }
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log_file:
        log_file.write(json.dumps(payload) + "\n")
    return payload


def main() -> None:
    _ensure_database()
    mcp.run(transport="http", host=get_mcp_host(), port=get_mcp_port(), path="/mcp")


if __name__ == "__main__":
    main()
