"""Gemeinsame Geräte-Information für alle Entities.

Wichtig: ALLE Plattformen müssen dieselben, vollständigen Angaben liefern.
Home Assistant richtet die Plattformen parallel ein – liefert eine Plattform
nur `identifiers` ohne `name`, kann das Gerät je nach Reihenfolge namenlos
angelegt werden (Entity-IDs heißen dann z. B. `number.none_...`).
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN


def build_device_info(
    entry: ConfigEntry,
    sw_version: str | None = None,
    common_info: dict[str, Any] | None = None,
) -> DeviceInfo:
    """Baut die Geräteinfo.

    `common_info` sind – falls vorhanden – die dekodierten Felder aus dem
    SunSpec Common Model (Modell 1): Mn = Hersteller, Md = Modell,
    Vr = Firmware-Version, SN = Seriennummer. Diese Angaben kommen direkt
    vom Gerät und haben Vorrang vor den statischen Vorgabewerten.
    """
    host = entry.data.get("host", "")
    common = common_info or {}

    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer=common.get("Mn") or "Steca / Kostal",
        model=common.get("Md") or "SCB / Plenticore",
        sw_version=common.get("Vr") or sw_version or None,
        serial_number=common.get("SN") or None,
        configuration_url=f"http://{host}" if host else None,
    )
