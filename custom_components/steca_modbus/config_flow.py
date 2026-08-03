"""Config Flow: Verbindungsdaten + Regelungsparameter."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import selector

from . import const
from .kostal_api import KostalApiReader
from .modbus_writer import ModbusWriter

_LOGGER = logging.getLogger(__name__)


class StecaConfigFlow(config_entries.ConfigFlow, domain=const.DOMAIN):
    VERSION = 1

    def __init__(self):
        self._connection_data: dict[str, Any] = {}
        self._detected_nominal_power: float | None = None

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                # Web-API testen und Nennleistung ermitteln
                api = KostalApiReader(user_input[CONF_HOST], user_input[const.CONF_PASSWORD])
                info = await api.async_test()
                self._detected_nominal_power = info.get("nominal_power_w")
                await api.async_close()
                # Modbus testen
                writer = ModbusWriter(
                    user_input[CONF_HOST],
                    user_input[CONF_PORT],
                    user_input.get(const.CONF_UNIT_ID, const.DEFAULT_UNIT_ID),
                )
                await writer.async_test()
            except Exception as err:  # noqa: BLE001
                _LOGGER.exception("Verbindungstest fehlgeschlagen")
                errors["base"] = "cannot_connect"
            else:
                self._connection_data = user_input
                return await self.async_step_control()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_NAME, default=const.DEFAULT_NAME): str,
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_PORT, default=const.DEFAULT_PORT): int,
                vol.Required(const.CONF_UNIT_ID, default=const.DEFAULT_UNIT_ID): int,
                vol.Required(const.CONF_PASSWORD): str,
                vol.Required(
                    const.CONF_SCAN_INTERVAL, default=const.DEFAULT_SCAN_INTERVAL
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Required(
                    const.CONF_API_SCAN_INTERVAL,
                    default=const.DEFAULT_API_SCAN_INTERVAL,
                ): vol.All(vol.Coerce(int), vol.Range(min=5)),
            }),
            errors=errors,
        )

    async def async_step_control(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(
                title=self._connection_data[CONF_NAME],
                data={**self._connection_data, **user_input},
            )
        return self.async_show_form(
            step_id="control",
            data_schema=vol.Schema({
                vol.Required(const.CONF_GRID_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(const.CONF_INVERT_GRID_SIGN, default=const.DEFAULT_INVERT_GRID_SIGN): bool,
                vol.Required(
                    const.CONF_PEAK_POWER_WP,
                    default=self._detected_nominal_power or 7000.0,
                ): vol.All(
                    vol.Coerce(float), vol.Range(min=1)
                ),
                vol.Required(
                    const.CONF_FEEDIN_LIMIT_PERCENT,
                    default=const.DEFAULT_FEEDIN_LIMIT_PERCENT,
                ): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
                vol.Required(const.CONF_DEADBAND_W, default=const.DEFAULT_DEADBAND_W): vol.Coerce(float),
                vol.Required(const.CONF_GAIN, default=const.DEFAULT_GAIN): vol.All(
                    vol.Coerce(float), vol.Range(min=0.05, max=5.0)
                ),
                vol.Required(const.CONF_MIN_SETPOINT_PERCENT, default=const.DEFAULT_MIN_SETPOINT_PERCENT): int,
                vol.Required(const.CONF_CONTROL_INTERVAL, default=const.DEFAULT_CONTROL_INTERVAL): int,
            }),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return StecaOptionsFlow()


class StecaOptionsFlow(config_entries.OptionsFlow):
    def _ac_power_id_selector(self, current_value: str):
        """Auswahlfeld für die AC-Leistungs-ID.

        Die Liste stammt aus der laufenden Integration (alle vom Gerät
        gemeldeten Prozessdaten, modul-qualifiziert als "modul/id"). Ist die
        Integration nicht geladen oder hat die Discovery nichts geliefert,
        bleibt es ein freies Textfeld – so lässt sich der Wert auch dann
        setzen, wenn das Gerät gerade nicht erreichbar ist.
        """
        runtime = (
            self.hass.data.get(const.DOMAIN, {}).get(self.config_entry.entry_id)
        )
        available: list[str] = []
        if runtime is not None:
            available = list(
                getattr(runtime.coordinator.api, "available_ids", []) or []
            )

        if not available:
            return str

        options = [""] + available
        if current_value and current_value not in options:
            # Bereits konfigurierter Wert, der (noch) nicht in der Liste ist
            options.append(current_value)

        return selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=options,
                mode=selector.SelectSelectorMode.DROPDOWN,
                custom_value=True,
            )
        )

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        current_ac_id = current.get(const.CONF_AC_POWER_ID, "") or ""
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(const.CONF_GRID_SENSOR, default=current.get(const.CONF_GRID_SENSOR)): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(const.CONF_INVERT_GRID_SIGN, default=current.get(const.CONF_INVERT_GRID_SIGN, const.DEFAULT_INVERT_GRID_SIGN)): bool,
                vol.Required(
                    const.CONF_PEAK_POWER_WP,
                    default=current.get(const.CONF_PEAK_POWER_WP, 7000.0),
                ): vol.All(vol.Coerce(float), vol.Range(min=1)),
                vol.Required(const.CONF_DEADBAND_W, default=current.get(const.CONF_DEADBAND_W, const.DEFAULT_DEADBAND_W)): vol.Coerce(float),
                vol.Required(
                    const.CONF_GAIN,
                    default=current.get(const.CONF_GAIN, const.DEFAULT_GAIN),
                ): vol.All(vol.Coerce(float), vol.Range(min=0.05, max=5.0)),
                vol.Required(const.CONF_MIN_SETPOINT_PERCENT, default=current.get(const.CONF_MIN_SETPOINT_PERCENT, const.DEFAULT_MIN_SETPOINT_PERCENT)): int,
                vol.Required(const.CONF_CONTROL_INTERVAL, default=current.get(const.CONF_CONTROL_INTERVAL, const.DEFAULT_CONTROL_INTERVAL)): int,
                vol.Required(
                    const.CONF_SCAN_INTERVAL,
                    default=current.get(
                        const.CONF_SCAN_INTERVAL, const.DEFAULT_SCAN_INTERVAL
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Required(
                    const.CONF_API_SCAN_INTERVAL,
                    default=current.get(
                        const.CONF_API_SCAN_INTERVAL, const.DEFAULT_API_SCAN_INTERVAL
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=5)),
                vol.Optional(
                    const.CONF_AC_POWER_ID,
                    default=current_ac_id,
                ): self._ac_power_id_selector(current_ac_id),
            }),
        )
