# Twiggy Genie architecture

One Python service hosts the web client, commerce API, Genie workflow and the authenticated MCP transport. The browser can keep an order stream open while another request changes the cart. One worker and one writable SQLite database are the deployment unit.

## Request paths

```mermaid
flowchart TD
    B[Web browser] -->|POST /api/chat| G[Genie workflow]
    G -->|SDK client with bearer| M[Streamable HTTP /mcp]
    X[MCP Inspector or remote client] -->|Bearer| M
    M --> C[Commerce commands]
    B -->|Cart panel and tracking| R[Authenticated REST]
    R --> C
    C --> S[(SQLite)]
    G -->|Unrecognized phrasing only| O[Optional local Ollama]
```

The MCP Python SDK validates the advertised JSON Schemas and produces structured content and JSON text. Genie's SDK client uses an in-process HTTP transport to the same authenticated ASGI route. This avoids a second TCP hop, loopback port configuration and forwarding a user's bearer token to an arbitrary host. The smoke script exercises the public wire format over TCP. The REST handlers and the eight MCP tools use the same command registry and Pydantic models.

## Data and policy

- The seed transaction creates catalogue rows with the supplied IDs. Only structured fields are copied. Description text is excluded from the schema. Dish terms come from menu titles. Browser rendering uses text nodes for dynamic values.
- Profiles and chat state live on users. Login uses a random salt and scrypt with N=131072, r=8 and p=1. Random, opaque bearer tokens have a 24-hour lifetime. The sessions table stores their SHA-256 digests. The browser holds a token in session storage. Logout revokes it. Guest records older than a day are purged during user creation.
- Each call resolves the bearer into a user ID at the boundary. Tool inputs have no user ID or profile mutation field. Cart keys include user ID. Order reads and writes constrain owner and order ID together. There is one pending checkout per account.
- Diet rules are cumulative. Vegetarian accepts veg. Jain also requires the Jain flag. Eggetarian accepts veg and egg. Nonveg allows all three labels. Allergens from the profile and extra restrictions are combined. Unknown profile allergens fail validation. Dietary checks reflect dataset labels only and cannot establish real food safety.
- The budget is a hard cap on the complete cart. The default is ₹500. A lower chat limit persists for edits, and “under” means strictly below. For a larger order, change the profile first. Profile changes clear the cart and invalidate any preview. No fees or tax were supplied. Total is the sum of quantity times unit price.
- A cart can contain multiple items from one restaurant. Replacing a line happens in one transaction. Any failed check rolls back the edit. A user can remove an item even if the restaurant has since closed.
- Distance uses the Haversine formula with a 6,371 km Earth radius. Travel time is rounded up at 25 km/h. Each dish adds its preparation time. A cart uses the slowest dish plus one journey, assuming parallel cooking. A coordinate pair in the profile overrides the city centre. An address string alone is a label and is not geocoded.
- Availability follows the supplied `is_open` flag. Opening hours are display metadata. The simulator derives the stage from elapsed time, with a default 30 seconds per stage. Cancellation is allowed until preparation begins. SSE pushes each change and closes on a terminal state.

## Checkout state

```mermaid
stateDiagram-v2
    [*] --> Cart
    Cart --> Preview: Validate and issue ID
    Preview --> Placed: Consent and total at most ₹2000
    Preview --> SecondPreview: Consent and total above ₹2000
    SecondPreview --> Placed: New consent and new ID
    Preview --> Cart: Edit or expiry
    SecondPreview --> Cart: Edit or expiry
    Placed --> [*]
```

1. Preview recalculates the cart from the database and issues an opaque 256-bit random ID. A per-user record binds its digest to the full priced cart, version, address, city, stage and expiry. A newer preview supersedes the previous one. Genie stores its own pending ID server-side in the user's transient chat state.
2. Checkout uses a SQLite immediate write transaction. It verifies the owner, ID, expiry, current diet and allergens, restaurant availability, current budget and snapshot equality. A change to the cart and back also invalidates the ID because the version has moved.
3. The transaction consumes the ID. Above ₹2,000 the first call returns a new second-stage preview with `placed=false`. Only the next valid submission can insert the order. Order insertion and clearing the cart commit together. Six simultaneous submissions are covered by a one-winner test.
4. Genie calls checkout only for a standalone positive reply while a preview is pending. A different reply revokes its pending preview. An external MCP client is responsible for actually showing the preview and gathering consent. The server can enforce possession and sequencing, but cannot prove a human spoke to another client.

## Agent decisions

The default planner is deterministic. It handles explicit actions, matches dish words and supported filters, and asks one question when there is no actionable target or a reference is ambiguous. It requests eligible results through MCP, checks the selected menu, adds with an expected version, and previews. Suggestions are stored by account so “the second one” can refer to a prior list. “My usual” uses the latest non-cancelled order in the same city from recent history and supports a single line. Reordering still checks availability, price and safety.

With Ollama configured, unrecognized phrases may yield validated search hints. The prompt includes user text only. A model proposal leads to selectable suggestions. The model gets no credentials, IDs for checkout, order history, or tool execution authority. The workflow can operate with the model offline. Natural-language coverage is bounded. Complex group orders, unlisted food restrictions and arbitrary paraphrases can require clarification.

## Operation and limits

SQLite WAL and short transactions support this dataset. The per-account chat locks are process-local. To scale to multiple replicas, move state to shared persistent storage, use transactional row locks for checkout and coordinate chat turns across processes. Add durable rate limiting and managed identity before handling real customers. A free ephemeral instance can lose accounts, sessions and orders. This is a simulator, with no payment or delivery integrations.

## Code map

| File | Responsibility |
|---|---|
| `genie/app.py` | FastAPI routes, auth dependencies, origin settings, SSE |
| `genie/protocol.py` | SDK server, Streamable HTTP manager and SDK client |
| `genie/models.py` | Strict schemas and supported profile labels |
| `genie/store.py`, `genie/schema.sql` | Seed, transactions, identity and persistence |
| `genie/commerce.py` | Search, carts, confirmation gate and lifecycle |
| `genie/language.py`, `genie/agent.py` | Parsing, bounded model hints, dialogue and tool calls |
| `web/` | Dependency-free browser UI with local icons and font |
| `scripts/`, `tests/` | End-to-end evals, MCP smoke checks, contract and regression tests |
