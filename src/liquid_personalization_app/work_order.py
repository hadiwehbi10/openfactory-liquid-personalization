"""A version 1 product request for one bottle, independent of station selection."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, fields

from .recipe import LiquidRecipe, calculate_recipe

VOLUMES_ML = (100, 250, 500)
RECIPE_VERSION = "rgb-base-v1"


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"Duplicate field {name!r}")
        result[name] = value
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkOrder:
    """Validated product identity and specifications. Creating one sends no command."""

    schema_version: int
    order_id: str
    volume_ml: int
    color_hex: str
    label_text: str

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("Expected schema_version 1")
        if not isinstance(self.order_id, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", self.order_id
        ):
            raise ValueError("Invalid order_id")
        if type(self.volume_ml) is not int or self.volume_ml not in VOLUMES_ML:
            raise ValueError(f"volume_ml must be an integer in {VOLUMES_ML}")
        if not isinstance(self.color_hex, str) or not re.fullmatch(
            r"#[0-9a-fA-F]{6}", self.color_hex
        ):
            raise ValueError("Expected color_hex in #RRGGBB format")
        if not isinstance(self.label_text, str) or not self.label_text.isprintable():
            raise ValueError("Expected printable, single-line label_text")
        if not self.label_text.strip():
            raise ValueError("Expected nonblank label_text")
        object.__setattr__(self, "color_hex", self.color_hex.upper())
        object.__setattr__(self, "label_text", self.label_text.strip())

    @classmethod
    def from_form(cls, *, order_id: str, color: str, volume_ml: str, label_text: str) -> WorkOrder:
        """Take the three customer fields and an ID supplied separately by the application."""
        if volume_ml not in tuple(str(ml) for ml in VOLUMES_ML):
            raise ValueError("Select a listed bottle volume")
        return cls(schema_version=1, order_id=order_id, volume_ml=int(volume_ml),
                   color_hex=color, label_text=label_text)

    @classmethod
    def from_json(cls, text: str) -> WorkOrder:
        """Reject missing, extra or repeated fields before constructing an order."""
        data = json.loads(text, object_pairs_hook=_unique_fields)
        expected = {field.name for field in fields(cls)}
        if not isinstance(data, dict) or data.keys() != expected:
            raise ValueError("Expected exactly the five work order fields")
        return cls(**data)

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    def preview_recipe(self) -> LiquidRecipe:
        """Apply the existing RGB model without contacting equipment."""
        red, green, blue = bytes.fromhex(self.color_hex[1:])
        return calculate_recipe(red, green, blue, self.volume_ml)
