"""The single authority on catalogue visibility, basket invariants and checkout."""

import json
import os
import secrets
import time
from datetime import UTC, datetime
from math import asin, ceil, cos, radians, sin, sqrt

from . import models as m
from .store import Rejected, digest, invalidate, profile, transaction

STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
STEP_SECONDS = max(1, int(os.getenv("ORDER_STEP_SECONDS", "30")))
PREVIEW_SECONDS = max(1, int(os.getenv("PREVIEW_SECONDS", "300")))


def iso(ts):
    return datetime.fromtimestamp(ts, UTC).isoformat()


def restaurant(row, p):
    r = dict(row)
    lat, lng = (p.lat, p.lng) if p.lat is not None else m.CENTRES[p.city]
    a, b = radians(lat), radians(r.pop("lat"))
    delta = radians(lng - r.pop("lng"))
    h = sin((b - a) / 2) ** 2 + cos(a) * cos(b) * sin(delta / 2) ** 2
    km = 12742 * asin(sqrt(min(1, h)))
    return m.Restaurant(**r, distance_km=round(km, 2), travel_minutes=ceil(km * 60 / 25))


def dish(row, r):
    d = dict(row)
    d["allergens"] = json.loads(d["allergens"])
    return m.Dish(**d, eta_minutes=d["prep_minutes"] + r.travel_minutes)


def conflict(d, p, diet=None, avoid=()):
    if set(d.allergens).intersection((*p.allergens, *avoid)):
        return "Allergen conflict"
    for rule in (p.diet, diet):
        if rule and (d.veg_type not in m.DIETS[rule] or (rule == "jain" and not d.jain_friendly)):
            return "Diet conflict"
    return None


def sort_key(d, sort_by):
    return (
        {"price": d.price, "eta": d.eta_minutes, "rating": -d.rating, "spice": -d.spice_level}[
            sort_by
        ],
        -d.rating,
        d.price,
        d.eta_minutes,
        d.id,
    )


def menu_rows(db, r, q):
    """Match dish words on one listing before checking guest-specific constraints."""
    terms = set(q.dish_query.lower().split())
    rows = db.execute("SELECT * FROM dishes WHERE restaurant_id=?", (r.id,))
    return [row for row in rows if not terms or terms.issubset(row["name"].lower().split())]


def filter_menu(rows, p, r, q):
    if r.rating < q.min_rating or (q.meal_only and r.cuisine == "Desserts"):
        return []
    matches = []
    for row in rows:
        d = dish(row, r)
        if conflict(d, p, q.diet, q.exclude_allergens) or (q.veg and d.veg_type != "veg"):
            continue
        if not q.min_price <= d.price <= min(p.budget, q.max_price or p.budget):
            continue
        if d.rating < q.min_dish_rating or not q.min_spice <= d.spice_level <= q.max_spice:
            continue
        if q.max_eta_minutes is not None and d.eta_minutes > q.max_eta_minutes:
            continue
        fields = (d.id, r.id, r.name, r.cuisine, d.name)
        if any(
            all(t in field.lower().split() for t in q.query.lower().split()) for field in fields
        ):
            matches.append(d)
    return sorted(matches, key=lambda d: sort_key(d, q.sort_by))


def find_restaurant(db, p, rid):
    row = db.execute("SELECT * FROM restaurants WHERE city=? AND id=?", (p.city, rid)).fetchone()
    if not row:
        raise Rejected("Restaurant unavailable in your city.", 404)
    return restaurant(row, p)


def search_restaurants(db, user, p, q):
    """Search your city for matching dishes. Filters apply together to each dish. Profile diet, allergens and budget always apply. ETA is the fastest match."""
    if q.city and m.Profile.city_name(q.city) != p.city:
        raise Rejected("Select your profile city.")
    results = []
    has_restaurant = has_listing = False
    for row in db.execute("SELECT * FROM restaurants WHERE city=?", (p.city,)):
        r = restaurant(row, p)
        if q.restaurant_id and q.restaurant_id != r.id:
            continue
        if (q.open_only and not r.is_open) or q.cuisine.lower() not in r.cuisine.lower():
            continue
        has_restaurant = True
        rows = menu_rows(db, r, q)
        if not rows:
            continue
        has_listing = True
        dishes = filter_menu(rows, p, r, q)
        if dishes:
            results.append(
                m.Match(
                    **r.model_dump(),
                    min_price=min(x.price for x in dishes),
                    eta_minutes=min(x.eta_minutes for x in dishes),
                    matching_dishes=len(dishes),
                    top_dish=dishes[0],
                )
            )

    def rank(r):
        return (
            {
                "eta": r.eta_minutes,
                "price": r.min_price,
                "rating": -r.rating,
                "spice": -r.top_dish.spice_level,
            }[q.sort_by],
            sort_key(r.top_dish, q.sort_by),
        )

    # A search narrowed to one restaurant cannot prove city-wide absence.
    missing = None
    if q.open_only and not q.restaurant_id and not q.query:
        if q.cuisine and not has_restaurant:
            missing = "cuisine"
        elif q.dish_query and not q.cuisine and not has_listing:
            missing = "dish"
    return m.Results(
        restaurants=sorted(results, key=rank)[: q.limit],
        city=p.city,
        budget=p.budget,
        missing_listing=missing,
    )


