"""Parse ordering constraints. Optional local model can propose search terms only."""

import json
import os
import re
from pathlib import Path

import httpx
from pydantic import Field

from .models import ALIASES, ALLERGENS, Model

WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "ten": 10,
    "ek": 1,
    "do": 2,
    "teen": 3,
}
# Learn the keyword vocabulary from menu titles. Require out-of-catalogue
# dishes such as pizza to match as well, so "spicy pizza" never means any spicy food.
DISH_NAMES = sorted(
    {
        dish["name"].split(" (")[0]
        for dish in json.loads(
            (Path(__file__).resolve().parents[1] / "data/dishes.json").read_text()
        )
    }
)
FOOD = {word for name in DISH_NAMES for word in re.findall("[a-z]+", name.lower())} - {"veg"}
FOOD.update(
    [
        "pizza",
        "burger",
        "pasta",
        "sandwich",
        "sushi",
        "tacos",
        "naan",
        "roti",
        "ice",
        "cream",
        "momos",
    ]
)
CUISINES = {
    "south indian": "South Indian",
    "north indian": "North Indian",
    "street food": "Street Food",
    "chinese": "Chinese",
    "dessert": "Desserts",
    "sweet dish": "Desserts",
    "meetha": "Desserts",
    "healthy": "Healthy",
    "seafood": "Seafood",
}
NAMES = {
    "biryanis": "biryani",
    "biriyani": "biryani",
    "dosas": "dosa",
    "idlis": "idli",
    "prawns": "prawn",
    "shrimp": "prawn",
    "anday": "egg",
    "anda": "egg",
    "desserts": "dessert",
    "chili": "chilli",
    "chole": "chole",
    "sweets": "dessert",
    "biryaniyan": "biryani",
}
ALLERGY_WORDS = sorted(
    {*ALIASES, *ALLERGENS, "nuts", "nut", "tree nuts", "tree nut"}, key=len, reverse=True
)
LABEL = "|".join(re.escape(x) for x in ALLERGY_WORDS)
NEGATIVE = rf"(?:\b(?:no|without|avoid|except|exclude|allergic to|allergy to|bina|skip|free of)\s+)((?:{LABEL})(?:(?:\s*,\s*|\s+(?:and|or|aur)\s+)(?:{LABEL}))*)\b"
FREE = rf"\b({LABEL})[ -](?:free|allergy|nahi|mat)\b"


class Hint(Model):
    query: str = Field(max_length=55, pattern=r"^[a-zA-Z ]*$")
    cuisine: str = Field(max_length=30, pattern=r"^[a-zA-Z ]*$")


async def llm_hint(text):
    """No tools, account data, descriptions or confirmation capabilities go to the model."""
    model = os.getenv("OLLAMA_MODEL")
    if not model:
        return None
    try:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as http:
            reply = await http.post(
                os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/") + "/api/chat",
                json={
                    "model": model,
                    "stream": False,
                    "format": Hint.model_json_schema(),
                    "options": {"temperature": 0},
                    "messages": [
                        {
                            "role": "system",
                            "content": "Translate this food request into a short Indian menu search in English. Only include dish keywords in query and cuisine in cuisine. Return empty strings if ambiguous or unrelated.",
                        },
                        {"role": "user", "content": text},
                    ],
                },
            )
            return Hint.model_validate_json(reply.raise_for_status().json()["message"]["content"])
    except (ValueError, httpx.HTTPError, KeyError, TypeError):
        return None


def quantity(t):
    num = r"(\d{1,3}|one|two|three|four|five|six|ten|ek|do|teen)"
    patterns = [
        r"(?:make (?:it|that|them)|change (?:it )?to|quantity|for|serves?|x)\s*" + num + r"\b",
        r"^(?:(?:please|add|order|get|me|mujhe|send|i want|i need|want)\s+)*"
        + num
        + r"\s+(?!min|rupee|rs|ke |se |baje|rating|star)[a-z]",
    ]
    for pattern in patterns:
        match = re.search(pattern, t)
        if match and not (match[1] == "do" and re.match(r"do (?:you|we|i|they)\b", t)):
            return WORDS.get(match[1], int(match[1]) if match[1].isdigit() else None)
    if re.search(r"\bdouble it\b", t):
        return 2
    return None


