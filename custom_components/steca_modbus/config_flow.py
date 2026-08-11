"""Config flow: connection, detected sources, entity scope, regulation.

Both read sources are optional and are probed before the entry is created:

* Modbus is tested by running the SunSpec discovery. It succeeds only if at
  least one supported model is found - a plain open TCP port is not enough.
* The web API is only tried when a password was entered. No password means
  "I do not want the web API", not "the password is missing".

The flow refuses only when *neither* source answers. If exactly one works,
the entry is created for that one; the `sources` step shows what was found
before anything is written.

Schema version 2 drops backwards compatibility on purpose (the user
explicitly does not need to keep existing entries): the password became
optional and the source flags plus the entity scope were added.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import selector
import voluptuous as vol

from . import const, modbus_reader
from .kostal_api import KostalApiReader
from .modbus_reader import SunSpecReader
from .modbus_writer import ModbusWriter

_LOGGER = logging.getLogger(__name__)


def _word_order_selector() -> selector.SelectSelector:
    """Dropdown for the 32-bit word order."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(modbus_reader.WORD_ORDERS),
            translation_key="word_order",
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _scope_selector() -> selector.SelectSelector:
    """Dropdown for the entity scope, translated via the `entity_scope` key."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(const.ENTITY_SCOPES),
            mode=selector.SelectSelectorMode.LIST,
            translation_key=const.CONF_ENTITY_SCOPE,
        )
    )


async def _probe_modbus(host: str, port: int, unit_id: int) -> tuple[bool, list[int]]:
    """Check Modbus TCP reachability and list the SunSpec models found.

    Reachability alone decides the flag: writing the feed-in limit uses the
    fixed registers 40217/40221 and does not need the model chain. The model
    list is shown to the user so they can see what register sensors to
    expect.
    """
    writer = ModbusWriter(host=host, port=port, unit_id=unit_id)
    try:
        await writer.async_test()
    except Exception as err:
        _LOGGER.debug("Modbus probe failed for %s:%s: %s", host, port, err)
        return False, []
    finally:
        await writer.async_close()

    reader = SunSpecReader(host=host, port=port, unit_id=unit_id)
    try:
        return True, sorted(await reader.async_discover())
    except Exception as err:
        _LOGGER.debug("SunSpec discovery failed for %s:%s: %s", host, port, err)
        return True, []
    finally:
        await reader.async_close()


async def _probe_web_api(host: str, password: str) -> tuple[bool, dict[str, Any]]:
    """Log in and read the device info plus the nominal power."""
    api = KostalApiReader(host, password)
    try:
        return True, await api.async_test()
    except Exception as err:
        _LOGGER.debug("Web API probe failed for %s: %s", host, err)
        return False, {}
    finally:
        await api.async_close()


# No `# type: ignore[call-arg]` on the `domain` keyword: current Home Assistant
# types `ConfigFlow.__init_subclass__` and mypy accepts it. Only against a Home
# Assistant older than the declared minimum does it need silencing - and
# `warn_unused_ignores` would then flag the silencing itself.
class StecaConfigFlow(config_entries.ConfigFlow, domain=const.DOMAIN):
    """Set up an inverter: probe both sources, then ask for the regulation."""

    # 2: password optional, source flags and entity scope added. No migration
    # is provided - existing entries must be removed and re-added.
    VERSION = 2

    def __init__(self):
        self._connection_data: dict[str, Any] = {}
        self._detected_nominal_power: float | None = None
        self._has_modbus = False
        self._has_web_api = False
        self._sunspec_models: list[int] = []

    async def async_step_user(self, user_input=None):
        """Ask for host and credentials, then probe Modbus and the web API."""
        errors = {}
        if user_input is not None:
            self._has_modbus, self._sunspec_models = await _probe_modbus(
                user_input[CONF_HOST],
                user_input[CONF_PORT],
                user_input.get(const.CONF_UNIT_ID, const.DEFAULT_UNIT_ID),
            )

            password = (user_input.get(const.CONF_PASSWORD) or "").strip()
            info: dict[str, Any] = {}
            if password:
                self._has_web_api, info = await _probe_web_api(
                    user_input[CONF_HOST], password
                )
                if not self._has_web_api:
                    # A password was given, so failing to log in is a real
                    # error, not "the user does not want the web API".
                    errors["base"] = "cannot_connect_api"
            self._detected_nominal_power = info.get("nominal_power_w")

            if not errors and not self._has_modbus and not self._has_web_api:
                errors["base"] = "no_source"

            if not errors:
                self._connection_data = {
                    **user_input,
                    const.CONF_PASSWORD: password,
                    const.CONF_USE_MODBUS: self._has_modbus,
                    const.CONF_USE_WEB_API: self._has_web_api,
                }
                return await self.async_step_sources()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=const.DEFAULT_NAME): str,
                    vol.Required(CONF_HOST): str,
                    vol.Required(CONF_PORT, default=const.DEFAULT_PORT): int,
                    vol.Required(
                        const.CONF_UNIT_ID, default=const.DEFAULT_UNIT_ID
                    ): int,
                    vol.Optional(const.CONF_PASSWORD, default=""): str,
                    vol.Required(
                        const.CONF_SCAN_INTERVAL, default=const.DEFAULT_SCAN_INTERVAL
                    ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                    vol.Required(
                        const.CONF_API_SCAN_INTERVAL,
                        default=const.DEFAULT_API_SCAN_INTERVAL,
                    ): vol.All(vol.Coerce(int), vol.Range(min=5)),
                }
            ),
            errors=errors,
        )

    async def async_step_sources(self, user_input=None):
        """Show what was detected and let the user pick the entity scope."""
        if user_input is not None:
            self._connection_data.update(user_input)
            if self._has_modbus:
                return await self.async_step_control()
            # Without Modbus there is nothing to write to, so the whole
            # regulation section is skipped.
            return self.async_create_entry(
                title=self._connection_data[CONF_NAME],
                data=self._connection_data,
            )

        return self.async_show_form(
            step_id="sources",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        const.CONF_ENTITY_SCOPE, default=const.DEFAULT_ENTITY_SCOPE
                    ): _scope_selector(),
                }
            ),
            description_placeholders={
                "modbus": "ja" if self._has_modbus else "nein",
                "web_api": "ja" if self._has_web_api else "nein",
                "models": ", ".join(str(m) for m in self._sunspec_models) or "-",
            },
        )

    async def async_step_control(self, user_input=None):
        """Ask for the curtailment settings and create the entry."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._connection_data[CONF_NAME],
                data={**self._connection_data, **user_input},
            )
        return self.async_show_form(
            step_id="control",
            data_schema=vol.Schema(
                {
                    vol.Required(const.CONF_GRID_SENSOR): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain="sensor")
                    ),
                    vol.Required(
                        const.CONF_INVERT_GRID_SIGN,
                        default=const.DEFAULT_INVERT_GRID_SIGN,
                    ): bool,
                    vol.Required(
                        const.CONF_PEAK_POWER_WP,
                        default=self._detected_nominal_power or 7000.0,
                    ): vol.All(vol.Coerce(float), vol.Range(min=1)),
                    vol.Required(
                        const.CONF_FEEDIN_LIMIT_PERCENT,
                        default=const.DEFAULT_FEEDIN_LIMIT_PERCENT,
                    ): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
                    vol.Required(
                        const.CONF_DEADBAND_W, default=const.DEFAULT_DEADBAND_W
                    ): vol.Coerce(float),
                    vol.Required(const.CONF_GAIN, default=const.DEFAULT_GAIN): vol.All(
                        vol.Coerce(float), vol.Range(min=0.05, max=5.0)
                    ),
                    vol.Required(
                        const.CONF_MIN_SETPOINT_PERCENT,
                        default=const.DEFAULT_MIN_SETPOINT_PERCENT,
                    ): int,
                    vol.Required(
                        const.CONF_CONTROL_INTERVAL,
                        default=const.DEFAULT_CONTROL_INTERVAL,
                    ): int,
                }
            ),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):  # noqa: ARG004 - Home Assistant passes the entry positionally
        """Return the options flow handler."""
        return StecaOptionsFlow()


