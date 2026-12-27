# Submit Twiggy Genie

## 1. Run the project

From the extracted `twiggy-genie` folder, run `sh start.sh` with Python 3.12 or uv installed. Open [the local app](http://127.0.0.1:8000/). In another terminal, enter the same folder and run the checks.

```sh
. .venv/bin/activate
sh scripts/check.sh
```

Expect the health endpoint to report 120 restaurants and 3,000 dishes. See the README for the recorded local results and the five unfulfilled intents.

## 2. Publish a new public repository

The brief requires creation after unlock. Use a fresh repository. Confirm the contest's data sharing terms and make sure no private credentials, personal addresses or database files are staged. The archive includes the challenge JSON and excludes runtime state. From its extracted folder with Git and the [GitHub CLI](https://cli.github.com/manual/gh_repo_create) installed, use the following commands.

```sh
gh auth login
git init -b main
git add .
git diff --cached --stat
git commit -m "Build Twiggy commerce, authenticated MCP tools and Genie"
gh repo create twiggy-genie --public --source=. --remote=origin --push
gh repo view --json url -q .url
```

If the name is taken, change only the repository name. Check the returned URL in a signed-out window. The workflow file under `.github/workflows` runs checks and builds the Docker image on GitHub.

## 3. Deploy and verify

1. In [Render](https://dashboard.render.com/), create a new Blueprint from the public repository and review the included `render.yaml`. The configuration requests a single free Docker web service. Check the selected plan before creating it.
2. Wait for a healthy deployment. Render's external hostname is read automatically. On another host, set `PUBLIC_HOST` to the hostname without the scheme. Route HTTPS traffic to the container's `PORT`. Use a single worker and a writable volume at `/state` for persistence.
3. Replace the example origin below with the actual HTTPS URL, with no trailing slash. Run these commands from the extracted folder with the environment activated. They use fresh fictional guest profiles.

```sh
BASE=https://your-deployment.example
curl -fsS "$BASE/health"
python -m scripts.smoke "$BASE"
sh scripts/inspector.sh "$BASE"
```

4. Try the deployed app in a private browser window. Verify a preview, a yes and a tracking update. Submit the public repository URL, web origin and the exact endpoint ending in `/mcp` wherever the portal requests them. Use the README token instructions to generate a fresh token on that same host. Keep bearer tokens out of the public repository.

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

“Make it two” with no cart has no target, so Genie asks which dish. With one active item it can set the quantity, validate the total and present a fresh preview. A request for options returns choices. A purchase always waits for explicit confirmation. The default planner is deterministic. Optional Ollama parsing only suggests searches.

### What did the eval reveal?

In Delhi, a chicken roll from Biryani Express 93 incorrectly matched “chicken biryani”. The first implementation looked for words across a combined string. Requiring every dish word in the same menu item now yields no match in that city. That case remains a failed fulfillment in the score. A separate dinner regression excludes dessert-only restaurants. The final score is 35 out of 40 sample tasks, with zero detected constraint violations.

### What would change at scale?

Move users, carts, confirmations and orders to a persistent shared database. Lock the relevant cart row during checkout, centralize rate limits and coordinate turns across replicas. Use a durable delivery event source for tracking. Preserve the same MCP contracts and regression tests.
