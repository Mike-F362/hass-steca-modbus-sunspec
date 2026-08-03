"""pykoplenti-Wrapper für die Steca/Kostal Web-API.

WICHTIG – Modulstruktur der Prozessdaten
========================================
Die Kostal/Steca-Web-API gruppiert Prozessdaten in *Module*. Die AC-Ausgangs-
leistung liegt NICHT im Modul `devices:local`, sondern in `devices:local:ac`.

Belegt durch die Diagnosedaten der parallel eingerichteten offiziellen
"Kostal Plenticore"-Integration am selben Gerät
(Diagnosedaten/config_entry-kostal_plenticore-*.json, Feld
`data.client.available_process_data`):

    devices:local     -> Bat2Grid_P, Dc_P, DigitalIn, EM_State, Grid2Bat_P,
                         Grid_L1_I, Grid_L1_P, ..., Grid_P, Grid_Q, Grid_S,
                         HomeBat_P, HomeGrid_P, HomeOwn_P, HomePv_P, Home_P,
                         Inverter:State, Iso_R, LimitEvuAbs, LimitEvuRel,
                         PV2Bat_P, WorkTime
    devices:local:ac  -> CosPhi, Frequency, InvIn_P, InvOut_P, L1_I, L1_P,
                         L1_U, L2_I, L2_P, L2_U, L3_I, L3_P, L3_U, P, Q,
                         ResidualCDc_I, S
    devices:local:pv1 -> I, P, U
    devices:local:pv2 -> I, P, U
    scb:event         -> ErrMc, ErrSFH, Event:ActiveErrorCnt, ...

Frühere Versionen haben ausschließlich `devices:local` nach `InvOut_P` /
`Inverter:P_AC` durchsucht. Beides existiert dort nicht -> die Erkennung
schlug immer fehl, `ac_power` blieb `None` und der Sensor
`sensor.*_wr_ausgangsleistung_ac` stand dauerhaft auf "unbekannt".

Deshalb sind Kandidaten, Discovery und Datenabruf hier durchgängig
*modul-qualifiziert*. Qualifizierte IDs werden als "modul/id" geschrieben
(z. B. "devices:local:ac/P") – als Trennzeichen dient bewusst "/" und nicht
":", weil sowohl Modulnamen als auch IDs selbst Doppelpunkte enthalten
(z. B. `devices:local:ac` bzw. `Inverter:State`).
"""
from __future__ import annotations

import logging
from typing import Any

import aiohttp
from pykoplenti import ApiClient

from .api_sensors import ApiSensorDef, matching_definitions

_LOGGER = logging.getLogger(__name__)

MODULE_LOCAL = "devices:local"
MODULE_AC = "devices:local:ac"
MODULE_EVENT = "scb:event"

# Trennzeichen für modul-qualifizierte IDs ("devices:local:ac/P")
QUALIFIER_SEP = "/"

# Immer abgefragte Prozessdaten aus devices:local
IDS_LOCAL = ["LimitEvuAbs", "LimitEvuRel", "Grid_P", "Dc_P"]
IDS_EVENT = ["ErrMc"]

# Kandidaten für die AC-Wirkleistung als (modul, id) in Prioritätsreihenfolge.
#
# `devices:local:ac/P` zuerst, weil die offizielle Home-Assistant-Integration
# "kostal_plenticore" genau dieses Paar als "AC Power – output power of the
# inverter" verwendet. `InvOut_P` im selben Modul ist die Alternative auf
# Firmwares, die `P` nicht führen. Die `devices:local`-Einträge sind reine
# Altlast-Fallbacks für abweichende Firmwares.
AC_POWER_CANDIDATES: list[tuple[str, str]] = [
    (MODULE_AC, "P"),
    (MODULE_AC, "InvOut_P"),
    (MODULE_LOCAL, "Inverter:P_AC"),
    (MODULE_LOCAL, "InvOut_P"),
    (MODULE_LOCAL, "AC_P"),
    (MODULE_LOCAL, "P_AC"),
]

# Rückwärtskompatibler Alias: nur die reinen ID-Namen der Kandidaten.
IDS_AC_POWER_CANDIDATES = [data_id for _mod, data_id in AC_POWER_CANDIDATES]

