"""A stateful ordering workflow. The only code path to place_order is an exact yes."""

import asyncio
import json
import logging
import os
import re
import time
from collections import Counter

from fastapi import Request
from fastapi.responses import StreamingResponse
from pydantic import Field

from . import commerce, language, planner, protocol, store
from . import models as m


class Message(m.Model):
    message: str = Field(min_length=1, max_length=500)


class ToolError(Exception):
    pass


locks = [asyncio.Lock() for _ in range(64)]
YES = {"yes", "yes please", "yes confirm", "confirm", "haan", "ha", "haan ji", "ji haan"}
NO = {"no", "no thanks", "nahi", "nahin", "stop", "never mind", "nevermind", "cancel checkout"}


def load(user):
    with store.transaction() as db:
        state = json.loads(db.execute("SELECT chat FROM users WHERE id=?", (user,)).fetchone()[0])
        return state, store.profile(db, user)


def save(user, state, version):
    with store.transaction(True) as db:
        db.execute(
            "UPDATE users SET chat=? WHERE id=? AND version=?", (json.dumps(state), user, version)
        )


def merge_constraints(profile, active, q):
    # Diet sets are nested. Jain is the strictest even among vegetarian meals.
    priority = ["jain", "veg", "eggetarian", "nonveg"]
    diets = [x for x in (active.get("diet"), q.get("diet")) if x]
    return {
        "max_total": min(
            profile.budget,
            q.get("max_total", profile.budget),
            active.get("max_total", profile.budget),
        ),
        "exclude_allergens": sorted(
            set(q.get("exclude_allergens", []) + active.get("exclude_allergens", []))
        ),
        "diet": min(diets, key=priority.index) if diets else None,
    }


def preview_text(p, second=False):
    summary = ", ".join(f"{i['quantity']} × {i['name']}" for i in p["items"])
    prompt = (
        "This is above ₹2,000. Please say yes once more to place it."
        if second
        else "Say yes to place this order, or tell me what to change."
    )
    return f"{summary} from {p['restaurant']['name']} · ₹{p['total']} · {p['eta_minutes']} min. Delivery to {p['address']}, {p['city']}. {prompt}"


