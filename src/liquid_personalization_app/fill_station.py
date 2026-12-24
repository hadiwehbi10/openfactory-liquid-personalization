"""One accepted FillBottle job at a time, with a separately supplied execution backend."""

from dataclasses import asdict, dataclass
from math import isfinite
from typing import Awaitable, Callable

from .mes import Capabilities, FillBottle, StationReply
from .order_register import OrderRecord, OrderRegister


@dataclass(frozen=True, slots=True)
class FillReport:
    order_id: str
    station_id: str
    at_fill_point: bool
    volume_ml: float
    belt_on: bool
    pump_on: bool
    fault: str | None
    scans: list[dict]

    def outcome(self, target_ml: int) -> str:
        if any(type(v) is not bool for v in (self.at_fill_point, self.belt_on, self.pump_on)):
            return "UNKNOWN"
        if type(self.volume_ml) not in (int, float) or not isfinite(self.volume_ml):
            return "UNKNOWN"
        if self.fault is not None or self.belt_on or self.pump_on:
            return "FAULT"
        if not self.at_fill_point or self.volume_ml != target_ml:
            return "FAULT"
        return "COMPLETE"


class FillStationApp:
    """Accept the MES request first. Execute only after durable acknowledgement."""

    def __init__(self, capabilities: Capabilities,
                 execute: Callable[[FillBottle], Awaitable[FillReport]]):
        self.capabilities = capabilities
        self.execute = execute
        self._pending: FillBottle | None = None

    def submit(self, request: FillBottle) -> StationReply:
        caps = self.capabilities
        allowed = (self._pending is None and request.order.volume_ml in caps.volumes_ml
                   and request.recipe_version in caps.recipe_versions
                   and request.recipe.total_ml == request.order.volume_ml)
        if allowed:
            self._pending = request
        return StationReply(caps.station_id, request.order.order_id, allowed)

    async def run(self, register: OrderRegister) -> OrderRecord:
        job = self._pending
        if job is None:
            raise RuntimeError("No pending station request")
        key = job.order.order_id
        station = self.capabilities.station_id
        saved = register.get(key)
        if not saved or job != FillBottle(saved.order, saved.recipe, saved.recipe_version):
            raise ValueError("Request differs from registered product")
        register.record_execution(key, station, "RUNNING", {"target_ml": job.order.volume_ml})
        try:
            report = await self.execute(job)
            if (not isinstance(report, FillReport) or report.order_id != key
                    or report.station_id != station):
                raise ValueError("Unmatched station report")
            status = report.outcome(job.order.volume_ml)
            evidence = asdict(report) if status != "UNKNOWN" else {"reason": "Invalid feedback"}
        except Exception as exc:
            register.record_execution(key, station, "UNKNOWN", {"error": type(exc).__name__})
            raise
        finally:
            self._pending = None
        register.record_execution(key, station, status, evidence)
        result = register.get(key)
        if result is None:
            raise RuntimeError("Recorded order disappeared")
        return result
