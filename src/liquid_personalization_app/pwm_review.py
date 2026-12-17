"""Unloaded scope test. No raw period, pin selection or relay writes over HTTP."""
from threading import Lock

from flask import request

from liquid_personalization_app.r4_review import R4Review


class ScopeReview:
    def __init__(self):
        self.link = R4Review()
        self.lock = Lock()
        self.used = None

    @staticmethod
    def status_word(station, state):
        if (state.get("opta_availability") != "AVAILABLE"
                or state.get("conveyor_running") is not False
                or state.get("stopper_engaged") is not False):
            return 0
        return station.scope_status()

    def snapshot(self, station, state):
        if not self.link.allowed():
            return None
        with self.lock:
            word = self.status_word(station, state)
            ticket = word & ~127
            return {"ticket": ticket if ticket != self.used and word == ticket else 0,
                    "duty": word & 127 if word else None}

    def submit(self, backend):
        if not self.link.allowed() or request.headers.get("Origin") != "http://" + request.host:
            return {"error": "Local scope session required"}, 403
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) != {"ticket", "duty"}:
            return {"error": "Expected ticket and duty"}, 400
        duty, ticket = data["duty"], data["ticket"]
        if type(ticket) is not int or type(duty) is not int or not 0 <= duty <= 100:
            return {"error": "Invalid duty or ticket"}, 400
        with self.lock:
            station = backend()
            if duty:
                if not ticket or ticket & 127 or ticket == self.used:
                    return {"error": "Wait for a new ticket"}, 409
                if ticket != self.status_word(station, station.get_state()):
                    return {"error": "No matching ready signal"}, 409
                self.used = ticket
            station.send_scope_request(ticket | duty if duty else 0)
        return {"outcome": "unconfirmed"}, 202
