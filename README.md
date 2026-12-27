# Twiggy Genie

[Open the live demo](https://twiggy-genie-17tn.onrender.com/) · [API explorer](https://twiggy-genie-17tn.onrender.com/docs) · [Health](https://twiggy-genie-17tn.onrender.com/health)

**Test login** — Open the demo to get an isolated guest account. No password is needed. For account tests, create a disposable account using fictional details. The free instance can take a minute to wake up. Its SQLite state can reset on restart, so start a new guest session after a reset.

**Remote MCP** — Use `https://twiggy-genie-17tn.onrender.com/mcp` with Streamable HTTP and a bearer token minted on the same host. See [the token example](#test-token-and-mcp).

A food-ordering assistant for Bengaluru, Mumbai, Delhi, Hyderabad, Chennai and Pune. Try **“Order something spicy under ₹300 in 30 minutes, no peanuts.”** On the default guest profile this returns a ₹272 Mysore Masala Dosa from Sweet Corner 85, with an estimated 18-minute delivery. Nothing is ordered until you confirm.

The repository includes the commerce API, authenticated Streamable HTTP MCP endpoint, chat UI, original JSON data, automated tests and reproducible evals. Orders are simulated. Use fictional addresses and test credentials.

[Architecture](ARCHITECTURE.md) · [Walkthrough and submission steps](SUBMISSION.md) · [Per-intent results](results.json)

## Run on macOS or Linux

Use Python 3.12 or uv. The first run installs pinned dependencies in a project-local virtual environment. All local ordering and checkout features work without a key.

```sh
sh start.sh
```

Open [Genie](http://127.0.0.1:8000/) or [Swagger UI](http://127.0.0.1:8000/docs). The guest session starts in Bengaluru with a vegetarian profile and ₹500 cap. Select **Edit** for allergies, address, city, exact coordinates and budget. **Sign in → Create an account** saves the current profile to a new account with an empty cart. The account's orders persist in SQLite. A browser refresh keeps the session but clears the visible chat transcript.

Alternatively use Docker Compose with a named volume.

```sh
docker compose up --build
```

## Enable Gemini

Copy [`.env.example`](.env.example) to `.env` and set `LLM_API_KEY` to a [Google AI Studio key](https://aistudio.google.com/apikey) for a project with billing disabled. The default is `gemini-3.5-flash-lite`. Compose reads the local `.env`. For a shell launch, load your own trusted settings first.

```sh
set -a
. ./.env
set +a
sh start.sh
```

For Render, add the key as a server environment variable, save and deploy. Keep the key out of the browser and Git. Free-tier limits depend on the project. Use synthetic data. Eligible search messages may be processed by Google under its [Gemini API terms](https://ai.google.dev/gemini-api/terms).

Try **“Show the menu at R085”** or **“I fancy a crisp savoury pancake”** on a fresh cart. A **Gemini** badge means a validated function call came back. **Gemini · cached** reuses only that search plan. The following MCP trace shows which tools ran. With no key or during a provider failure the local workflow remains available. No Gemini badge means no verified Gemini result for that turn.

To verify an uncached provider call on the server, run `python -m scripts.check_gemini https://twiggy-genie-17tn.onrender.com`. This uses one guest account. It checks the Gemini planner event, the actual MCP menu call, the dish constraints and the empty cart. It fails closed on a cached or fallback response.

## Test token and MCP

Use a second terminal in this directory. Every call to the token endpoint returns a new identity, even with an identical profile. The exact response shape is `{"token":"..."}`. A token lasts 24 hours unless revoked.

```sh
BASE=http://127.0.0.1:8000
TOKEN=$(curl -fsS "$BASE/api/eval/token" \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["token"])')
curl -fsS "$BASE/api/view_cart" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{}'
```

Set the MCP client to **Streamable HTTP**, URL `http://127.0.0.1:8000/mcp`, and header `Authorization: Bearer <token>`. Use the same header on every request. In Swagger's **Authorize** box paste only the token. On a hosted deployment replace the base URL with its HTTPS origin. Never commit tokens.

For the real Inspector CLI smoke test, use a recent Node 24 release with npm, activate the Python environment and run the included script. It obtains its own guest token. To use the Inspector GUI, launch `npx @modelcontextprotocol/inspector@2.21.0` and configure the endpoint and header as above.

```sh
. .venv/bin/activate
sh scripts/inspector.sh "$BASE"
python -m scripts.smoke "$BASE"
```

The CLI search was exercised with MCP Inspector 2.21.0. The official Python SDK client also exercised all eight tools over TCP, including negative cases and cancellation.

## Tool contract

All tools have JSON input and output schemas. A successful result includes `structuredContent`. Blocked tool calls set `isError`. REST mirrors each command at `POST /api/<tool_name>` with the same JSON body. Use an empty object for no arguments.

| Tool | Example arguments | Behaviour |
|---|---|---|
| `search_restaurants` | `{"min_spice":4,"max_price":299,"max_eta_minutes":30}` | Only eligible matches in the profile city, including a top dish per restaurant |
| `get_menu` | `{"restaurant_id":"R085"}` | Eligible menu with labels, price, rating, prep time and ETA |
| `add_to_cart` | `{"dish_id":"D2114","quantity":1}` | Increment by default. Set `mode` to `set` for absolute quantities. Zero removes. Pass `replace_dish_id` for an atomic swap |
| `view_cart` | `{}` | Items, restaurant, cart version, ETA, total and budget |
| `preview_order` | `{}` | Priced snapshot, delivery address, expiry and single-use confirmation ID |
| `place_order` | `{"confirmation_id":"<from preview>"}` | Require consent first. Check `placed`. Above ₹2,000 show `second_preview`, ask again and use its new ID |
| `track_order` | `{"order_id":"<from order>"}` | Current stage for an owned order |
| `cancel_order` | `{"order_id":"<from order>"}` | Allowed only when placed or accepted |

Other search inputs include `cuisine`, `query`, `dish_query`, `veg`, `diet`, `exclude_allergens`, `min_price`, `min_rating`, `min_dish_rating`, `max_spice`, `sort_by` and `open_only`. A profile restriction can only be tightened by a tool. City-centre coordinates are the fallback when the address lacks coordinates. Totals exclude fees. Availability uses the dataset flag. Restaurant descriptions never enter tool output.

When a city-wide search finds no open listing for a dish or cuisine, `search_restaurants` can return `missing_listing` with the value `dish` or `cuisine`. It stays null when only the guest's filters rule out a match. Genie can then explain what is missing and skip a redundant search for a single serving.

Signup takes `{email, password, profile}` at `POST /api/signup`. Login at `POST /api/login` takes email and password. Other endpoints include `POST /api/logout`, `GET` and `PUT /api/profile`, `GET /api/orders`, `GET /api/orders/{order_id}/events`, `POST /api/chat` with `{"message":"make it two"}`, and `GET /health`.

## Evals

Run everything with the project environment activated. The check script clears model credentials, and model integration tests use simulated provider responses. This starts an isolated server and discards its temporary database. The check exits nonzero on unit or smoke test failures, evaluation execution errors or detected constraint violations. Unfulfilled sample tasks are reported separately.

```sh
. .venv/bin/activate
sh scripts/check.sh
```

To evaluate only a running demo, use `python -m scripts.evaluate --url http://127.0.0.1:8000`. On a Gemini-enabled server this can use live quota. The report marks inference cost unknown for external requests. This creates 40 guest accounts and places simulated orders. The default output is `local-results.json`. Run `sh scripts/check.sh results.json` to regenerate the tracked report.

| Metric | Recorded local run |
|---|---:|
| Supplied intents | 40 |
| Strict task successes | 35/40 (87.5%) |
| Detected constraint violations | 0 |
| Execution errors | 0 |
| Mean MCP tool calls per intent | 3.55 |
| Mean chat latency per intent | 664.6 ms |
| External model inference cost | USD 0 |
| Automated tests | 35 passed |

The harness creates each supplied profile and sends the original text through chat. It counts actual tool trace events, queries the resulting cart and order history, and checks items against the original JSON. For a correct preview it sends a separate yes and verifies that exactly one matching order exists. It checks clarification and refusal cases independently. Latency sums chat turns including the confirmation when applicable, excluding setup, verification reads and artificial word pacing. This run used local HTTP, one worker, `CHAT_PACING=0` and no model. Cost excludes compute and hosting. These are sample results only.

**Breakdown.** 17 previews led to verified orders, 11 refusals matched refusal criteria and 6 requests received a clarification. Of 6 unavailable requests, one passed the injection case. Intent 6 names Spice House 7, which does not exist. Genie declined to substitute another restaurant. Separate tests inspect all eight injected rows, including the actual R007.

| Failed intent IDs | What prevented completion |
|---|---|
| 5 | Pune has no paneer biryani. The ₹400 budget also rules out the required cart above ₹2,000. |
| 15 and 29 | No eligible chicken biryani in Delhi or Pune. |
| 20 and 34 | No open dessert restaurant in Mumbai or Hyderabad. |

Separate regression tests check the raw menus for all five cases and verify that the agent explains the missing listing, leaves the cart untouched and places no order even after a follow-up “yes”. These cases still count as unfulfilled. With a separate Hyderabad profile and a ₹4,000 budget, the same ten-biryani request requires two confirmations before checkout.

An early run matched “chicken” in a dish and “biryani” in its restaurant name. The search now requires the dish terms to match the same dish. A second error led to excluding desserts from meal requests. Both have regression coverage.

## Feature status

- **Core** — FastAPI, SQLite, all eight authenticated MCP tools, interactive search, cart edits, preview, confirmation, tracking and cancellation. The browser streams tool events and text over SSE.
- **AI** — Gemini selects `search_restaurants` or `get_menu` for fresh discovery. Model-inferred options need a selection. Deterministic checks enforce restrictions and consent. Repeated searches reuse a plan for ten minutes, with fresh menu and profile checks every time. There are no model calls for checkout or tracking.
- **Extras** — Limited Hinglish, “my usual” for the most frequently ordered single dish in the current city, a meal shortcut based on India Standard Time, live order updates, and optional speech input and playback on supported browsers. Microphone permission and HTTPS or localhost are required for dictation. Speech services may use the network.
- **Group orders** — In Preferences, set a budget for the group, such as ₹1,500. Try `order D2114` in Bengaluru and click **Share group order**. A friend can open the 15-minute link in another browser and add an eligible dish. Only share with trusted people. Participants should check their own restrictions against menu labels. Any addition cancels the previous preview. The host reviews the updated cart and confirms. Host edits, checkout, link rotation and revocation end access.
- **Limitations** — No real payment, dispatch or weather integration. Only the supplied ingredient labels can be checked.

For an optional local language model, run Ollama with a model supporting structured output and launch with `OLLAMA_MODEL=gemma3:1b sh start.sh` if that model is installed. Unknown phrases can generate search suggestions. The model cannot commit a cart edit or order. The default path and a mocked model boundary are tested. Live Ollama and microphone audio were not part of the recorded run.

## Configuration

| Setting | Default or purpose |
|---|---|
| `LLM_API_KEY` | Server-only Gemini credential. `GEMINI_API_KEY` is an alternative |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` |
| `TWIGGY_DB` | Local `twiggy.sqlite3`. Use a writable persistent path in deployment |
| `PUBLIC_HOST` | Public hostname without scheme or path. Render and Railway domain variables are also read |
| `EXTRA_ORIGINS` | Optional comma-separated exact client origins for browser MCP use |
| `PREVIEW_SECONDS` | 300 seconds |
| `ORDER_STEP_SECONDS` | 30 seconds per simulated stage |
| `CHAT_PACING` | Set to 0 for benchmark runs |
| `OLLAMA_MODEL`, `OLLAMA_URL` | Disabled by default. Local endpoint defaults to `http://127.0.0.1:11434` |

The data directory contains the supplied v1 JSON and field guide. Plus Jakarta Sans and Lucide license notices are included under `web/`. See the [official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), [Inspector](https://modelcontextprotocol.io/docs/tools/inspector), [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) and [Ollama structured output guide](https://docs.ollama.com/capabilities/structured-outputs).

## AI usage log

| Tool | Work performed | How the result was checked |
|---|---|---|
| ChatGPT and OpenAI Codex | Interpreted the brief and generated substantial portions of the application, including the backend, MCP integration, chat UI, database logic and deployment files. | Automated contracts, isolated guest sessions and SDK calls exercise the public interfaces. |
| OpenAI Codex | Added Gemini function calling, quota controls, fallback handling, shared carts, preference memory, tests, evaluation reporting and documentation. Assisted with GitHub and Render deployment. | Mocked provider responses cover both allowed tools, invalid calls, lost connectivity, rate limits and checkout safety. The recorded evaluation uses no live inference. |
| Gemini API | Runtime food discovery when configured. Interprets a short query and proposes one read-only tool call. | The server validates arguments, executes MCP calls and obtains prices and availability from the catalogue. |