def get_menu(db, user, p, q):
    """Get eligible dishes for a restaurant (R001 etc). Closed menus are read-only. Returns preparation, ETA, allergen and diet labels."""
    r = find_restaurant(db, p, q.restaurant_id)
    return m.MenuResult(restaurant=r, dishes=filter_menu(menu_rows(db, r, q), p, r, q))


def basket(db, user, p, diet=None, avoid=(), cap=None):
    version = db.execute("SELECT version FROM users WHERE id=?", (user,)).fetchone()[0]
    r = None
    items = []
    for row in db.execute(
        "SELECT d.*, c.quantity FROM dishes d JOIN cart c ON d.id=c.dish_id WHERE user_id=? ORDER BY c.rowid",
        (user,),
    ):
        if not r:
            r = find_restaurant(db, p, row["restaurant_id"])
        if r.id != row["restaurant_id"]:
            raise Rejected(
                "Choose one restaurant per cart. Remove the other items or swap the only line."
            )
        data = dict(row)
        qty = data.pop("quantity")
        d = dish(data, r)
        error = conflict(d, p, diet, avoid)
        if error:
            raise Rejected(error + ". This dish cannot be ordered.")
        items.append(m.Line(**d.model_dump(), quantity=qty, subtotal=qty * d.price))
    total = sum(x.subtotal for x in items)
    if total > min(cap or p.budget, p.budget):
        raise Rejected(
            f"The total of ₹{total} exceeds your ₹{min(cap or p.budget, p.budget)} budget."
        )
    return m.Cart(
        version=version,
        restaurant=r,
        items=items,
        total=total,
        budget=p.budget,
        eta_minutes=max((x.eta_minutes for x in items), default=0),
    )


def view_cart(db, user, p, q):
    """Read the current cart, version, total, restaurant and ETA. No side effects."""
    return basket(db, user, p)


def add_to_cart(db, user, p, q):
    """Add a dish (D0001 etc), set quantity, remove with zero, or replace an old dish in one transaction. Invalid edits leave the cart unchanged."""
    if (
        q.expected_version is not None
        and q.expected_version
        != db.execute("SELECT version FROM users WHERE id=?", (user,)).fetchone()[0]
    ):
        raise Rejected("Cart changed. Review it and try again.")
    if q.replace_dish_id:
        if not q.quantity:
            raise Rejected("Choose a positive replacement quantity.")
        if not db.execute(
            "DELETE FROM cart WHERE user_id=? AND dish_id=?", (user, q.replace_dish_id)
        ).rowcount:
            raise Rejected("Item to swap was not in the cart.")
    if not q.quantity:
        if not db.execute(
            "DELETE FROM cart WHERE user_id=? AND dish_id=?", (user, q.dish_id)
        ).rowcount:
            raise Rejected("Item not in cart.")
    else:
        row = db.execute("SELECT * FROM dishes WHERE id=?", (q.dish_id,)).fetchone()
        if not row:
            raise Rejected("Unknown dish.", 404)
        if q.restaurant_id and q.restaurant_id != row["restaurant_id"]:
            raise Rejected("Dish and restaurant do not match.")
        r = find_restaurant(db, p, row["restaurant_id"])
        if not r.is_open:
            raise Rejected("Restaurant closed.")
        current = db.execute(
            "SELECT quantity FROM cart WHERE user_id=? AND dish_id=?", (user, q.dish_id)
        ).fetchone()
        n = q.quantity
        if current and q.mode == "add" and not q.replace_dish_id:
            n += current[0]
        if n > 50:
            raise Rejected("Maximum 50 per line.")
        db.execute(
            "INSERT INTO cart VALUES(?,?,?) ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=excluded.quantity",
            (user, q.dish_id, n),
        )
    invalidate(db, user)
    return basket(db, user, p, q.diet, q.exclude_allergens, q.max_total)


