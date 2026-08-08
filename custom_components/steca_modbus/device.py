"""Shared device information for every entity.

Important: ALL platforms must supply the same, complete set. Home Assistant
sets platforms up in parallel, so if one of them returns only `identifiers`
without a `name`, the device can end up nameless depending on ordering - and
the entity ids then read `number.none_...`.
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
    """Build the device info.

    `common_info` sind – falls vorhanden – die dekodierten Felder aus dem
    SunSpec Common Model (Modell 1): Mn = Hersteller, Md = Modell,
    Vr = Firmware-Version, SN = Seriennummer. Diese Angaben kommen direkt
    straight from the device and take precedence over the static defaults.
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
