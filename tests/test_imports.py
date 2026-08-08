"""Import smoke tests for every module of the integration.

Catches errors that would otherwise only surface when HA loads the component:
fehlende Imports, Tippfehler in Symbolnamen, kaputte Modulstruktur.
Die eigentliche HA-Umgebung ist in conftest.py gestubbt.
"""

import importlib

import pytest

MODULE_NAMES = [
    "const",
    "device",
    "kostal_api",
    "modbus_writer",
    "modbus_reader",
    "sunspec_models",
    "regulation_math",
    "feedin_controller",
    "coordinator",
    "limit_control",
    "entity_scope",
    "entity_plan",
    "scope_report",
    "sensor",
    "number",
    "switch",
    "button",
    "config_flow",
    "__init__",
]


@pytest.mark.parametrize("name", MODULE_NAMES)
def test_modul_ist_importierbar(name):
    mod = "custom_components.steca_modbus"
    full = mod if name == "__init__" else f"{mod}.{name}"
    assert importlib.import_module(full) is not None


def test_sunspec_modelle_sind_vollstaendig():
    from custom_components.steca_modbus.sunspec_models import (
        SKIP_MODELS,
        SUNSPEC_MODELS,
    )

    assert set(SUNSPEC_MODELS) == {1, 103, 120, 160, 802}
    # Model 123 is skipped on purpose (write-only, via modbus_writer)
    assert 123 in SKIP_MODELS
    assert 123 not in SUNSPEC_MODELS


def test_sunspec_offsets_passen_in_die_modelllaenge():
    """No point may reach beyond the end of its block."""
    from custom_components.steca_modbus.sunspec_models import SUNSPEC_MODELS

    for model in SUNSPEC_MODELS.values():
        for point in model.points:
            assert point.offset + point.length <= model.fixed_length, (
                f"Modell {model.model_id}: Punkt {point.key} ragt aus dem "
                f"Fixblock heraus"
            )
        for point in model.repeating_points:
            assert point.offset + point.length <= model.repeating_length, (
                f"Modell {model.model_id}: Punkt {point.key} ragt aus dem "
                f"Wiederholblock heraus"
            )


def test_sunspec_skalierungsfaktoren_existieren():
    """Every referenced *_SF point must also be defined in the model."""
    from custom_components.steca_modbus.sunspec_models import SUNSPEC_MODELS

    for model in SUNSPEC_MODELS.values():
        fixed_keys = {p.key for p in model.points}
        for point in model.points:
            if point.sf:
                assert point.sf in fixed_keys, (
                    f"Modell {model.model_id}: {point.key} verweist auf "
                    f"unbekannten Skalierungsfaktor {point.sf}"
                )
        # Wiederholbloecke holen ihre Skalierungsfaktoren aus dem Fixblock
        for point in model.repeating_points:
            if point.sf:
                assert point.sf in fixed_keys, (
                    f"Modell {model.model_id}: Wiederholblock-Punkt "
                    f"{point.key} verweist auf unbekannten "
                    f"Skalierungsfaktor {point.sf}"
                )


def test_ac_power_kandidaten_sind_modul_qualifiziert():
    """Regression: candidates must be (module, id) pairs, not bare IDs."""
    from custom_components.steca_modbus.kostal_api import (
        AC_POWER_CANDIDATES,
        MODULE_AC,
    )

    assert all(isinstance(c, tuple) and len(c) == 2 for c in AC_POWER_CANDIDATES)
    # The AC module must be covered - that is where the power actually lives
    assert any(mod == MODULE_AC for mod, _ in AC_POWER_CANDIDATES)
    assert AC_POWER_CANDIDATES[0] == (MODULE_AC, "P")
