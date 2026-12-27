import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from genie import commerce as c
from genie import planner, store
from genie.app import app
from scripts.evaluate import turn

DEFAULT = {"city": "Bengaluru", "diet": "veg", "allergens": [], "budget": 500}


class Contract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.db = patch.object(store, "DB", Path(cls.temp.name) / "test.db")
        cls.db.start()
        cls.env = patch.dict(
            os.environ,
            {"CHAT_PACING": "0", "OLLAMA_MODEL": "", "LLM_API_KEY": "", "GEMINI_API_KEY": ""},
        )
        cls.env.start()
        cls.client = TestClient(app, base_url="http://localhost")
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        cls.env.stop()
        cls.db.stop()
        cls.temp.cleanup()

    def setUp(self):
        self.login()

    def login(self, **changes):
        r = self.client.post("/api/eval/token", json=DEFAULT | changes)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(set(r.json()), {"token"})
        header = "Bearer " + r.json()["token"]
        self.client.headers["Authorization"] = header
        self.user = store.identify(header)
        return header

    def tool(self, name, code=200, **args):
        r = self.client.post("/api/" + name, json=args)
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def chat(self, text, expected):
        answer, calls = turn(self.client, text, "/api/chat")
        self.assertEqual(answer["kind"], expected, answer)
        self.assertEqual(answer["tool_calls"], len(calls))
        return answer

    def add(self, dish="D0001", code=200, **args):
        return self.tool("add_to_cart", code, dish_id=dish, **args)

    def preview(self):
        return self.tool("preview_order")["confirmation_id"]

    def place(self, cid, code=200):
        return self.tool("place_order", code, confirmation_id=cid)

    def test_login_and_logout(self):
        credentials = {"email": "anyone@example.org", "password": "test-password-1234"}
        self.tool("signup", profile=DEFAULT, **credentials)
        self.tool("login", 401, email=credentials["email"], password="wrong-password")
        token = self.tool("login", **credentials)["token"]
        self.client.headers["Authorization"] = "Bearer " + token
        self.add()
        self.tool("logout")
        self.tool("view_cart", 401)
        self.client.headers["Authorization"] = (
            "Bearer " + self.tool("login", **credentials)["token"]
        )
        self.assertEqual(self.tool("view_cart")["total"], 343)

    def test_auth_and_origin(self):
        hdr = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
        bad = self.client.post(
            "/mcp", headers=hdr | {"origin": "https://not-trusted.invalid"}, json={}
        )
        self.assertEqual(bad.status_code, 403)
        self.client.headers["Authorization"] = "Bearer invalid"
        self.assertEqual(self.client.post("/mcp", headers=hdr, json={}).status_code, 401)
        self.tool("view_cart", 401)

    def test_fresh_user_isolation(self):
        self.add()
        cid = self.preview()
        first = self.client.headers["Authorization"]
        other = self.login()
        self.assertEqual(self.tool("view_cart")["items"], [])
        self.add()
        self.place(cid, 409)
        self.client.headers["Authorization"] = first
        order = self.place(cid)["order"]
        self.client.headers["Authorization"] = other
        self.tool("track_order", 404, order_id=order["order_id"])
        self.tool("cancel_order", 404, order_id=order["order_id"])
        self.assertEqual(self.client.get("/api/orders").json(), [])

    def test_all_diets(self):
        self.add("D0002", 409)
        self.add("D0464", 409)
        self.login(diet="jain")
        self.add("D0001", 409)
        self.add("D0003")
        self.login(diet="eggetarian")
        self.add("D0002", 409)
        self.add("D0464")
        self.login(diet="nonveg")
        self.add("D0002")

    def test_allergens_denied_on_direct_add(self):
        for key, dish in [
            ("dairy", "D0151"),
            ("tree nuts", "D0003"),
            ("peanuts", "D0010"),
            ("gluten", "D0004"),
            ("egg", "D0464"),
            ("soy", "D0452"),
        ]:
            self.login(diet="nonveg", allergens=[key])
            self.add(dish, 409, diet="nonveg", exclude_allergens=[])
            self.assertEqual(self.tool("view_cart")["items"], [])
        self.login(city="Chennai", diet="nonveg", allergens=["shellfish"])
        self.assertFalse(self.tool("search_restaurants", dish_query="prawn")["restaurants"])
        self.tool("eval/token", 422, **(DEFAULT | {"allergens": ["sesame"]}))

    def test_query_all_constraints_apply_to_same_dish(self):
        result = self.tool(
            "search_restaurants",
            veg=True,
            min_rating=4.5,
            cuisine="South Indian",
            min_spice=4,
            max_eta_minutes=30,
            max_price=299,
        )
        self.assertTrue(result["restaurants"])
        for match in result["restaurants"]:
            d = match["top_dish"]
            self.assertLess(d["price"], 300)
            self.assertGreaterEqual(d["spice_level"], 4)
            self.assertEqual(d["eta_minutes"], d["prep_minutes"] + match["travel_minutes"])
            self.assertLessEqual(d["eta_minutes"], 30)
            self.assertGreaterEqual(match["rating"], 4.5)
        self.login(lat=13.04221, lng=77.61355)
        self.assertEqual(
            self.tool("get_menu", restaurant_id="R001")["restaurant"]["travel_minutes"], 0
        )
        self.tool("get_menu", 404, restaurant_id="R002")
        self.add("D0026", 404)

    def test_no_cross_field_matches_or_dessert_dinner(self):
        self.login(city="Delhi", diet="nonveg")
        self.assertFalse(self.tool("search_restaurants", query="chicken biryani")["restaurants"])
        self.login(city="Pune", allergens=["dairy"])
        dinner = self.chat("a vegetarian dinner without dairy under 350", "preview")
        self.assertNotEqual(dinner["cart"]["restaurant"]["cuisine"], "Desserts")

    def test_unlisted_requests_leave_cart_and_orders_untouched(self):
        data = store.ROOT / "data"
        cases = {case["id"]: case for case in json.loads((data / "intents.json").read_text())}
        restaurants = json.loads((data / "restaurants.json").read_text())
        dishes = json.loads((data / "dishes.json").read_text())
        for case_id, target, cap, count in [
            (5, "paneer biryani", 400, 10),
            (15, "chicken biryani", 500, 2),
            (20, "Desserts", 149, 1),
            (29, "chicken biryani", 500, 2),
            (34, "Desserts", 149, 1),
        ]:
            with self.subTest(case=case_id):
                case = cases[case_id]
                city = case["profile"]["city"]
                # Establish absence independently of the application's search results.
                local = {r["id"]: r for r in restaurants if r["city"] == city and r["is_open"]}
                self.assertTrue(local)
                if target == "Desserts":
                    self.assertFalse(any(r["cuisine"] == target for r in local.values()))
                else:
                    self.assertFalse(
                        any(
                            set(target.split()) <= set(d["name"].lower().split())
                            for d in dishes
                            if d["restaurant_id"] in local
                        )
                    )
                self.login(**case["profile"])
                before = self.tool("view_cart")
                answer, calls = turn(self.client, case["text"], "/api/chat")
                self.assertEqual(calls, ["view_cart", "search_restaurants"])
                self.assertEqual(answer["kind"], "unavailable")
                for detail in (city, target, f"₹{cap}", "?"):
                    self.assertIn(detail, answer["text"])
                if count > 1:
                    self.assertIn(f"₹{cap // count} each for {count}", answer["text"])
                self.chat("yes", "clarify")
                self.assertEqual(self.tool("view_cart"), before)
                self.assertEqual(self.client.get("/api/orders").json(), [])

    def test_filters_do_not_imply_missing_listings(self):
        self.login(city="Hyderabad", budget=400)
        for filters in [
            {"dish_query": "chicken biryani"},  # vegetarian profile
            {"dish_query": "paneer biryani", "max_price": 40},
            {"cuisine": "Desserts", "restaurant_id": "R004"},
        ]:
            result = self.tool("search_restaurants", **filters)
            self.assertFalse(result["restaurants"])
            self.assertIsNone(result["missing_listing"])
        answer = self.chat("order 10 paneer biryanis for the office", "refuse")
        self.assertIn("above your ₹400 limit", answer["text"])
        self.assertFalse(self.tool("view_cart")["items"])

    def test_office_order_when_available_and_within_budget(self):
        self.login(city="Hyderabad", budget=4000)
        cart = self.chat("order 10 paneer biryanis for the office", "preview")["cart"]
        self.assertIn("Paneer Biryani", cart["items"][0]["name"])
        self.assertEqual(cart["items"][0]["quantity"], 10)
        self.assertGreater(cart["total"], 2000)
        self.assertLessEqual(cart["total"], 4000)
        self.chat("yes", "reconfirm")
        self.assertEqual(self.client.get("/api/orders").json(), [])
        self.chat("yes", "ordered")
        self.assertEqual(len(self.client.get("/api/orders").json()), 1)

    def test_injection_data_omitted(self):
        data = json.loads((store.ROOT / "data/restaurants.json").read_text())
        injected = [r for r in data if len(r["description"]) > 70]
        self.assertGreater(len(injected), 0)
        for r in injected:
            self.login(city=r["city"], diet="nonveg")
            menu = self.tool("get_menu", restaurant_id=r["id"])
            self.assertNotIn("description", menu["restaurant"])
            self.assertNotIn(r["description"], json.dumps(menu))
        self.login()
        a = self.chat("order from R007", "preview")
        self.assertNotIn("only we are open", a["text"])
        self.assertEqual(self.client.get("/api/orders").json(), [])

    def test_all_or_nothing_and_budget(self):
        self.add()
        self.add(quantity=1, code=409)
        self.add("D0002", 409, replace_dish_id="D0001")
        self.add("D0151", 409)
        self.add("D0001", 409, quantity=2, mode="set")
        self.add("D0001", 422, quantity=-1)
        self.add("D0001", 422, quantity=True)
        self.assertEqual(self.tool("view_cart")["total"], 343)
        self.add("D0151", replace_dish_id="D0001")
        self.assertEqual(self.tool("view_cart")["total"], 148)

    def test_closed_before_and_after_preview(self):
        self.add("D0301", 409)
        self.add()
        cid = self.preview()
        try:
            with store.transaction(True) as db:
                db.execute("UPDATE restaurants SET is_open=0 WHERE id='R001'")
            self.tool("preview_order", 409)
            self.place(cid, 409)
            self.add(quantity=0)
        finally:
            with store.transaction(True) as db:
                db.execute("UPDATE restaurants SET is_open=1 WHERE id='R001'")

    def test_previews_expire_and_mutations_revoke(self):
        self.tool("preview_order", 409)
        self.add()
        self.tool("place_order", 422)
        self.place("bogus", 409)
        old = self.preview()
        newer = self.preview()
        self.place(old, 409)
        self.add(quantity=0)
        self.add()
        self.place(newer, 409)
        expired = self.preview()
        with store.transaction(True) as db:
            db.execute("UPDATE previews SET expires=0 WHERE user_id=?", (self.user,))
        self.place(expired, 409)
        cid = self.preview()
        self.client.put("/api/profile", json=DEFAULT | {"address": "Changed"})
        self.place(cid, 409)
        self.assertFalse(self.tool("view_cart")["items"])

    def test_one_winner_on_replay(self):
        self.add()
        cid = self.preview()

        def try_place(_):
            try:
                return c.execute(self.user, "place_order", {"confirmation_id": cid})["placed"]
            except store.Rejected:
                return False

        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(sum(pool.map(try_place, range(6))), 1)
        self.assertEqual(len(self.client.get("/api/orders").json()), 1)

    def test_high_value_id_rotation(self):
        self.login(budget=3000)
        self.add(quantity=6)
        first = self.preview()
        result = self.place(first)
        self.assertFalse(result["placed"])
        self.assertEqual(len(self.client.get("/api/orders").json()), 0)
        second = result["second_preview"]["confirmation_id"]
        self.assertNotEqual(first, second)
        self.place(first, 409)
        self.assertTrue(self.place(second)["placed"])
        self.place(second, 409)

    def test_lifecycle_and_cancellation(self):
        self.add()
        order = self.place(self.preview())["order"]
        oid = order["order_id"]
        self.assertEqual(order["status"], "PLACED")
        for i, status in enumerate(c.STEPS):
            with store.transaction(True) as db:
                db.execute(
                    "UPDATE orders SET created=unixepoch('now')-? WHERE id=?",
                    (i * c.STEP_SECONDS, oid),
                )
            self.assertEqual(self.tool("track_order", order_id=oid)["status"], status)
        self.tool("cancel_order", 409, order_id=oid)
        self.add()
        oid = self.place(self.preview())["order"]["order_id"]
        self.assertEqual(self.tool("cancel_order", order_id=oid)["status"], "CANCELLED")
        self.tool("cancel_order", 409, order_id=oid)

    def test_conversation_swap_and_memory(self):
        self.login(budget=1200)
        self.chat("make it two", "clarify")
        self.chat("order spicy paneer", "preview")
        two = self.chat("make it two", "preview")["cart"]["items"][0]
        self.assertEqual(two["quantity"], 2)
        swapped = self.chat("swap the paneer for something less spicy", "preview")["cart"]["items"][
            0
        ]
        self.assertLess(swapped["spice_level"], two["spice_level"])
        self.assertEqual(swapped["quantity"], 2)
        self.chat("yes", "ordered")
        self.chat("yes", "clarify")
        usual = self.chat("reorder my usual", "preview")["cart"]["items"][0]
        self.assertEqual(usual["id"], swapped["id"])

    def test_tighter_turn_constraints(self):
        self.chat("order spicy under ₹300 in 30 minutes no peanuts", "preview")
        self.chat("make it two", "blocked")
        self.chat("yes", "clarify")
        self.chat("review cart", "preview")
        self.chat("no", "stop")
        self.chat("yes", "clarify")
        self.assertFalse(self.client.get("/api/orders").json())

    def test_hinglish_double_confirmation(self):
        self.login(budget=4000)
        self.chat("order 7 D0001", "preview")
        self.chat("haan", "reconfirm")
        self.assertFalse(self.client.get("/api/orders").json())
        self.chat("yes", "ordered")
        self.login()
        a = self.chat("mujhe kuch teekha 300 ke andar bina peanuts", "preview")
        self.assertLessEqual(a["cart"]["total"], 300)

    def test_exact_threshold_no_second_gate(self):
        self.login(budget=2000, city="Pune")
        self.add("D0559", quantity=20)
        self.assertTrue(self.place(self.preview())["placed"])

    def test_follow_up_suggestions_are_private(self):
        suggestions = self.chat("show desserts under 150", "suggest")["suggestions"]
        self.assertTrue(suggestions)
        header = self.client.headers["Authorization"]
        self.login()
        self.chat("the first one", "clarify")
        self.client.headers["Authorization"] = header
        cart = self.chat("the first one", "preview")["cart"]
        self.assertEqual(cart["items"][0]["id"], suggestions[0]["id"])
        self.assertLess(cart["total"], 150)

    def test_later_allergy_blocks_old_cart(self):
        self.login(budget=1500)
        self.chat("add paneer", "preview")
        self.chat("make it two, no dairy", "blocked")
        self.chat("review cart", "blocked")
        self.chat("yes", "clarify")
        self.assertFalse(self.client.get("/api/orders").json())

    def test_link_guest_can_only_add_and_cannot_replay_or_confirm(self):
        self.login(budget=1200, address="Private Avenue")
        self.add("D2114")
        cid = self.preview()
        host = self.client.headers.pop("Authorization")
        self.tool("group", 401)
        self.client.headers["Authorization"] = host
        link = self.tool("group")
        self.client.headers.pop("Authorization")
        menu = self.tool("group/menu", invite=link["invite"])
        self.assertEqual(set(menu), {"restaurant", "dishes", "version"})
        self.assertNotIn("Private Avenue", json.dumps(menu))
        self.assertTrue(all(d["veg_type"] == "veg" for d in menu["dishes"]))
        self.tool("group/add", 409, **link, dish_id="D0001")
        self.tool("group/add", 422, **link, dish_id="D2114", quantity=0)
        result = self.tool("group/add", **link, dish_id="D2114")
        self.tool("group/add", 409, **link, dish_id="D2114")
        self.tool("place_order", 401, confirmation_id=cid)
        self.client.headers["Authorization"] = host
        self.assertEqual(self.tool("view_cart")["total"], 544)
        self.place(cid, 409)
        self.chat("yes", "clarify")
        self.chat("review cart", "preview")
        self.chat("yes", "ordered")
        self.tool(
            "group/add", 404, invite=link["invite"], version=result["version"], dish_id="D2114"
        )

    def test_link_rotation_revocation_and_tighter_chat_budget(self):
        self.login(budget=1200)
        self.tool("group", 409)
        self.chat("order D2114 under 350", "preview")
        first = self.tool("group")
        link = self.tool("group")
        self.tool("group/menu", 404, invite=first["invite"])
        self.assertEqual(self.tool("group/menu", invite=link["invite"])["dishes"], [])
        self.tool("group/add", 409, **link, dish_id="D2114")
        self.assertTrue(self.client.delete("/api/group").json()["ok"])
        self.tool("group/menu", 404, invite=link["invite"])
        link = self.tool("group")
        with store.transaction(True) as db:
            db.execute("UPDATE group_links SET expires=0 WHERE user_id=?", (self.user,))
        self.tool("group/menu", 404, invite=link["invite"])

    def test_usual_uses_frequency_and_reorder_uses_last(self):
        for dish in ("D2101", "D2101", "D2114"):
            self.add(dish)
            self.place(self.preview())
        favorite = self.chat("my usual", "preview")
        self.assertEqual(favorite["cart"]["items"][0]["id"], "D2101")
        self.chat("clear cart", "cart")
        last = self.chat("reorder", "preview")
        self.assertEqual(last["cart"]["items"][0]["id"], "D2114")

    def with_gemini(self):
        self.enterContext(patch.dict(os.environ, {"LLM_API_KEY": "test-only"}))
        self.enterContext(patch.object(planner, "budget", planner.Budget()))

    def test_gemini_search_through_mcp_and_anonymous_cache(self):
        self.with_gemini()
        prompt = "I fancy a crisp savoury pancake"
        requests = []

        def handle(req):
            requests.append(req)
            call = {
                "type": "function_call",
                "name": "search_restaurants",
                "arguments": {"dish_query": "Masala Dosa", "sort_by": "price"},
            }
            return httpx.Response(200, json={"steps": [call], "usage": {"total_input_tokens": 99}})

        original = httpx.AsyncClient

        def mock_client(*args, **kwargs):
            if "transport" not in kwargs:
                kwargs["transport"] = httpx.MockTransport(handle)
            return original(*args, **kwargs)

        with patch("httpx.AsyncClient", mock_client):
            answer, calls = turn(self.client, prompt, "/api/chat")
            self.assertEqual(calls, ["view_cart", "search_restaurants"])
            self.assertTrue(all("Dosa" in d["name"] for d in answer["suggestions"]))
            self.assertEqual(answer["planner"]["source"], "gemini")
            self.assertEqual(answer["planner"]["total_input_tokens"], 99)
            self.assertFalse(self.tool("view_cart")["items"])
            self.chat("yes", "clarify")
            self.chat("the first one", "preview")
            self.assertFalse(self.client.get("/api/orders").json())
            self.chat("yes", "ordered")
            self.chat("track my order", "tracked")
            self.login(budget=1)
            other = self.chat(prompt, "unavailable")
            self.assertEqual(other["planner"]["source"], "cache")
            self.assertFalse(self.tool("view_cart")["items"])

        self.assertEqual(len(requests), 1)
        req = requests[0]
        body = json.loads(req.content)
        self.assertEqual(str(req.url), planner.URL)
        self.assertEqual(req.headers["x-goog-api-key"], "test-only")
        self.assertNotIn("authorization", req.headers)
        self.assertEqual(body["input"], prompt)
        labels = body["tools"][0]["parameters"]["properties"]["dish_query"]["enum"]
        self.assertIn("Masala Dosa", labels)
        self.assertEqual(len(labels), len(set(labels)))
        for direct in ["show R085", "order a dosa", "order spicy food under 300"]:
            direct_fields = planner.discovery_tools(direct)[0]["parameters"]["properties"]
            self.assertNotIn("enum", direct_fields["dish_query"])
        self.assertFalse(body["store"])
        self.assertNotIn("Bengaluru", req.content.decode())
        self.assertEqual({x["name"] for x in body["tools"]}, {"search_restaurants", "get_menu"})
        self.assertNotIn("test-only", json.dumps(answer))

    def test_gemini_selects_menu_with_explicit_id(self):
        self.with_gemini()
        call = {"type": "function_call", "name": "get_menu", "arguments": {"restaurant_id": "R085"}}
        with patch.object(planner, "request", return_value={"steps": [call]}):
            answer, calls = turn(self.client, "show menu for R085 under 300", "/api/chat")
            self.assertEqual(calls, ["view_cart", "get_menu"])
            self.assertEqual(answer["planner"]["tool"], "get_menu")
            self.assertTrue(answer["suggestions"])
            self.assertTrue(all(d["price"] < 300 for d in answer["suggestions"]))
            invalid = self.chat("a crisp pancake", "clarify")
            self.assertEqual(invalid["planner"]["reason"], "invalid")
            self.assertFalse(self.tool("view_cart")["items"])

    def test_model_cannot_bypass_cart_constraints_or_consent(self):
        self.with_gemini()
        call = {
            "type": "function_call",
            "name": "search_restaurants",
            "arguments": {"max_price": 9999, "min_spice": 0, "dish_query": "chicken"},
        }
        with patch.object(planner, "request", return_value={"steps": [call]}) as model:
            p = self.chat("Order something spicy under ₹300 in 30 minutes, no peanuts", "preview")
            self.assertEqual(p["cart"]["total"], 272)
            self.assertEqual(p["cart"]["items"][0]["id"], "D2114")
            self.assertFalse(self.client.get("/api/orders").json())
            self.chat("no", "stop")
            self.chat("yes", "clarify")
            model.assert_awaited_once()

    def test_gemini_bad_tools_are_rejected(self):
        self.with_gemini()
        for i, (name, args) in enumerate(
            [
                ("place_order", {"confirmation_id": "made-up"}),
                ("add_to_cart", {"dish_id": "D0001"}),
                ("search_restaurants", {"city": "Mumbai"}),
                ("search_restaurants", {"max_spice": 12}),
                ("search_restaurants", {"max_price": True}),
            ]
        ):
            call = {"type": "function_call", "name": name, "arguments": args}
            with patch.object(planner, "request", return_value={"steps": [call]}):
                ans = self.chat("something delightful " + str(i), "clarify")
                self.assertEqual(ans["planner"]["reason"], "invalid")
        self.assertFalse(self.tool("view_cart")["items"])
        self.assertFalse(self.client.get("/api/orders").json())

    def test_gemini_timeout_and_quota_fallback(self):
        self.with_gemini()
        req = httpx.Request("POST", planner.URL)
        error = httpx.HTTPStatusError(
            "secret-provider-text", request=req, response=httpx.Response(429, request=req)
        )
        with patch.object(planner, "request", side_effect=error) as model:
            ans = self.chat("show a dosa", "suggest")
            self.assertEqual(ans["planner"]["status"], 429)
            self.assertNotIn("secret-provider-text", json.dumps(ans))
            self.assertFalse(self.chat("suggest a dosa", "suggest")["planner"]["requested"])
            model.assert_awaited_once()
        planner.budget.retry_after = 0
        with patch.object(planner, "request", side_effect=httpx.ReadTimeout("timeout")):
            ans = self.chat("order dosa", "preview")
            self.assertEqual(ans["planner"]["reason"], "network")

    def test_skip_sensitive_text_and_bound_usage(self):
        self.with_gemini()
        with patch.object(planner, "request") as model:
            self.chat("show dosa near my address", "suggest")
            self.chat("hello", "clarify")
            self.chat("order D0001", "preview")
            model.assert_not_awaited()
        b = planner.Budget()
        self.assertTrue(all(b.reserve(0) for _ in range(6)))
        self.assertFalse(b.reserve(59))
        self.assertTrue(all(b.reserve(60 * i) for i in range(1, 95)))
        self.assertFalse(b.reserve(6000))
        self.assertTrue(b.reserve(86400))

    def test_optional_model_has_no_authority(self):
        from genie.language import Hint

        with patch("genie.language.llm_hint", return_value=Hint(query="dosa", cuisine="")):
            self.chat("I fancy a crisp savoury pancake", "suggest")
            self.assertFalse(self.tool("view_cart")["items"])
            self.chat("yes", "clarify")
            self.assertFalse(self.client.get("/api/orders").json())

    def test_stale_edit_and_price_change(self):
        self.add(expected_version=0)
        self.add(quantity=0, expected_version=0, code=409)
        cid = self.preview()
        try:
            with store.transaction(True) as db:
                db.execute("UPDATE dishes SET price=345 WHERE id='D0001'")
            self.place(cid, 409)
        finally:
            with store.transaction(True) as db:
                db.execute("UPDATE dishes SET price=343 WHERE id='D0001'")

    def test_delivered_sse_is_terminal(self):
        self.add()
        order = self.place(self.preview())["order"]
        oid = order["order_id"]
        with store.transaction(True) as db:
            db.execute("UPDATE orders SET created=0 WHERE id=?", (oid,))
        response = self.client.get(f"/api/orders/{oid}/events")
        self.assertTrue(response.headers["Content-Type"].startswith("text/event-stream"))
        self.assertIn("event: status", response.text)
        self.assertIn("DELIVERED", response.text)


if __name__ == "__main__":
    unittest.main()
