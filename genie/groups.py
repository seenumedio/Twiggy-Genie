"""Short-lived, add-only invitations. The owner alone can review and confirm."""

import json
import secrets
import time

from pydantic import Field

from . import commerce, store
from . import models as m


class Invitation(m.Model):
    invite: str = Field(pattern=r"^[\w-]{43}$")


class Addition(Invitation):
    dish_id: m.DishID
    version: int = Field(ge=0, strict=True)


def share(user):
    with store.transaction(True) as db:
        cart = commerce.basket(db, user, store.profile(db, user))
        if not cart.items or not cart.restaurant.is_open:
            raise store.Rejected("Start a cart at an open restaurant first.")
        invite = secrets.token_urlsafe(32)
        db.execute(
            "INSERT OR REPLACE INTO group_links VALUES(?,?,?,?)",
            (user, store.digest(invite), cart.version, time.time() + 900),
        )
        return {"invite": invite, "version": cart.version}


def close(user):
    with store.transaction(True) as db:
        db.execute("DELETE FROM group_links WHERE user_id=?", (user,))
    return {"ok": True}


def visit(body: Invitation):
    adding = isinstance(body, Addition)
    with store.transaction(adding) as db:
        link = db.execute(
            """SELECT u.id, u.chat, u.version FROM group_links g JOIN users u ON u.id=g.user_id
               WHERE g.digest=? AND g.expires>? AND g.version=u.version""",
            (store.digest(body.invite), time.time()),
        ).fetchone()
        if not link:
            raise store.Rejected("This link is no longer active. Ask the host for a new one.", 404)
        user = link["id"]
        p = store.profile(db, user)
        constraints = json.loads(link["chat"]).get("constraints", {})
        cart = commerce.basket(
            db,
            user,
            p,
            diet=constraints.get("diet"),
            avoid=constraints.get("exclude_allergens", []),
            cap=constraints.get("max_total"),
        )
        if not cart.restaurant or not cart.restaurant.is_open:
            raise store.Rejected("This restaurant is unavailable.")
        if adding:
            edit = m.Edit(
                dish_id=body.dish_id,
                restaurant_id=cart.restaurant.id,
                expected_version=body.version,
                **constraints,
            )
            cart = commerce.add_to_cart(db, user, p, edit)
            # The edit revoked any preview. Preserve only stricter cart rules.
            db.execute(
                "UPDATE users SET chat=? WHERE id=?",
                (json.dumps({"constraints": constraints}), user),
            )
            db.execute("UPDATE group_links SET version=? WHERE user_id=?", (cart.version, user))
        remaining = min(p.budget, constraints.get("max_total", p.budget)) - cart.total
        dishes = []
        if remaining > 0:
            query = m.Menu(
                restaurant_id=cart.restaurant.id,
                max_price=remaining,
                diet=constraints.get("diet"),
                exclude_allergens=constraints.get("exclude_allergens", []),
            )
            dishes = commerce.get_menu(db, user, p, query).dishes
        # No profile, coordinates, address, items already in the cart or checkout token.
        return {
            "restaurant": cart.restaurant.name,
            "version": cart.version,
            "dishes": [
                d.model_dump(include={"id", "name", "price", "allergens", "veg_type"})
                for d in dishes
            ],
        }