# Kandidaten für die Nennwirkleistung des Wechselrichters (Setting, nicht Prozessdatum)
NOMINAL_POWER_CANDIDATES = [
    "Properties:InverterNominalPower",
    "Properties:PowerMax",
    "Inverter:NominalPower",
]


def qualify(module_id: str, data_id: str) -> str:
    """Baut eine modul-qualifizierte ID: ("devices:local:ac", "P") -> "devices:local:ac/P"."""
    return f"{module_id}{QUALIFIER_SEP}{data_id}"


def split_qualified(value: str) -> tuple[str | None, str]:
    """Zerlegt "modul/id" in (modul, id). Ohne Trennzeichen: (None, id)."""
    if QUALIFIER_SEP in value:
        module_id, _, data_id = value.rpartition(QUALIFIER_SEP)
        return module_id or None, data_id
    return None, value


def _als_zahl(pd: Any) -> float | None:
    """Wandelt ein Prozessdatum in eine Zahl (oder None).

    Nicht alle Prozessdaten sind numerisch (z. B. `Update:Version`); solche
    Werte werden unverändert als Text durchgereicht.
    """
    if pd is None:
        return None
    raw = getattr(pd, "value", pd)
    if raw is None:
        return None
    try:
        return round(float(raw), 2)
    except (TypeError, ValueError):
        return raw


