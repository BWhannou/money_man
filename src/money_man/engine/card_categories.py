"""Default categories for the card's discretionary spending, and the card issuer's merchant
type (the statement's "bank category", e.g. ``EATING PLACES, RESTAURANTS``) each falls into.

The first category whose keywords appear in the merchant type wins, so the order matters
(``SPORTING GOODS STORES`` is leisure, not shopping). A merchant type no keyword matches is
"Other". Fixed costs (rent, insurance, phone) are not card categories: they are entered on
the Cash flow screen.
"""

import re

OTHER = "Other"

# The types given to Revolut's rows, which have no merchant type.
CASH_WITHDRAWAL = "Cash withdrawal"
REVOLUT_PLAN = "Revolut plan"
REVOLUT_FEE = "Revolut fee"
REVOLUT_TRANSFER = "Revolut transfer"  # to or from someone: never sorted by itself

DEFAULT_CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Moto and car",
        ("MOTORCYCLE", "MOTOR VEHICLE", "SERVICE STATION", "FUEL", "CAR WASH", "AUTOMOTIVE"),
    ),
    (
        "Groceries",
        ("GROCERY", "SUPERMARKET", "FOOD STORES", "MARKETS", "BAKER", "DAIRY", "CANDY"),
    ),
    (
        "Restaurants and bars",
        ("EATING", "RESTAURANT", "FAST FOOD", "CATERER", "BARS", "LOUNGES", "DRINKING"),
    ),
    ("Travel", ("TRAVEL", "LODGING", "HOTEL", "AIRLINE", "AIRWAYS", "EASYJET", "CAR RENTAL")),
    (
        "Transport",
        ("RAILWAY", "BUS LINES", "TAXI", "LIMOUSINE", "TRANSPORTATION", "COMMUTER", "PARKING"),
    ),
    ("Health", ("OPTICIAN", "DRUG", "PHARMAC", "DOCTOR", "DENTIST", "MEDICAL", "HOSPITAL")),
    (
        "Leisure and hobbies",
        (
            "PHOTO",
            "CAMERA",
            "SPORT",
            "ATHLETIC",
            "AMUSEMENT",
            "RECREATION",
            "THEATRICAL",
            "ARTIST",
            "BICYCLE",
            "BOOK",
            "MUSIC",
        ),
    ),
    (
        "Digital and subscriptions",
        (
            "REVOLUT PLAN",
            "DIGITAL",
            "SOFTWARE",
            "CABLE",
            "TELECOMMUNICATION",
            "INFORMATION RETRIEVAL",
        ),
    ),
    (
        "Shopping",
        (
            "DEPARTMENT",
            "CATALOG",
            "MERCHANDISE",
            "CLOTHING",
            "RETAIL",
            "DIRECT MARKETERS",
            "GIFT",
            "FURNITURE",
            "EQUIPMENT",
            "HOME SUPPLY",
            "HARDWARE",
            "GARDEN",
            "SHOE",
            "ELECTRONIC",
        ),
    ),
    ("Cash", (CASH_WITHDRAWAL.upper(),)),
    (OTHER, ()),
)

# Words in the merchant's name, for Revolut's card payments; the first category wins.
MERCHANTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Restaurants and bars", ("UBER EATS", "RESTAURANTE?", "CAFE", "PIZZERIA")),
    ("Moto and car", ("RIDERS?", "MOTO", "SHELL", "BP", "TOTALENERGIES")),
    ("Travel", ("BOOKING", "AIRBNB", "HOTEL", "HOSTEL", "EASYJET", "RYANAIR")),
    ("Transport", ("UBER", "BOLT", "SNCF", "SBB", "MOBILITÉS", "TRAINLINE")),
    (
        "Groceries",
        ("LIDL", "ALDI", "REWE", "INTERMARCHÉ", "CARREFOUR", "MONOPRIX", "MIGROS", "COOP"),
    ),
    ("Digital and subscriptions", ("AUDIBLE", "UDEMY", "MICROSOFT", "GOOGLE", "ESIM")),
    ("Leisure and hobbies", ("SUPERPROF",)),
    ("Health", ("PHARMACIE", "PHARMACY")),
)

CATEGORY_NAMES = tuple(name for name, _ in DEFAULT_CATEGORIES)


def default_category(merchant_type: str | None) -> str | None:
    """The default category of a card merchant type; None when there is no type."""
    text = (merchant_type or "").strip().upper()
    if not text or text == REVOLUT_TRANSFER.upper():
        return None
    for name, keywords in DEFAULT_CATEGORIES:
        if any(keyword in text for keyword in keywords):
            return name
    return OTHER


def merchant_category(name: str) -> str | None:
    """The category a merchant's name suggests; None when it says nothing."""
    text = name.upper()
    for category, words in MERCHANTS:
        if re.search(rf"\b(?:{'|'.join(words)})\b", text):
            return category
    return None