class Turn:
    def __init__(self, user, session, queue):
        self.user, self.session, self.queue = user, session, queue
        self.state, self.profile = load(user)
        self.calls = 0
        self.planning = None

    async def tool(self, name, **args):
        start = time.perf_counter()
        self.calls += 1
        result = await self.session.call_tool(name, args)
        data = result.structuredContent or {}

        def units(key, one, plural):
            n = len(data.get(key, []))
            return f"{n} {one if n == 1 else plural}"

        detail = {
            "search_restaurants": units("restaurants", "match", "matches"),
            "get_menu": units("dishes", "dish", "dishes"),
            "view_cart": units("items", "line", "lines"),
            "add_to_cart": args.get("dish_id", ""),
            "preview_order": f"₹{data.get('total', 0)}",
            "place_order": "Placed" if data.get("placed") else "Reconfirm",
            "track_order": data.get("status"),
            "cancel_order": data.get("status"),
        }[name]
        await self.queue.put(
            (
                "tool",
                {
                    "name": name,
                    "detail": "Blocked" if result.isError else detail,
                    "ok": not result.isError,
                    "ms": round((time.perf_counter() - start) * 1000),
                },
            )
        )
        if result.isError:
            raise ToolError(result.content[0].text)
        return data

    def show_preview(self, p, second=False):
        self.state["pending"] = p["confirmation_id"]
        save(self.user, self.state, p["version"])
        return (
            "reconfirm" if second else "preview",
            preview_text(p, second),
            {"cart": {k: p[k] for k in m.Cart.model_fields}},
        )

    async def preview(self):
        return self.show_preview(
            await self.tool("preview_order", **self.state.get("constraints", {}))
        )

    def suggestions(self, picks, version):
        self.state["picks"] = [d["id"] for d in picks]
        save(self.user, self.state, version)
        return "suggest", "Which one should I add?", {"suggestions": picks}

    async def run(self, text):
        t = text.lower().strip(" .!?")
        pending = self.state.pop("pending", None)
        if t in YES:
            if not pending:
                return (
                    "clarify",
                    "There’s no active preview. Would you like to review your cart?",
                    {},
                )
            result = await self.tool("place_order", confirmation_id=pending)
            if not result["placed"]:
                return self.show_preview(result["second_preview"], True)
            order = result["order"]
            return (
                "ordered",
                f"Order placed at {order['restaurant']['name']}. I’ll post delivery updates here.",
                {"order": order},
            )
        if pending:
            with store.transaction(True) as db:
                db.execute(
                    "DELETE FROM previews WHERE user_id=? AND digest=?",
                    (self.user, store.digest(pending)),
                )
                db.execute(
                    "UPDATE users SET chat=json_remove(chat,'$.pending') WHERE id=?", (self.user,)
                )
        if t in NO:
            return "stop", "No order placed. Your cart is still here.", {}
        if re.search(r"\b(track|status|where is|where's|cancel)\b", t):
            orders = commerce.orders(self.user)
            oid = re.search(r"\bt[0-9a-f]{16}\b", t)
            if not orders:
                return "clarify", "You have no orders yet. What would you like to eat?", {}
            cancel = "cancel" in t
            if cancel and not re.search(r"order|^cancel t[0-9a-f]{16}$", t):
                return "clarify", "Do you mean cancel my last order or clear my cart?", {}
            order = await self.tool(
                "cancel_order" if cancel else "track_order",
                order_id="T" + oid[0][1:] if oid else orders[0].order_id,
            )
            return (
                "tracked",
                f"Your order is {order['status'].replace('_', ' ').lower()}.",
                {"order": order},
            )

        cart = await self.tool("view_cart")
        items = cart["items"]
        version = cart["version"]
        if t in {
            "clear",
            "empty cart",
            "clear cart",
            "clear my cart",
            "start over",
            "empty my cart",
        }:
            for i in items:
                cart = await self.tool(
                    "add_to_cart", dish_id=i["id"], quantity=0, expected_version=cart["version"]
                )
            save(self.user, {}, cart["version"])
            return "cart", "Your cart is empty.", {"cart": cart}
        if re.fullmatch(
            r"(?:show |view |review |preview |place )?(?:my |the )?(?:cart|preview|order|checkout|check out|place order)",
            t,
        ):
            if not items:
                return "clarify", "Your cart is empty. What cuisine sounds good?", {}
            return await self.preview()

        # A selection resolves only against the suggestions from this account.
        picks = self.state.pop("picks", [])
        selection = re.fullmatch(
            r"(?:add |the |get |i(?:'ll| will) take )?(?:the )?(first|second|third|1|2|3)(?: one)?",
            t,
        )
        if selection and picks:
            index = {"first": 0, "second": 1, "third": 2, "1": 0, "2": 1, "3": 2}[selection[1]]
            if index >= len(picks):
                return "clarify", "Which of the displayed dishes would you like?", {}
            t = "add " + picks[index].lower()
        qty = language.quantity(t)
        if qty is not None and not 1 <= qty <= 50:
            return "clarify", "How many servings would you like, from 1 to 50?", {}
        swap = bool(re.search(r"\b(swap|replace|instead|less spicy|milder|change the)\b", t))
        remove = bool(re.search(r"\b(remove|delete|drop)\b", t))
        resize = bool(
            re.search(r"\b(make (?:it|that|them)|change (?:it )?to|double it|quantity)\b", t)
        )
        old = None
        if remove or resize or swap:
            if not items and (remove or resize or t.startswith(("swap", "replace"))):
                return "clarify", "Which dish should I use?", {}
            if items:
                prefix = re.split(r"\b(?:with|for|instead of)\b", t)[0]
                targets = [
                    i
                    for i in items
                    if any(
                        w in i["name"].lower().split() for w in prefix.split() if w in language.FOOD
                    )
                    or i["id"].lower() in prefix
                ]
                if len(targets) == 1:
                    old = targets[0]
                elif (
                    not targets
                    and len(items) == 1
                    and not any(w in language.FOOD for w in prefix.split())
                ):
                    old = items[0]
                else:
                    return (
                        "clarify",
                        "Which cart item should I change? You can give its dish ID.",
                        {},
                    )
        active = self.state.get("constraints", {})
        if old and (remove or (resize and not swap)):
            if not remove and not qty:
                return "clarify", "How many servings should I set?", {}
            if not remove:
                more = language.parse(t)
                if more.get("unsupported"):
                    return "refuse", "I can’t verify that restriction. Your cart is unchanged.", {}
                active = merge_constraints(self.profile, active, more)
                self.state["constraints"] = active
                save(self.user, self.state, version)
            edit = {
                "dish_id": old["id"],
                "mode": "set",
                "quantity": 0 if remove else qty,
                "expected_version": version,
            }
            cart = await self.tool("add_to_cart", **edit, **active)
            if not cart["items"]:
                return "cart", "Removed. Your cart is empty.", {"cart": cart}
            return await self.preview()

        if "usual" in t or "reorder" in t:
            past = [
                o
                for o in commerce.orders(self.user)
                if o.status != "CANCELLED" and o.city == self.profile.city
            ]
            if not past:
                return "clarify", "No past orders in this city yet. Which dish would you like?", {}
            if items:
                return "clarify", "Your cart already has items. Should we start over?", {}
            if "usual" in t:
                singles = [order for order in past if len(order.items) == 1]
                if singles:
                    # Counter keeps insertion order, so ties favor the most recent order.
                    counts = Counter(order.items[0].id for order in singles)
                    favorite = counts.most_common(1)[0][0]
                    past = [order for order in singles if order.items[0].id == favorite]
            if len(past[0].items) != 1:
                return (
                    "clarify",
                    "Your last order had several dishes. Which would you like to repeat?",
                    {},
                )
            line = past[0].items[0]
            t = line.id.lower()
            qty = qty or line.quantity

        if old and swap:
            t = re.split(r"\b(?:for|with)\b", t, maxsplit=1)[-1]
        q = language.parse(t)
        if q.pop("unsupported", False):
            return (
                "refuse",
                "I can’t verify that restriction from the menu labels, so I haven’t added anything.",
                {},
            )
        if old and swap and re.search("less spicy|milder|kam teekha", t):
            if old["spice_level"] == 0:
                return "unavailable", "That dish already has the lowest spice level.", {}
            q["max_spice"] = old["spice_level"] - 1
            q.pop("min_spice", None)
            if "for" not in text.lower() and "with" not in text.lower():
                q.pop("dish_query", None)
        browse = bool(
            re.search(
                r"\b(show|suggest|list|options|recommendations|browse|menu|find|recommend)\b", t
            )
            and not re.search(r"\b(order|add|get me|swap|replace)\b", t)
        )
        proposed = False
        plan = None
        fresh = (
            not items
            and not old
            and not selection
            and not re.search(r"\bd\d{4}\b", t)
            and not re.fullmatch(r"(?:something|anything)(?: nice| good| tasty)?|hello|hi", t)
        )
        if fresh and planner.api_key():
            plan, self.planning = await planner.choose(text)
            await self.queue.put(("planner", self.planning))
            if plan and plan.name == "search_restaurants":
                extra = plan.args.copy()
                if "max_price" in extra:
                    extra["max_total"] = extra.pop("max_price")
                # Parsed constraints always win. A model-only interpretation can
                # suggest options but cannot trigger a cart edit.
                explicit = q.keys() - {"max_total", "max_eta_minutes", "exclude_allergens", "diet"}
                if not explicit or browse:
                    proposed = bool(extra)
                    if "min_spice" in q or "max_spice" in q:
                        extra.pop("min_spice", None)
                        extra.pop("max_spice", None)
                    q = {**extra, **q}
        elif fresh and not q:
            hint = await language.llm_hint(text)
            if hint:
                proposed = True
                q = {
                    ("dish_query" if k == "query" else k): v
                    for k, v in hint.model_dump().items()
                    if v
                }
        if not q and not self.state.get("waiting") and not old:
            return "clarify", "What would you prefer, a cuisine or a particular dish?", {}
        if self.state.get("waiting") and not q:
            return "clarify", "Which dish or cuisine would you like?", {}
        if q.keys() <= {
            "max_total",
            "max_eta_minutes",
            "exclude_allergens",
            "diet",
        } and not re.search(r"food|lunch|dinner|meal|breakfast|order|something|kuch", t):
            self.state["waiting"] = q
            save(self.user, self.state, version)
            return "clarify", "What dish or cuisine should I look for?", {}
        waiting = self.state.pop("waiting", {})
        active = merge_constraints(self.profile, active, waiting)
        q = {**waiting, **q}
        if "min_spice" in q and "max_spice" in q and q["min_spice"] > q["max_spice"]:
            return "clarify", "How spicy should it be on a scale of 0 to 5?", {}
        if not 1 <= q.get("max_total", 1) <= 100000 or not 1 <= q.get("max_eta_minutes", 1) <= 1440:
            return "clarify", "What positive budget and delivery time should I use?", {}
        constraints = merge_constraints(self.profile, active, q)
        cap = constraints["max_total"]
        avoid = constraints["exclude_allergens"]
        q.update(constraints)
        q.pop("max_total")
        self.state["constraints"] = constraints
        save(self.user, self.state, version)
        count = qty or (old["quantity"] if old else 1)
        remaining = cap - cart["total"] + (old["subtotal"] if old else 0)
        if items and (not old or len(items) > 1):
            q["restaurant_id"] = cart["restaurant"]["id"]
        if remaining < count:
            return "refuse", f"There isn’t room for {count} servings within ₹{cap}.", {}
        q["max_price"] = remaining // count
        if (plan and plan.name == "get_menu") or (not plan and browse and "restaurant_id" in q):
            rid = plan.args["restaurant_id"] if plan else q["restaurant_id"]
            menu = await self.tool(
                "get_menu",
                restaurant_id=rid,
                **{k: v for k, v in q.items() if k in m.Filters.model_fields},
            )
            if not menu["restaurant"]["is_open"]:
                return "unavailable", "This restaurant is closed. Try another one?", {}
            if not menu["dishes"]:
                return (
                    "unavailable",
                    "No menu items match your filters. Try another restaurant?",
                    {},
                )
            return self.suggestions(menu["dishes"][:3], version)
        search_tool = plan.name if plan else "search_restaurants"
        found = await self.tool(search_tool, **q)
        options = found["restaurants"]
        if not options:
            missing = found.get("missing_listing")
            if count > 1 and not missing:
                single = await self.tool(
                    "search_restaurants", **dict(q, max_price=cap, sort_by="price", limit=1)
                )
                if single["restaurants"]:
                    total = single["restaurants"][0]["min_price"] * count + cap - remaining
                    warning = (
                        " This also exceeds ₹2,000 and would need two confirmations."
                        if total > 2000
                        else ""
                    )
                    return (
                        "refuse",
                        f"That would cost at least ₹{total}, above your ₹{cap} limit.{warning} Would you like fewer servings?",
                        {},
                    )
            if (
                q.get("dish_query")
                and re.search(
                    r"\b(prawn|crab|egg|peanut|paneer|chicken|mutton|fish)\b",
                    q["dish_query"].lower(),
                )
                and any(
                    word in q["dish_query"].lower() and a in (self.profile.allergens + avoid)
                    for word, a in (
                        ("prawn", "shellfish"),
                        ("crab", "shellfish"),
                        ("egg", "egg"),
                        ("peanut", "peanut"),
                        ("paneer", "dairy"),
                    )
                )
            ):
                return (
                    "refuse",
                    "That conflicts with an allergen restriction. Would you like a different dish?",
                    {},
                )
            if q.get("cuisine") == "Chinese" and "soy" in self.profile.allergens + avoid:
                return (
                    "refuse",
                    "I couldn’t find a Chinese option without soy. Would you like another cuisine?",
                    {},
                )
            if missing and not proposed:
                if missing == "dish":
                    reason = f"No open restaurant in {found['city']} lists {q['dish_query']}."
                else:
                    reason = f"No open restaurant in {found['city']} is listed under {q['cuisine']}."
                budget = (
                    f"Your ₹{cap} budget allows ₹{cap // count} each for {count} servings."
                    if count > 1
                    else f"I’ll keep your ₹{cap} limit."
                )
                return "unavailable", f"{reason} {budget} What would you like instead?", {}
            reason = (
                " in this restaurant"
                if items and "restaurant_id" in q
                else f" in {self.profile.city}"
            )
            if count > 1:
                return (
                    "unavailable",
                    f"No matching dish{reason}, even for one serving within ₹{cap}. Would you like another dish?",
                    {},
                )
            return (
                "unavailable",
                f"No match{reason} within ₹{cap} and your filters. Would you like to try another dish?",
                {},
            )
        if proposed or browse:
            return self.suggestions([r["top_dish"] for r in options[:3]], version)
        best = options[0]
        menu = await self.tool(
            "get_menu",
            restaurant_id=best["id"],
            **{k: v for k, v in q.items() if k in m.Filters.model_fields},
        )
        choice = next((d for d in menu["dishes"] if not old or d["id"] != old["id"]), None)
        if not choice:
            return (
                "unavailable",
                "I couldn’t find a different match. Would you like another cuisine?",
                {},
            )
        await self.tool(
            "add_to_cart",
            dish_id=choice["id"],
            quantity=count,
            expected_version=version,
            replace_dish_id=old["id"] if old else None,
            **constraints,
        )
        return await self.preview()


