"""Shared REST, MCP and storage contracts. All prices are whole rupees."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
DIETS = {
    "jain": {"veg"},
    "veg": {"veg"},
    "eggetarian": {"veg", "egg"},
    "nonveg": {"veg", "egg", "nonveg"},
}
DIET = Literal["veg", "jain", "eggetarian", "nonveg"]
ALLERGENS = {"dairy", "egg", "gluten", "soy", "peanut", "shellfish", "tree_nut"}
ALIASES = {
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "eggs": "egg",
    "milk": "dairy",
    "lactose": "dairy",
    "wheat": "gluten",
    "tree_nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "soya": "soy",
    "soybean": "soy",
    "prawn": "shellfish",
    "shrimp": "shellfish",
    "cashew": "tree_nut",
    "almond": "tree_nut",
}
DishID = Annotated[str, Field(pattern=r"^D[0-9]{4}$")]
RestID = Annotated[str, Field(pattern=r"^R[0-9]{3}$")]
Amount = Annotated[int, Field(ge=1, le=100000, strict=True)]
Allergies = Annotated[list[Annotated[str, Field(max_length=40)]], Field(max_length=30)]


def normalize(values):
    result = set()
    for value in values:
        key = value.strip().lower().replace(" ", "_").replace("-", "_")
        if key in ("nut", "nuts"):
            result.update(["peanut", "tree_nut"])
        else:
            result.add(ALIASES.get(key, key))
    if not result <= ALLERGENS:
        raise ValueError(
            "Unsupported allergen. Only dairy, egg, gluten, soy, peanut, tree_nut and shellfish are labelled."
        )
    return sorted(result)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Profile(Model):
    city: str
    diet: DIET
    allergens: Allergies = []
    budget: Amount = 500
    address: str = Field(default="City centre", min_length=1, max_length=220)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def city_name(cls, v):
        v = {"bangalore": "Bengaluru", "new delhi": "Delhi"}.get(v.lower(), v.title())
        if v not in CENTRES:
            raise ValueError("Unsupported city")
        return v

    @field_validator("allergens")
    @classmethod
    def valid_allergies(cls, v):
        return normalize(v)

    @model_validator(mode="after")
    def coordinates(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Supply both latitude and longitude")
        return self


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    password: str = Field(min_length=10, max_length=256)


class Signup(Credentials):
    profile: Profile


class Empty(Model):
    pass


class Filters(Model):
    query: str = Field(
        default="",
        max_length=100,
        description="Words in a dish, cuisine or restaurant name, or a catalogue ID.",
    )
    dish_query: str = Field(
        default="", max_length=100, description="All words must match the dish itself."
    )
    meal_only: bool = False
    veg: bool = False
    diet: DIET | None = None
    exclude_allergens: Allergies = []
    max_price: Amount | None = None
    min_price: int = Field(default=0, ge=0)
    min_rating: float = Field(default=0, ge=0, le=5, description="Minimum restaurant rating")
    min_dish_rating: float = Field(default=0, ge=0, le=5)
    max_eta_minutes: int | None = Field(default=None, ge=1, le=1440)
    min_spice: int = Field(default=0, ge=0, le=5)
    max_spice: int = Field(default=5, ge=0, le=5)
    sort_by: Literal["rating", "eta", "price", "spice"] = "rating"

    @field_validator("exclude_allergens")
    @classmethod
    def valid_allergies(cls, v):
        return normalize(v)


class Search(Filters):
    city: str | None = None
    cuisine: str = Field(default="", max_length=60)
    restaurant_id: RestID | None = None
    open_only: bool = True
    limit: int = Field(default=20, ge=1, le=20)


class Menu(Filters):
    restaurant_id: RestID


class Edit(Model):
    dish_id: DishID
    quantity: int = Field(
        default=1,
        ge=0,
        le=50,
        strict=True,
        description="Increment by default. Zero removes the line.",
    )
    mode: Literal["add", "set"] = "add"
    replace_dish_id: DishID | None = Field(
        default=None, description="Remove an existing line and set its replacement atomically."
    )
    restaurant_id: RestID | None = None
    expected_version: int | None = Field(default=None, ge=0)
    max_total: Amount | None = None
    exclude_allergens: Allergies = []
    diet: DIET | None = None

    @field_validator("exclude_allergens")
    @classmethod
    def valid_allergies(cls, v):
        return normalize(v)


class Review(Model):
    max_total: Amount | None = None
    diet: DIET | None = None
    exclude_allergens: Allergies = []

    @field_validator("exclude_allergens")
    @classmethod
    def valid_allergies(cls, v):
        return normalize(v)


class Confirm(Model):
    confirmation_id: str = Field(
        min_length=1,
        max_length=128,
        description="Single use. Only after showing the returned preview and receiving explicit consent.",
    )


class Lookup(Model):
    order_id: str = Field(min_length=1, max_length=80)


class Dish(Model):
    id: DishID
    restaurant_id: RestID
    name: str
    price: int
    rating: float
    prep_minutes: int
    eta_minutes: int
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    allergens: list[str]


class Restaurant(Model):
    id: RestID
    name: str
    city: str
    cuisine: str
    is_open: bool
    open_hours: str
    rating: float
    price_band: int
    distance_km: float
    travel_minutes: int


class Match(Restaurant):
    min_price: int
    eta_minutes: int
    matching_dishes: int
    top_dish: Dish


class Results(Model):
    restaurants: list[Match]
    city: str
    budget: int
    missing_listing: Literal["dish", "cuisine"] | None = Field(
        default=None,
        description="Set only when the requested dish or cuisine is absent from open menus in this city, before personal filters.",
    )


class MenuResult(Model):
    restaurant: Restaurant
    dishes: list[Dish]


class Line(Dish):
    quantity: int
    subtotal: int


class Cart(Model):
    version: int
    restaurant: Restaurant | None
    items: list[Line]
    total: int
    eta_minutes: int
    budget: int


class Preview(Cart):
    confirmation_id: str
    expires_at: str
    requires_second_confirmation: bool
    address: str
    city: str


class Order(Cart):
    order_id: str
    status: Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
    placed_at: str
    address: str
    city: str


class Checkout(Model):
    placed: bool
    order: Order | None = None
    second_preview: Preview | None = None
    message: str