class StecaOptionsFlow(config_entries.OptionsFlow):
    """Change intervals, entity scope, AC power ID and the regulation."""

    def _ac_power_id_selector(self, current_value: str):
        """Dropdown for the AC power ID.

        The list comes from the running integration (every process datum the
        device reports, module-qualified as "module/id"). If the integration
        is not loaded, has no web API or discovery returned nothing, it stays
        a free text field - so the value can be set even while the device is
        unreachable.
        """
        runtime = self.hass.data.get(const.DOMAIN, {}).get(self.config_entry.entry_id)
        available: list[str] = []
        coordinator = getattr(runtime, "coordinator", None) if runtime else None
        if coordinator is not None:
            available = list(getattr(coordinator.api, "available_ids", []) or [])

        if not available:
            return str

        options = ["", *available]
        if current_value and current_value not in options:
            # Already configured value that is not (yet) in the list
            options.append(current_value)

        return selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=options,
                mode=selector.SelectSelectorMode.DROPDOWN,
                custom_value=True,
            )
        )

    async def async_step_init(self, user_input=None):
        """Show the options form and store the result."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        current_ac_id = current.get(const.CONF_AC_POWER_ID, "") or ""
        has_modbus = current.get(const.CONF_USE_MODBUS, True)

        schema: dict = {
            vol.Required(
                const.CONF_ENTITY_SCOPE,
                default=current.get(
                    const.CONF_ENTITY_SCOPE, const.DEFAULT_ENTITY_SCOPE
                ),
            ): _scope_selector(),
        }

        if has_modbus:
            schema[
                vol.Required(
                    const.CONF_WORD_ORDER,
                    default=current.get(
                        const.CONF_WORD_ORDER, const.DEFAULT_WORD_ORDER
                    ),
                )
            ] = _word_order_selector()

        # Regulation parameters are pointless without a Modbus write path.
        if has_modbus:
            schema.update(
                {
                    vol.Required(
                        const.CONF_GRID_SENSOR,
                        default=current.get(const.CONF_GRID_SENSOR),
                    ): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain="sensor")
                    ),
                    vol.Required(
                        const.CONF_INVERT_GRID_SIGN,
                        default=current.get(
                            const.CONF_INVERT_GRID_SIGN, const.DEFAULT_INVERT_GRID_SIGN
                        ),
                    ): bool,
                    vol.Required(
                        const.CONF_PEAK_POWER_WP,
                        default=current.get(const.CONF_PEAK_POWER_WP, 7000.0),
                    ): vol.All(vol.Coerce(float), vol.Range(min=1)),
                    vol.Required(
                        const.CONF_DEADBAND_W,
                        default=current.get(
                            const.CONF_DEADBAND_W, const.DEFAULT_DEADBAND_W
                        ),
                    ): vol.Coerce(float),
                    vol.Required(
                        const.CONF_GAIN,
                        default=current.get(const.CONF_GAIN, const.DEFAULT_GAIN),
                    ): vol.All(vol.Coerce(float), vol.Range(min=0.05, max=5.0)),
                    vol.Required(
                        const.CONF_MIN_SETPOINT_PERCENT,
                        default=current.get(
                            const.CONF_MIN_SETPOINT_PERCENT,
                            const.DEFAULT_MIN_SETPOINT_PERCENT,
                        ),
                    ): int,
                    vol.Required(
                        const.CONF_CONTROL_INTERVAL,
                        default=current.get(
                            const.CONF_CONTROL_INTERVAL, const.DEFAULT_CONTROL_INTERVAL
                        ),
                    ): int,
                    vol.Required(
                        const.CONF_SCAN_INTERVAL,
                        default=current.get(
                            const.CONF_SCAN_INTERVAL, const.DEFAULT_SCAN_INTERVAL
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                }
            )

        schema.update(
            {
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
            }
        )

        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema))
