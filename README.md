# Inventory Management Email Agent

This project uses `uv`, LangChain 1.0 `create_agent`, SQLite, and FastMCP streamable HTTP tools to answer inventory questions and convert them into reviewable draft emails.

## Workflow

1. Load `data/inventory_dataset_example.csv` into SQLite.
2. Start a FastMCP HTTP server exposing four tools:
   - `natural_query_to_sql_fetcher`
   - `data_to_natural_language_response`
   - `natural_language_response_to_draft_email`
   - `dummy_send_email`
3. Start the LangChain agent that connects to the MCP server.
4. The agent interrupts for human review:
   - before drafting the email
   - before the dummy send action

## Prerequisites

- Python 3.10+
- `uv`
- `OPENAI_API_KEY`

Optional environment variables:

- `AGENT_MODEL` defaults to `openai:gpt-4.1-mini`
- `INVENTORY_DB_PATH` defaults to `artifacts/inventory.db`
- `SENT_EMAIL_LOG_PATH` defaults to `artifacts/sent_emails.jsonl`
- `MCP_HOST` defaults to `127.0.0.1`
- `MCP_PORT` defaults to `8000`
- `MCP_URL` defaults to `http://127.0.0.1:8000/mcp`

## Run

```bash
uv sync
uv run inventory-bootstrap
uv run inventory-mcp-server
```

In another terminal:

```bash
uv run inventory-agent "Summarize the Canada warehouse inventory for Asus products and draft an email to ops@example.com"
```

For HTTP-based testing:

```bash
uv run inventory-api
```

Open the browser chatbot at [http://127.0.0.1:8080/chatbot](http://127.0.0.1:8080/chatbot) to test the staged conversation flow and preview email content.

Then call step 1:

```bash
curl -X POST http://127.0.0.1:8080/agent/run \
  -H "Content-Type: application/json" \
  -d '{"query":"what is the summary of the product \"Asus RAMPAGE V EXTREME\""}'
```

Step 2, approve drafting and provide the recipient email:

```bash
curl -X POST http://127.0.0.1:8080/agent/run \
  -H "Content-Type: application/json" \
  -d '{"thread_id":"<thread-id>","query":"Yes Approved, send the summary to below email, vishwa.jith360@gmail.com"}'
```

Step 3, approve sending:

```bash
curl -X POST http://127.0.0.1:8080/agent/run \
  -H "Content-Type: application/json" \
  -d '{"thread_id":"<thread-id>","query":"approved"}'
```

## Human-in-the-loop

The agent uses LangChain's `HumanInTheLoopMiddleware` with a checkpointer. When a protected tool is about to run, the CLI will ask you to:

- approve
- edit tool arguments as JSON
- reject and provide feedback

## Output

- SQLite database: `artifacts/inventory.db`
- Dummy sent email log: `artifacts/sent_emails.jsonl`
