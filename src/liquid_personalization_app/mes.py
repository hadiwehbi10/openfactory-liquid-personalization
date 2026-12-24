"""Single-station work dispatch. The station owns all equipment decisions."""

from dataclasses import dataclass
from typing import Protocol

from .order_register import OrderRecord, OrderRegister
from .recipe import LiquidRecipe
from .work_order import WorkOrder


@dataclass(frozen=True, slots=True)
class FillBottle:
    """One bottle, including the recipe snapshot saved at registration."""

    order: WorkOrder
    recipe: LiquidRecipe
    recipe_version: str


@dataclass(frozen=True, slots=True)
class StationReply:
    station_id: str
    order_id: str
    accepted: bool


@dataclass(frozen=True, slots=True)
class Capabilities:
    station_id: str
    volumes_ml: frozenset[int]
    recipe_versions: frozenset[str]

    def __post_init__(self):
        if not isinstance(self.station_id, str) or not self.station_id.strip():
            raise ValueError("A station ID is required")
        if not isinstance(self.volumes_ml, frozenset) or not all(
            type(ml) is int and ml > 0 for ml in self.volumes_ml
        ):
            raise ValueError("Expected a set of positive integer volumes")
        if not isinstance(self.recipe_versions, frozenset) or not all(
            isinstance(v, str) and v.strip() for v in self.recipe_versions
        ):
            raise ValueError("Expected a set of recipe versions")

    def supports(self, record: OrderRecord) -> bool:
        return (record.order.volume_ml in self.volumes_ml
                and record.recipe_version in self.recipe_versions)


class FillStation(Protocol):
    capabilities: Capabilities

    def submit(self, request: FillBottle) -> StationReply:
        """Acknowledge the order ID or raise if the outcome is uncertain."""
        ...


def dispatch(register: OrderRegister, order_id: str, station: FillStation) -> OrderRecord:
    """Attempt one handoff to the configured station and return the saved state."""
    caps = station.capabilities
    claim = register.reserve_dispatch(order_id, caps.station_id, caps.supports)
    if claim is not None:
        request = FillBottle(claim.order, claim.recipe, claim.recipe_version)
        try:
            reply = station.submit(request)
        except Exception:
            # The station may have received the request before the error.
            register.record_reply(order_id, caps.station_id, "UNKNOWN")
            raise
        status = "UNKNOWN"
        if (isinstance(reply, StationReply) and reply.station_id == caps.station_id
                and reply.order_id == order_id and type(reply.accepted) is bool):
            status = "ACCEPTED" if reply.accepted else "REJECTED"
        register.record_reply(order_id, caps.station_id, status)

    current = register.get(order_id)
    if current is None:
        raise RuntimeError("Registered order disappeared during dispatch")
    return current
