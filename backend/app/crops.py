"""Built-in dynamic crop profiles (USP 2)."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class CropProfile:
    id: str
    name: str
    icon: str
    description: str
    moisture_min: float  # start watering below this soil moisture %
    moisture_target: float  # stop watering once this soil moisture % is reached
    temp_min: float  # ideal ambient temperature range, °C
    temp_max: float
    sort_order: int = 0
    builtin: bool = True


DEFAULT_CROPS: list[CropProfile] = [
    CropProfile(
        id="leafy_greens",
        name="Leafy Greens",
        icon="🥬",
        description="Lettuce & spinach — thirsty, cool-loving greens.",
        moisture_min=55.0,
        moisture_target=75.0,
        temp_min=15.0,
        temp_max=24.0,
        sort_order=1,
    ),
    CropProfile(
        id="tomatoes",
        name="Tomatoes",
        icon="🍅",
        description="Fruiting crop — steady moisture through fruiting.",
        moisture_min=40.0,
        moisture_target=65.0,
        temp_min=18.0,
        temp_max=28.0,
        sort_order=2,
    ),
    CropProfile(
        id="herbs",
        name="Herbs",
        icon="🌿",
        description="Basil & mint — drought-tolerant, easy on water.",
        moisture_min=35.0,
        moisture_target=55.0,
        temp_min=18.0,
        temp_max=30.0,
        sort_order=3,
    ),
]

DEFAULT_CROP_ID = "leafy_greens"
CROPS_BY_ID: dict[str, CropProfile] = {c.id: c for c in DEFAULT_CROPS}


def crop_to_dict(crop: CropProfile) -> dict:
    """Public representation of a crop profile (matches schemas.CropOut)."""
    data = asdict(crop)
    data.pop("sort_order", None)
    data.pop("builtin", None)
    return data
