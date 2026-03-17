from __future__ import annotations

import asyncio
import json
import sys
import uuid
from typing import Any

from langgraph.types import Command

from inventory_email_agent.agent import build_agent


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


def _collect_decision(request: dict[str, Any]) -> dict[str, Any]:
    print("\nHuman review required")
    print(f"Tool: {request['name']}")
    if request["description"]:
        print(f"Reason: {request['description']}")
    print("Arguments:")
    print(json.dumps(request["args"], indent=2))
    print(f"Allowed decisions: {', '.join(request['allowed_decisions'])}")

    while True:
        decision = input("Decision [approve/edit/reject]: ").strip().lower()
        if decision not in request["allowed_decisions"]:
            print("Invalid choice.")
            continue

        if decision == "approve":
            return {"type": "approve"}

        if decision == "reject":
            message = input("Rejection feedback: ").strip()
            return {"type": "reject", "message": message or "Rejected by reviewer."}

        edited_json = input("Edited action JSON ({\"name\": ..., \"args\": {...}}): ").strip()
        try:
            edited_action = json.loads(edited_json)
        except json.JSONDecodeError:
            print("Invalid JSON.")
            continue
        return {"type": "edit", "edited_action": edited_action}


def _print_final_response(result: dict[str, Any]) -> None:
    messages = result.get("messages", [])
    for message in reversed(messages):
        content = getattr(message, "content", "")
        if content:
            print("\nAgent response:\n")
            print(content)
            return
    print("\nAgent completed without a final text response.")


async def _run(query: str) -> None:
    agent = await build_agent()
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}

    result = await agent.ainvoke(
        {"messages": [{"role": "user", "content": query}]},
        config=config,
    )

    while "__interrupt__" in result:
        decisions = [_collect_decision(request) for request in _extract_interrupt_requests(result)]
        result = await agent.ainvoke(
            Command(resume={"decisions": decisions}),
            config=config,
        )

    _print_final_response(result)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit('Usage: uv run inventory-agent "your inventory question"')
    asyncio.run(_run(sys.argv[1]))


if __name__ == "__main__":
    main()
