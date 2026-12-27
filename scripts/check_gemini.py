"""Verify one real Gemini tool selection on a running server, with no checkout."""

import sys

import httpx

from .evaluate import turn


def main(url):
    with httpx.Client(base_url=url.rstrip("/") + "/api/", timeout=60) as http:
        profile = {"city": "Bengaluru", "diet": "veg", "budget": 500, "allergens": ["peanut"]}
        token = http.post("eval/token", json=profile).raise_for_status().json()["token"]
        http.headers["Authorization"] = "Bearer " + token
        try:
            answer, calls = turn(http, "Please show the menu for R085")
            plan = answer.get("planner", {})
            if plan.get("source") != "gemini":
                cause = plan.get("reason", plan.get("source", "no hosted planner"))
                raise SystemExit(
                    f"Live Gemini call not verified ({cause}). A cached plan lasts 10 min."
                )
            if plan.get("tool") != "get_menu" or calls != ["view_cart", "get_menu"]:
                raise SystemExit(f"Unexpected tool sequence {calls}")
            dishes = answer.get("suggestions")
            if not dishes or not all(
                d["restaurant_id"] == "R085"
                and d["veg_type"] == "veg"
                and "peanut" not in d["allergens"]
                and d["price"] <= 500
                for d in dishes
            ):
                raise SystemExit("Incorrect or unavailable suggestions")
            if http.post("view_cart", json={}).raise_for_status().json()["items"]:
                raise SystemExit("A search changed the cart")
            print("Live Gemini → get_menu → verified suggestions, cart unchanged")
        finally:
            http.post("logout", json={}).raise_for_status()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000")