def snapshot(cart, p):
    if not cart.items:
        raise Rejected("Your cart is empty.")
    if not cart.restaurant.is_open:
        raise Rejected("Restaurant closed.")
    return dict(**cart.model_dump(), address=p.address, city=p.city)


def issue(db, user, data, second=False):
    raw = secrets.token_urlsafe(32)
    expiry = time.time() + PREVIEW_SECONDS
    db.execute(
        "INSERT OR REPLACE INTO previews VALUES(?,?,?,?,?)",
        (user, digest(raw), json.dumps(data, sort_keys=True), expiry, second),
    )
    return m.Preview(
        **data,
        confirmation_id=raw,
        expires_at=iso(expiry),
        requires_second_confirmation=data["total"] > 2000 and not second,
    )


def preview_order(db, user, p, q):
    """Show the cart, delivery address, ETA and total. Replaces any prior ID. Ask the user before calling place_order."""
    return issue(
        db, user, snapshot(basket(db, user, p, q.diet, q.exclude_allergens, q.max_total), p)
    )


def place_order(db, user, p, q):
    """Use a fresh preview ID only after the user's yes. Above ₹2000 first return a second preview. Show it and ask again before submitting its new ID."""
    row = db.execute(
        "SELECT * FROM previews WHERE user_id=? AND digest=?", (user, digest(q.confirmation_id))
    ).fetchone()
    if not row or row["expires"] <= time.time():
        raise Rejected("Missing, invalid or expired confirmation. Preview again.")
    data = snapshot(basket(db, user, p), p)
    if json.loads(row["snapshot"]) != data:
        raise Rejected("Cart changed. Preview again.")
    db.execute("DELETE FROM previews WHERE user_id=?", (user,))
    if data["total"] > 2000 and not row["second"]:
        return m.Checkout(
            placed=False,
            second_preview=issue(db, user, data, True),
            message="Total above ₹2,000. Ask for a second explicit yes.",
        )
    oid = "T" + secrets.token_hex(8)
    db.execute(
        "INSERT INTO orders(id,user_id,created,snapshot) VALUES(?,?,?,?)",
        (oid, user, time.time(), row["snapshot"]),
    )
    db.execute("DELETE FROM cart WHERE user_id=?", (user,))
    invalidate(db, user)
    return m.Checkout(
        placed=True, order=track_order(db, user, p, m.Lookup(order_id=oid)), message="Order placed."
    )


def order_from(row):
    step = max(0, int((time.time() - row["created"]) / STEP_SECONDS))
    status = "CANCELLED" if row["cancelled"] else STEPS[min(step, len(STEPS) - 1)]
    return m.Order(
        **json.loads(row["snapshot"]),
        order_id=row["id"],
        placed_at=iso(row["created"]),
        status=status,
    )


def track_order(db, user, p, q):
    """Track one of your orders by order_id."""
    row = db.execute("SELECT * FROM orders WHERE id=? AND user_id=?", (q.order_id, user)).fetchone()
    if not row:
        raise Rejected("Order not found.", 404)
    return order_from(row)


def cancel_order(db, user, p, q):
    """Cancel your order while PLACED or ACCEPTED."""
    order = track_order(db, user, p, q)
    if order.status not in ("PLACED", "ACCEPTED"):
        raise Rejected("Cancellation unavailable at this stage.")
    db.execute("UPDATE orders SET cancelled=1 WHERE id=? AND user_id=?", (q.order_id, user))
    return track_order(db, user, p, q)


# Input, output, handler, requires write lock
COMMANDS = {
    fn.__name__: (req, res, fn, write)
    for req, res, fn, write in [
        (m.Search, m.Results, search_restaurants, False),
        (m.Menu, m.MenuResult, get_menu, False),
        (m.Edit, m.Cart, add_to_cart, True),
        (m.Empty, m.Cart, view_cart, False),
        (m.Review, m.Preview, preview_order, True),
        (m.Confirm, m.Checkout, place_order, True),
        (m.Lookup, m.Order, track_order, False),
        (m.Lookup, m.Order, cancel_order, True),
    ]
}


def execute(user, name, payload):
    req, res, fn, write = COMMANDS[name]
    parsed = req.model_validate(payload)
    with transaction(write) as db:
        return res.model_validate(fn(db, user, profile(db, user), parsed)).model_dump(mode="json")


def orders(user):
    with transaction() as db:
        return [
            order_from(row)
            for row in db.execute(
                "SELECT * FROM orders WHERE user_id=? ORDER BY created DESC LIMIT 25", (user,)
            )
        ]