def parse(t):
    from .models import normalize

    q = {}
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)
    avoid = []

    def collect(match):
        avoid.extend(re.findall(rf"\b({LABEL})\b", match[1]))
        return " "

    t = re.sub(NEGATIVE, collect, t)
    t = re.sub(FREE, collect, t)
    if avoid:
        q["exclude_allergens"] = normalize(avoid)
    if re.search(
        r"\b(vegan|halal|kosher|sesame|mustard|celery|allerg\w*|intoleran\w*|[a-z]+[ -]free)\b", t
    ):
        q["unsupported"] = True
    if re.search(r"\b(?:no|without|avoid|bina|excluding)\s+(?!meat\b|spice\b|chilli\b)[a-z]", t):
        q["unsupported"] = True
    if re.search(r"\b(?:no spice|no chilli)\b", t):
        q["max_spice"] = 0
        t = re.sub(r"\bno (?:spice|chilli)\b", "", t)
    if re.search(r"\bjain\b", t):
        q["diet"] = "jain"
    elif re.search(r"\beggetarian\b", t):
        q["diet"] = "eggetarian"
    elif not re.search(r"\bnon[ -]?veg", t) and re.search(
        r"\b(veg|vegetarian|shakahari|no meat)\b", t
    ):
        q["diet"] = "veg"
    if re.search(r"\b(not spicy|low spice|less spicy|mild|light|kam teekha|kam tikha)\b", t):
        q["max_spice"] = 2
    elif re.search(r"\b(spicy|hot|teekha|teekhi|tikha|tikhi|masaledar|spiciest)\b", t):
        q["min_spice"] = 4
    time_limit = re.search(r"\b(\d+)\s*(?:min(?:ute)?s?|mins|m)\b", t)
    if time_limit:
        q["max_eta_minutes"] = int(time_limit[1])
        t = t[: time_limit.start()] + " " + t[time_limit.end() :]
    price = re.search(
        r"(under|below|up to|upto|less than|at most|within|budget(?: of)?|maximum|max|cheaper than|₹|rs\.?)\s*(?:₹|rs\.?)?\s*(\d+)",
        t,
    )
    if price:
        q["max_total"] = int(price[2]) - int(
            price[1] in ("under", "below", "less than", "cheaper than")
        )
    else:
        price = re.search(r"(\d+)\s*(?:rupees|rs\b|rupaye|ke andar|se kam)", t)
        if price:
            q["max_total"] = int(price[1]) - int("se kam" in price[0])
    rating = re.search(
        r"(?:rated|rating|stars?)\s*(?:above|at least|over|of)?\s*([0-5](?:\.\d+)?)", t
    )
    if rating:
        q["min_rating"] = float(rating[1])
    if re.search(r"fastest|asap|quick|jaldi", t):
        q["sort_by"] = "eta"
    if re.search(r"cheapest|sasta|affordable", t):
        q["sort_by"] = "price"
    if "spiciest" in t:
        q["sort_by"] = "spice"
    terms = [NAMES.get(x, x) for x in re.findall("[a-z]+", t)]
    phrase = " ".join(terms)
    for key, cuisine in CUISINES.items():
        if re.search(r"\b" + key + r"\b", phrase):
            q["cuisine"] = cuisine
            break
    target = re.search(r"\b(?:from|at)\s+([a-z]+(?:\s+[a-z]+){0,3}\s+\d{1,3})\b", t)
    rid = re.search(r"\br\d{3}\b", t)
    did = re.search(r"\bd\d{4}\b", t)
    if re.search(r"\b(lunch|dinner|breakfast|meal)\b", t):
        q["meal_only"] = True
    if rid:
        q["restaurant_id"] = rid[0].upper()
    if target:
        q["query"] = target[1]
        terms = [
            NAMES.get(x, x) for x in re.findall("[a-z]+", t[: target.start()] + t[target.end() :])
        ]
    if did:
        q["query"] = did[0].upper()
    else:
        food = " ".join(dict.fromkeys(x for x in terms if x in FOOD))
        if food:
            q["dish_query"] = food
    return q
