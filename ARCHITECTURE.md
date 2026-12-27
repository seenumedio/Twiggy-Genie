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
    G -->|Fresh search only| P[Gemini planner]
    P -->|Validated read tool| G
    G -->|Optional local hints| O[Ollama]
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

Gemini is the tool selector for new food searches when a server key is configured. The planner sends one short message to the Gemini Interactions API with `store=false` and two reduced schemas. For indirect cravings, the dish field offers distinct base names from the supplied menu. Direct searches skip that list to conserve tokens. Account records, cart contents, bearer credentials, history and restaurant descriptions are excluded. A heuristic skips obvious sensitive text. It cannot identify all personal details, so use fictional requests.

The server accepts a single `search_restaurants` or `get_menu` call, validates it with the MCP input models, and requires a restaurant ID in the user’s message before opening its menu. Explicit filters win. If the model interprets an unfamiliar craving, the user must select a suggested item before any write. For recognized direct orders, the workflow uses the locally parsed constraints for cart edits. It reads a matching menu, edits with the expected cart version and previews the result. Prices, availability and totals come from commerce. No generated prose or model call can authorize checkout.

The planner caps each response at 128 tokens with an eight-second deadline. One process permits six attempts in a rolling minute and 100 in 24 hours. A 429 pauses calls for 60 seconds. There are no automatic retries. A ten-minute cache keyed by model and normalized query digest stores only read plans. Every request rechecks the current catalogue and user permissions. Restarts reset these limits. The provider's quota and billing settings remain authoritative.

Missing keys, provider errors and invalid calls fall back to local parsing. Ollama can optionally resolve unknown phrases when Gemini is unconfigured. Suggestion IDs are scoped to the account. “My usual” ranks single-item orders from the last 25 purchases by frequency, using recency to break ties and skipping cancelled orders and other cities. “Reorder” uses the last eligible order. Both paths recheck current availability and restrictions. Tracking, cancellation, selections, edits and explicit consent bypass Gemini.

## Shared carts

The owner starts a group with `POST /api/group` and revokes it with `DELETE /api/group`. A short-lived random invitation travels in the URL fragment. The browser removes the fragment and sends the invitation only in a JSON body to `POST /api/group/menu` or `POST /api/group/add`. SQLite stores a digest, owner ID, expiry and cart version in `group_links`. Only one invitation is valid per owner.

A participant can see eligible menu labels and add one serving at a time. The host’s city, restaurant, available budget, diet and allergen limits still apply. The participant needs to check their own dietary needs. A guest edit checks the cart version inside the write transaction, invalidates prior previews and advances the invitation version. Other owner edits make the invitation stale. Only the host can review the cart and authorize checkout. The host tab refreshes a shared cart every four seconds while visible. Order tracking uses a separate SSE stream.

## Operation and limits

SQLite WAL and short transactions support this dataset. The per-account chat locks are process-local. To scale to multiple replicas, move state to shared persistent storage, use transactional row locks for checkout and coordinate chat turns across processes. Add durable rate limiting and managed identity before handling real customers. A free ephemeral instance can lose accounts, sessions and orders. This is a simulator, with no payment or delivery integrations.

## Code map

| File | Responsibility |
|---|---|
| `genie/app.py` | FastAPI routes, auth dependencies, origin settings, SSE |
| `genie/protocol.py` | SDK server, Streamable HTTP manager and SDK client |
| `genie/models.py` | Strict schemas and supported profile labels |
| `genie/store.py`, `genie/schema.sql` | Seed, transactions, identity and persistence |
| `genie/groups.py` | Expiring invitations and restricted additions |
| `genie/commerce.py` | Search, carts, confirmation gate and lifecycle |
| `genie/planner.py` | Gemini function schemas, validation, timeouts, cache and limits |
| `genie/language.py`, `genie/agent.py` | Parsing, bounded model hints, dialogue and tool calls |
| `web/` | Dependency-free browser UI with local icons and font |
| `scripts/`, `tests/` | End-to-end evals, MCP smoke checks, contract and regression tests |
