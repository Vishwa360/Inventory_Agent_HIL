# Build An Inventory Email Agent With LangChain 1.0, FastMCP, FastAPI, And Human-In-The-Loop Review

## Introduction

In this tutorial, we will build an AI-powered inventory assistant that:

- answers natural language questions from a CSV dataset
- converts the dataset into a SQLite database
- uses MCP tools exposed through FastMCP
- supports a staged human-in-the-loop workflow
- drafts emails from inventory summaries
- allows draft editing before sending
- sends through a dummy email tool for safe testing
- includes a browser chatbot to test the full flow

The final system supports this interaction pattern:

1. The user asks for a product summary.
2. The system returns the summary and asks whether to draft an email.
3. The user approves and provides a recipient email.
4. The system generates a draft email and asks whether to send it.
5. The user can approve, reject, or edit the draft.
6. If the user edits the draft, the updated draft is shown again for approval.
7. If the user approves, the dummy send tool executes.

This project uses:

- `uv` for package management
- LangChain 1.0 `create_agent`
- FastMCP streamable HTTP tools
- FastAPI for HTTP endpoints and chatbot testing
- SQLite for local structured querying

## Project Structure

The main files in the solution are:

- `data/inventory_dataset_example.csv`
- `src/inventory_email_agent/db.py`
- `src/inventory_email_agent/mcp_server.py`
- `src/inventory_email_agent/agent.py`
- `src/inventory_email_agent/api.py`
- `src/inventory_email_agent/chatbot.html`
- `README.md`

## Step 1: Initialize The Project With uv

Create a Python project managed by `uv`.

The `pyproject.toml` includes the required libraries:

- `langchain`
- `langchain-openai`
- `langchain-mcp-adapters`
- `langgraph`
- `fastmcp`
- `fastapi`
- `pydantic`

It also defines runnable scripts:

- `inventory-bootstrap`
- `inventory-mcp-server`
- `inventory-agent`
- `inventory-api`

Install dependencies:

```bash
uv sync
```

## Step 2: Convert The CSV Dataset Into SQLite

The dataset lives in:

```text
data/inventory_dataset_example.csv
```

The bootstrap logic in `src/inventory_email_agent/db.py`:

- reads the CSV
- normalizes the column values
- creates a SQLite table called `inventory_records`
- inserts all records into `artifacts/inventory.db`

Run it with:

```bash
uv run inventory-bootstrap
```

Why SQLite?

- it gives us a reliable structured query layer
- the LLM only needs to produce SQL, not parse CSV directly
- it makes filtering by fields like `product_name` much easier

## Step 3: Expose MCP Tools With FastMCP

The MCP server is defined in `src/inventory_email_agent/mcp_server.py`.

It exposes four tools.

### Tool 1: Natural Query To SQL And Data Fetcher

`natural_query_to_sql_fetcher`

This tool:

- takes a natural language question
- asks the LLM to generate a safe SQLite `SELECT` query
- executes the query
- returns the SQL plus the matching rows

Important design choice:

- if the user mentions a product name, the prompt tells the model to filter on `product_name`
- if the product name is exact, it should use exact matching instead of `LIKE`

Example:

```sql
SELECT country_name, warehouse_name, product_name, total_item_quantity
FROM inventory_records
WHERE country_name = 'Canada'
  AND product_name = 'Asus RAMPAGE V EXTREME'
LIMIT 25
```

### Tool 2: Data To Natural Language Response

`data_to_natural_language_response`

This tool:

- takes SQL results
- turns the rows into a human-readable inventory summary
- grounds the text in the returned data

### Tool 3: Natural Language Response To Draft Email

`natural_language_response_to_draft_email`

This tool:

- converts the summary into an email draft
- generates a subject and body
- returns a structured email draft object

### Tool 4: Dummy Send Email

`dummy_send_email`

This tool:

- does not send a real email
- logs the outgoing payload to `artifacts/sent_emails.jsonl`

That makes the system safe to test end-to-end.

Start the MCP server:

```bash
uv run inventory-mcp-server
```

## Step 4: Build The LangChain 1.0 Agent

The agent setup is in `src/inventory_email_agent/agent.py`.

It uses:

- LangChain 1.0 `create_agent`
- `MultiServerMCPClient`
- `HumanInTheLoopMiddleware`
- `InMemorySaver`

The tool chain is:

1. query inventory data
2. summarize the result
3. draft an email
4. send through the dummy tool

The middleware protects:

- `natural_language_response_to_draft_email`
- `dummy_send_email`

This follows the LangChain human-in-the-loop model where tool execution can be:

- approved
- edited
- rejected

## Step 5: Add A CLI For Manual HITL Testing

The CLI in `src/inventory_email_agent/cli.py` supports:

- interactive review of tool calls
- approve/edit/reject decisions
- resume after interrupts

Example:

```bash
uv run inventory-agent "Summarize the Canada warehouse inventory for Asus products and draft an email to ops@example.com"
```

This is useful for terminal-based testing, but for a more natural experience we also add a web layer.

## Step 6: Add A FastAPI Layer For A Staged Workflow

The FastAPI app in `src/inventory_email_agent/api.py` provides:

- `GET /health`
- `POST /agent/run`
- `GET /`
- `GET /chatbot`

### Why Add A FastAPI Layer?

The raw LangChain agent is useful, but for a user-facing flow we wanted strict control over the conversation:

1. summary first
2. draft approval second
3. send approval third

So the API maintains conversation state in memory with a `thread_id`.

### API Stages

The conversation store tracks:

- `awaiting_draft_approval`
- `awaiting_send_approval`
- `completed`

This creates a deterministic workflow instead of letting one prompt skip directly to sending.

## Step 7: Support Free-Text Draft Editing

One of the most useful improvements is free-text editing during the send-review stage.

For example:

```text
Edit the email to add Best Regards, Vishwajith
```

This is handled in `src/inventory_email_agent/api.py`.

When the API is in `awaiting_send_approval`:

- it detects whether the user is giving an edit instruction
- it uses the current draft as source material
- it asks the LLM to revise only what the user requested
- it returns the updated draft for approval again

This matches the intent of LangChain HITL editing, but works naturally through plain chat messages.

The backend also supports explicit edit payloads in the documented LangChain shape:

```json
{
  "decision_type": "edit",
  "edited_action": {
    "name": "dummy_send_email",
    "args": {
      "recipient_email": "user@example.com",
      "subject": "Updated subject",
      "body": "<p>Updated body</p>"
    }
  }
}
```

## Step 8: Add A Browser Chatbot

To test the flow in a more realistic way, we added `src/inventory_email_agent/chatbot.html`.

This chatbot:

- talks to `/agent/run`
- keeps the active `thread_id`
- shows the staged conversation in chat form
- previews email drafts
- renders HTML email content if present
- includes a side-panel draft editor

The chatbot is served directly by FastAPI at:

- `/`
- `/chatbot`

Start the API:

```bash
uv run inventory-api
```

Open:

```text
http://127.0.0.1:8080/chatbot
```

## Step 9: Test The End-To-End Flow

Here is the intended step-by-step flow.

### Step 1: Ask For A Product Summary

Example:

```text
what is the summary of the product "Asus RAMPAGE V EXTREME"
```

Response:

- inventory summary
- a follow-up question asking whether to draft an email

### Step 2: Approve Draft Creation

Example:

```text
Yes approved, send the summary to vishwa.jith360@gmail.com
```

Response:

- generated draft email
- a follow-up question asking whether to send it

### Step 3: Edit The Draft If Needed

Example:

```text
Edit the email to add Best Regards, Vishwajith
```

Response:

- updated draft email
- approval request again

### Step 4: Approve Sending

Example:

```text
approved
```

Response:

- dummy send tool executes
- confirmation that the email was sent

## Step 10: Inspect Dummy Send Results

The dummy send payload is stored in:

```text
artifacts/sent_emails.jsonl
```

Each line contains:

- recipient email
- subject
- body
- timestamp
- status

This is useful for testing without integrating a real email provider.

## Step 11: Common Problems And Fixes

### Problem 1: Product Queries Return The Wrong Item

Fix:

- improve the SQL-generation prompt
- explicitly map natural product references to the `product_name` column
- use exact matching for exact product names

### Problem 2: The Browser UI Shows `Failed to fetch`

Fix:

- make sure `uv run inventory-api` is running
- refresh the page after restarting the API
- use the backend health check built into the chatbot

### Problem 3: Plain-Text Edit Messages Do Not Update The Draft

Fix:

- detect edit-like chat messages in the send-review stage
- revise the draft with the LLM
- return the updated draft for approval again

## Step 12: Why This Architecture Works Well

This architecture is practical because:

- SQLite gives deterministic structured retrieval
- MCP tools isolate each capability cleanly
- FastAPI gives a user-facing workflow layer
- LangChain HITL patterns map naturally to draft/send approvals
- the chatbot makes it easy to validate the experience visually

The design is also modular:

- you can replace the dummy send tool with a real email provider later
- you can replace in-memory conversation state with Redis or a database
- you can move from local files to production storage without changing the flow logic much

## Final Thoughts

This project is a good example of how to combine:

- LLM reasoning
- structured querying
- human approvals
- safe workflow orchestration

Instead of letting the model do everything in one shot, we break the work into controlled stages:

- query data
- summarize
- draft
- review
- edit if needed
- send

That makes the system easier to test, safer to operate, and much closer to how real business workflows behave.

## Run Commands Recap

Install dependencies:

```bash
uv sync
```

Build the SQLite database:

```bash
uv run inventory-bootstrap
```

Run the MCP server:

```bash
uv run inventory-mcp-server
```

Run the API and chatbot:

```bash
uv run inventory-api
```

Open the chatbot:

```text
http://127.0.0.1:8080/chatbot
```

## Optional Next Steps

If you want to extend this project further, the next logical improvements are:

- connect to a real email provider
- persist conversation state in a database
- add user authentication
- store approved drafts separately from sent drafts
- add product search suggestions for near matches
- deploy the FastAPI app and MCP server to a cloud environment
