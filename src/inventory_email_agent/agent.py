from __future__ import annotations

from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.checkpoint.memory import InMemorySaver

from inventory_email_agent.config import get_agent_model, get_mcp_url, validate_model_environment


SYSTEM_PROMPT = """
You are an inventory operations assistant.

Always follow this tool sequence when the user asks an inventory question that may become an email:
1. Use natural_query_to_sql_fetcher to answer the inventory question from SQLite data.
2. Use data_to_natural_language_response to convert the raw data into a readable answer.
3. If the user asks for an email or if the next useful action is emailing a stakeholder, call natural_language_response_to_draft_email.
4. Only call dummy_send_email after a draft exists and only if the user wants to send it.

Never invent inventory facts or email content that is not supported by the tool outputs.
Ask for a recipient email if email drafting is requested but the recipient is missing.
"""


async def build_agent():
    validate_model_environment()
    client = MultiServerMCPClient(
        {
            "inventory-email-tools": {
                "transport": "streamable_http",
                "url": get_mcp_url(),
            }
        }
    )
    tools = await client.get_tools()

    return create_agent(
        model=get_agent_model(),
        tools=tools,
        system_prompt=SYSTEM_PROMPT,
        middleware=[
            HumanInTheLoopMiddleware(
                interrupt_on={
                    "natural_language_response_to_draft_email": {
                        "allowed_decisions": ["approve", "edit", "reject"],
                        "description": "Review the summary before generating an email draft.",
                    },
                    "dummy_send_email": {
                        "allowed_decisions": ["approve", "edit", "reject"],
                        "description": "Review the email draft before the dummy send action runs.",
                    },
                }
            )
        ],
        checkpointer=InMemorySaver(),
    )
