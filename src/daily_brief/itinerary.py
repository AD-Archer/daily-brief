"""The reviewed itinerary (in the store): shared by the travel scan and the weather generator."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from .store import open_store


def load(project_root: Path) -> dict[str, Any]:
    data = open_store(project_root).get_doc("itinerary") or {}
    data.setdefault("stays", [])
    for s in data["stays"]:
        s["from"], s["to"] = str(s.get("from", "")), str(s.get("to", s.get("from", "")))
    return data


def save(project_root: Path, data: dict[str, Any]) -> None:
    data["stays"] = sorted(data.get("stays", []), key=lambda s: (s.get("from", ""), s.get("place", "")))
    open_store(project_root).set_doc("itinerary", data)


def place_on(data: dict[str, Any], d: date) -> tuple[str, str] | None:
    """(place, status) for a day from the itinerary, or None. Your confirmed/edited stays win over detections."""
    hits = [s for s in data.get("stays", [])
            if s.get("status") != "dismissed" and s.get("from", "") <= d.isoformat() <= s.get("to", "")]
    hits.sort(key=lambda s: s.get("status") not in ("confirmed", "edited"))
    return (hits[0]["place"], hits[0].get("status", "detected")) if hits else None