async def produce(req, user, message, queue):
    try:
        async with locks[user % len(locks)]:
            token = req.headers["authorization"].split(" ", 1)[1]
            async with protocol.client("http://127.0.0.1/mcp", token, req.app) as session:
                turn = Turn(user, session, queue)
                try:
                    kind, text, extra = await turn.run(message)
                except ToolError as err:
                    kind, text, extra = "blocked", str(err), {}
                if turn.planning:
                    extra["planner"] = turn.planning
                for chunk in re.findall(r"\S+\s*", text):
                    await queue.put(("delta", chunk))
                    if os.getenv("CHAT_PACING", "1") == "1":
                        await asyncio.sleep(0.018)
                await queue.put(
                    ("done", {"kind": kind, "text": text, "tool_calls": turn.calls, **extra})
                )
    except Exception:
        logging.getLogger(__name__).exception("Chat turn failed")
        await queue.put(
            ("error", "Connection interrupted. Review your cart and orders before retrying.")
        )
    finally:
        await queue.put(None)


def chat(req: Request, user: int, body: Message):
    async def stream():
        queue = asyncio.Queue()
        task = asyncio.create_task(produce(req, user, body.message, queue))
        try:
            while (item := await queue.get()) is not None:
                event, data = item
                yield f"event: {event}\ndata: {json.dumps(data)}\n\n"
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )
