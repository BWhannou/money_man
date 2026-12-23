"""Default categories for the card's discretionary spending, and the card issuer's merchant
type (the statement's "bank category", e.g. ``EATING PLACES, RESTAURANTS``) each falls into.

The first category whose keywords appear in the merchant type wins, so the order matters
(``SPORTING GOODS STORES`` is leisure, not shopping). A merchant type no keyword matches is
"Other". Fixed costs (rent, insurance, phone) are not card categories: they are entered on
the Cash flow screen.
"""

OTHER = "Other"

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
        ("DIGITAL", "SOFTWARE", "CABLE", "TELECOMMUNICATION", "INFORMATION RETRIEVAL"),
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
    (OTHER, ()),
)

CATEGORY_NAMES = tuple(name for name, _ in DEFAULT_CATEGORIES)


def default_category(merchant_type: str | None) -> str | None:
    """The default category of a card merchant type; None when there is no type."""
    text = (merchant_type or "").strip().upper()
    if not text:
        return None
    for name, keywords in DEFAULT_CATEGORIES:
        if any(keyword in text for keyword in keywords):
            return name
    return OTHER
