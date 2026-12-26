import re
from math import asin, ceil, cos, radians, sin, sqrt

CITY_CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Pune": (18.5204, 73.8567),
    "Chennai": (13.0827, 80.2707),
}


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    a, b = radians(lat1), radians(lat2)
    half_lng = radians(lng2 - lng1) / 2
    h = sin((b - a) / 2) ** 2 + cos(a) * cos(b) * sin(half_lng) ** 2
    return 2 * 6371 * asin(sqrt(min(1, h)))


def travel_minutes(distance_km: float) -> int:
    return ceil(distance_km / 20 * 60 + 5)


def without_city(text: str, city: str) -> str:
    """A sentence without the shopper's own city, which says nothing about food. Another city stays in it."""
    def own(match) -> str:
        try:
            return " " if canonical_city(match[0]) == city else match[0]
        except ValueError:
            return match[0]

    return " ".join(re.sub(r"[^\W\d_]+", own, text).split())


def canonical_city(value: str) -> str:
    names = {city.casefold(): city for city in CITY_CENTRES}
    names.update({
        "bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi",
        "madras": "Chennai", "poona": "Pune",
    })
    city = names.get(" ".join(value.casefold().split()))
    if not city:
        raise ValueError("Unsupported city")
    return city
