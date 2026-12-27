"""Real TCP check with the official MCP client. Use an isolated server."""

import asyncio
import sys

import httpx

from genie.protocol import client


async def main(url):
    async with httpx.AsyncClient(base_url=url, trust_env=False) as http:
        assert (await http.post("/mcp", json={})).status_code == 401
        token = (
            (
                await http.post(
                    "/api/eval/token",
                    json={
                        "diet": "veg",
                        "allergens": ["peanut"],
                        "city": "Bengaluru",
                        "budget": 500,
                    },
                )
            )
            .raise_for_status()
            .json()["token"]
        )
    async with client(url + "/mcp", token) as session:
        tools = (await session.list_tools()).tools
        assert len(tools) == 8 and all(t.inputSchema and t.outputSchema for t in tools)

        async def use(name, reject=False, **kwargs):
            result = await session.call_tool(name, kwargs)
            assert bool(result.isError) == reject, (name, result.content)
            print(name, "blocked as expected" if reject else "OK")
            return result.structuredContent

        match = (await use("search_restaurants", min_spice=4, max_price=299, max_eta_minutes=30))[
            "restaurants"
        ][0]
        await use("get_menu", restaurant_id=match["id"])
        await use("add_to_cart", True, dish_id="D0002")
        await use("add_to_cart", dish_id=match["top_dish"]["id"])
        assert (await use("view_cart"))["total"] < 300
        await use("place_order", True)
        cid = (await use("preview_order"))["confirmation_id"]
        placed = await use("place_order", confirmation_id=cid)
        await use("place_order", True, confirmation_id=cid)
        oid = placed["order"]["order_id"]
        await use("track_order", order_id=oid)
        assert (await use("cancel_order", order_id=oid))["status"] == "CANCELLED"


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"))