class KostalApiReader:
    def __init__(
        self, host: str, password: str, ac_power_id_override: str | None = None
    ) -> None:
        self._host = host
        self._password = password
        self._session: aiohttp.ClientSession | None = None
        self._client: ApiClient | None = None
        # Erkanntes Modul + ID der AC-Wirkleistung
        self._ac_power_module: str | None = None
        self._ac_power_id: str | None = None
        self._ac_power_id_override = (ac_power_id_override or "").strip() or None
        self.device_info: dict[str, str] = {}
        self.nominal_power_w: float | None = None
        # Alle verfügbaren Prozessdaten, modul-qualifiziert ("modul/id").
        # Wird für Diagnose-Sensor und Options-Flow nach außen gegeben.
        self.available_ids: list[str] = []
        # Rohform: {modul: [ids]}
        self.available_by_module: dict[str, list[str]] = {}
        # Sensordefinitionen, die dieses Gerät tatsächlich bedienen kann.
        # Wird von sensor.py genutzt, um nur passende Entities anzulegen.
        self.sensor_defs: list[ApiSensorDef] = []

    # ── Verbindung ────────────────────────────────────────────────────────

    async def _ensure_client(self) -> ApiClient:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        if self._client is None:
            self._client = ApiClient(self._session, self._host)
        try:
            await self._client.get_me()
        except Exception:  # noqa: BLE001
            await self._client.login(self._password)
        return self._client

    async def async_connect(self) -> None:
        """Login, Geräteinfo lesen, verfügbare IDs und Nennleistung ermitteln."""
        client = await self._ensure_client()

        try:
            version = await client.get_version()
            self.device_info = {
                "hostname": getattr(version, "hostname", self._host),
                "sw_version": getattr(version, "sw_version", ""),
                "api_version": getattr(version, "api_version", ""),
            }
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Geräteinfo nicht lesbar: %s", err)

        await self._discover_ac_power_id(client)
        await self._discover_nominal_power(client)

    # ── Discovery ─────────────────────────────────────────────────────────

    @property
    def ac_power_source(self) -> str | None:
        """Erkannte Quelle der AC-Leistung als "modul/id" (oder None)."""
        if self._ac_power_module and self._ac_power_id:
            return qualify(self._ac_power_module, self._ac_power_id)
        return None

    async def _discover_ac_power_id(self, client: ApiClient) -> None:
        """Ermittelt Modul + ID, unter denen die AC-Wirkleistung geliefert wird."""
        try:
            # get_process_data() nimmt KEIN Modul-Argument – es liefert ein
            # Mapping[modul_id, Iterable[prozessdaten_id]] über ALLE Module.
            all_data = await client.get_process_data()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("ID-Discovery fehlgeschlagen: %s", err)
            return

        by_module = {
            str(module_id): sorted(str(i) for i in ids)
            for module_id, ids in dict(all_data).items()
        }
        self.available_by_module = by_module
        self.available_ids = sorted(
            qualify(module_id, data_id)
            for module_id, ids in by_module.items()
            for data_id in ids
        )

        # Katalog auf das filtern, was dieses Gerät wirklich meldet
        self.sensor_defs = matching_definitions(by_module)

        _LOGGER.info(
            "Verfügbare Prozessdaten-Module: %s – daraus %d bekannte Sensoren",
            ", ".join(f"{m} ({len(i)})" for m, i in sorted(by_module.items())),
            len(self.sensor_defs),
        )
        _LOGGER.debug(
            "Alle verfügbaren Prozessdaten-IDs: %s", ", ".join(self.available_ids)
        )
        unbekannt = sorted(
            set(self.available_ids)
            - {qualify(d.module_id, d.data_id) for d in self.sensor_defs}
        )
        if unbekannt:
            _LOGGER.debug(
                "Prozessdaten ohne Sensordefinition (werden nicht angelegt): %s",
                ", ".join(unbekannt),
            )

        # 1. Manuell konfigurierte ID hat Vorrang
        if self._ac_power_id_override:
            # Override ungültig -> bewusst NICHT auf Auto-Erkennung zurückfallen,
            # sonst bliebe die Fehlkonfiguration unbemerkt.
            self._apply_override(by_module)
            return

        # 2. Bekannte (Modul, ID)-Kandidaten durchprobieren
        for module_id, data_id in AC_POWER_CANDIDATES:
            if data_id in by_module.get(module_id, []):
                self._ac_power_module = module_id
                self._ac_power_id = data_id
                _LOGGER.info(
                    "AC-Leistungs-ID gefunden: %s", qualify(module_id, data_id)
                )
                return

        # 3. Heuristik über alle Module: etwas, das nach AC-Wirkleistung aussieht
        heuristic = [
            qualify(module_id, data_id)
            for module_id, ids in sorted(by_module.items())
            for data_id in ids
            if ("_P" in data_id or data_id.endswith("P"))
            and "Dc" not in data_id
            and "DC" not in data_id
        ]
        _LOGGER.warning(
            "Keine AC-Leistungs-ID aus %s gefunden. Mögliche Kandidaten laut "
            "Namensmuster: %s. Bitte passende ID unter Einstellungen → "
            "Geräte & Dienste → Konfigurieren im Feld 'AC-Leistungs-ID' wählen.",
            [qualify(m, d) for m, d in AC_POWER_CANDIDATES],
            ", ".join(heuristic) or "keine",
        )

    def _apply_override(self, by_module: dict[str, list[str]]) -> bool:
        """Wendet eine manuell konfigurierte AC-ID an. True bei Erfolg."""
        override = self._ac_power_id_override
        if not override:
            return False

        module_id, data_id = split_qualified(override)

        # a) Voll qualifiziert ("devices:local:ac/P")
        if module_id is not None:
            if data_id in by_module.get(module_id, []):
                self._ac_power_module = module_id
                self._ac_power_id = data_id
                _LOGGER.info("AC-Leistungs-ID (manuell konfiguriert): %s", override)
                return True
            _LOGGER.warning(
                "Konfigurierte AC-Leistungs-ID '%s' existiert nicht. Verfügbar: %s",
                override,
                ", ".join(self.available_ids),
            )
            return False

        # b) Nur ID angegeben -> Module in Kandidaten-Priorität, dann alle übrigen
        preferred: list[str] = []
        for mod, _data_id in AC_POWER_CANDIDATES:
            if mod not in preferred:
                preferred.append(mod)
        search_order = preferred + [m for m in sorted(by_module) if m not in preferred]

        for candidate_module in search_order:
            if data_id in by_module.get(candidate_module, []):
                self._ac_power_module = candidate_module
                self._ac_power_id = data_id
                _LOGGER.info(
                    "AC-Leistungs-ID (manuell konfiguriert, Modul automatisch "
                    "ergänzt): %s",
                    qualify(candidate_module, data_id),
                )
                return True

        _LOGGER.warning(
            "Konfigurierte AC-Leistungs-ID '%s' existiert in keinem Modul. "
            "Verfügbar: %s",
            override,
            ", ".join(self.available_ids),
        )
        return False

    async def _discover_nominal_power(self, client: ApiClient) -> None:
        """Liest die Nennwirkleistung des WR (z. B. 7000 W) aus den Settings."""
        for candidate in NOMINAL_POWER_CANDIDATES:
            try:
                result = await client.get_setting_values(MODULE_LOCAL, [candidate])
            except Exception:  # noqa: BLE001
                continue
            raw = result.get(MODULE_LOCAL, {}).get(candidate)
            if raw is None:
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if value > 0:
                self.nominal_power_w = value
                _LOGGER.info(
                    "Nennwirkleistung vom Gerät gelesen: %.0f W (%s)", value, candidate
                )
                return

        _LOGGER.debug(
            "Nennwirkleistung nicht automatisch ermittelbar – "
            "manuelle Eingabe in den Integrations-Optionen nötig."
        )

    # ── Datenabruf ────────────────────────────────────────────────────────

    def _requested_by_module(self) -> dict[str, list[str]]:
        """Baut {modul: [ids]} für den zyklischen Abruf.

        Abgefragt wird alles, wofür es eine Sensordefinition gibt und was
        das Gerät auch meldet – plus die Basiswerte, die die Regelung
        braucht, selbst wenn der zugehörige Sensor deaktiviert ist.
        """
        requested: dict[str, list[str]] = {}

        def add(module_id: str, data_id: str) -> None:
            ids = requested.setdefault(module_id, [])
            if data_id not in ids:
                ids.append(data_id)

        # Basiswerte für die Regelung – immer, unabhängig vom Sensorkatalog
        for data_id in IDS_LOCAL:
            add(MODULE_LOCAL, data_id)
        for data_id in IDS_EVENT:
            add(MODULE_EVENT, data_id)

        # Erkannte AC-Leistungsquelle
        if self._ac_power_module and self._ac_power_id:
            add(self._ac_power_module, self._ac_power_id)

        # Alles, wofür Sensoren existieren
        for definition in self.sensor_defs:
            add(definition.module_id, definition.data_id)

        return requested

    async def async_get_data(self) -> dict[str, Any]:
        client = await self._ensure_client()
        requested = self._requested_by_module()

        async def fetch_all() -> dict[str, dict[str, Any]]:
            results: dict[str, dict[str, Any]] = {}
            for module_id, ids in requested.items():
                res = await client.get_process_data_values(module_id, ids)
                results[module_id] = dict(res.get(module_id, {}))
            return results

        try:
            results = await fetch_all()
        except Exception:  # noqa: BLE001
            # Session evtl. abgelaufen -> einmal neu anmelden und wiederholen
            await client.login(self._password)
            results = await fetch_all()

        data: dict[str, Any] = {}

        # 1. Alle gelesenen Werte unter modul-qualifiziertem Key ablegen.
        #    Das ist der Schlüssel, den die Sensoren verwenden.
        for module_id, werte in results.items():
            for data_id, pd in werte.items():
                data[qualify(module_id, data_id)] = _als_zahl(pd)

        # 2. Basiswerte der Regelung zusätzlich unter der reinen ID
        #    (Rückwärtskompatibilität: Regler und Altsensoren nutzen diese).
        local_data = results.get(MODULE_LOCAL, {})
        for key in IDS_LOCAL:
            data[key] = _als_zahl(local_data.get(key))

        # 3. AC-Wirkleistung unter einheitlichem Key, egal aus welchem Modul
        ac_value: Any = None
        if self._ac_power_module and self._ac_power_id:
            ac_value = _als_zahl(
                results.get(self._ac_power_module, {}).get(self._ac_power_id)
            )
        data["ac_power"] = ac_value

        # 4. Fehlercode als Ganzzahl
        pd_err = results.get(MODULE_EVENT, {}).get("ErrMc")
        data["ErrMc"] = int(pd_err.value) if pd_err is not None else None

        return data

    async def async_test(self) -> dict[str, Any]:
        """Verbindungstest für den Config-Flow.

        Gibt u. a. die erkannte Nennwirkleistung zurück, damit der Flow sie
        als Vorgabewert für die Anlagenleistung anbieten kann.
        """
        await self.async_connect()
        return {
            "device_info": self.device_info,
            "nominal_power_w": self.nominal_power_w,
            "ac_power_id": self.ac_power_source,
            "available_ids": self.available_ids,
        }

    async def async_close(self) -> None:
        if self._client is not None:
            try:
                await self._client.logout()
            except Exception:  # noqa: BLE001
                pass
        if self._session is not None and not self._session.closed:
            await self._session.close()
