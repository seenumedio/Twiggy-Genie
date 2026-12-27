# Submit Twiggy Genie

## 1. Run the project

From the extracted `twiggy-genie` folder, run `sh start.sh` with Python 3.12 or uv installed. Open [the local app](http://127.0.0.1:8000/). In another terminal, enter the same folder and run the checks.

```sh
. .venv/bin/activate
sh scripts/check.sh
```

Expect the health endpoint to report 120 restaurants and 3,000 dishes. See the README for the recorded local results and the five unfulfilled intents.

## 2. Public links

- [GitHub source](https://github.com/seenumedio/Twiggy-Genie)
- [Working solution](https://twiggy-genie-17tn.onrender.com/)
- [MCP endpoint](https://twiggy-genie-17tn.onrender.com/mcp) for authenticated Streamable HTTP clients

## 3. Verify the deployment

Use a guest session in a private browser window. Try “Show menu for R085” and inspect the planner and tool badges. On the free Render service, changes to `main` trigger a Docker deployment. Configure `LLM_API_KEY` under Environment for hosted Gemini. After deployment, verify the catalogue and the eight MCP tools using fresh fictional profiles.

```sh
BASE=https://twiggy-genie-17tn.onrender.com
curl -fsS "$BASE/health"
python -m scripts.smoke "$BASE"
sh scripts/inspector.sh "$BASE"
```

**Hosting limitation.** The [free Render filesystem](https://render.com/docs/free) is ephemeral. A restart, redeploy or idle spin-down can erase SQLite data and invalidate tokens. Generate a fresh token after a restart. Use persistent storage for durable accounts and orders. The [Blueprint documentation](https://render.com/docs/blueprint-spec) covers alternate plans and disk settings. A cloud deployment and the contest portal require access to the corresponding accounts.

## 4. Rehearse the walkthrough

### A quick demo

- Use the default guest profile. Click **Something spicy**. Point out the five tool events, the ₹272 total and the 18-minute ETA. Try “make it two”. The second portion would break the stated budget, so the original line remains.
- Edit the budget to ₹1,200. This resets the cart. Send “order spicy paneer”, “make it two”, then “swap the paneer for something less spicy”. Check the new spice level and quantity. Say “yes” and watch tracking. Try “cancel my order” before preparation begins.
- Edit the Bengaluru vegetarian profile to ₹3,000. Send “order 6 D0001”. Six dosas cost ₹2,058. Say “yes” once and inspect Orders. There is no new order yet. A second “yes” commits it.
- Show the MCP Inspector command in the README. Explain how a different guest token starts with an empty cart.

### Why is confirmation enforced in code?

A model can misunderstand the user, and an external client can skip the chat entirely. The commerce service checks a short-lived ID against the authenticated account, exact priced cart and version. SQLite serializes concurrent writes. When six callers submitted one ID in a test, one order was created. Above ₹2,000 the first ID only issues a fresh challenge. External clients must still ask their users.

### When does Genie ask a question?

“Make it two” with no cart has no target, so Genie asks which dish. With one active item it can set the quantity, validate the total and present a fresh preview. A request for options returns choices. A purchase always waits for explicit confirmation. With Gemini enabled, a validated read call can retrieve a menu or propose dishes. The commerce service retains authority over prices, profile checks and consent.

### What did the eval reveal?

In Delhi, a chicken roll from Biryani Express 93 incorrectly matched “chicken biryani”. The first implementation looked for words across a combined string. Requiring every dish word in the same menu item now yields no match in that city. That case remains a failed fulfillment in the score. A separate dinner regression excludes dessert-only restaurants. The final score is 35 out of 40 sample tasks, with zero detected constraint violations.

### What would change at scale?

Move users, carts, confirmations and orders to a persistent shared database. Lock the relevant cart row during checkout, centralize rate limits and coordinate turns across replicas. Use a durable delivery event source for tracking. Preserve the same MCP contracts and regression tests.
