# Tests

Zwei getrennte Testebenen:

| Ebene | Verzeichnis | Braucht HA? | Laufzeit |
|---|---|---|---|
| Unit-Tests | `tests/` | nein (HA wird gestubbt) | ~0,3 s |
| Integrationstests | `tests_integration/` | ja (echte HA-Instanz) | ~1,5 s |

## Unit-Tests (schnell, ohne HA)

```bash
pip install -r requirements-test.txt
pytest            # testpaths = tests (siehe pytest.ini)
```

| Datei | Was wird geprüft |
|---|---|
| `test_regulation_math.py` | Reine Regelmathematik: Vorzeichen, Totband, Clamping, Konvergenz, Schwingungsfreiheit, Division durch Null |
| `test_modbus_writer.py` | Schreibsequenz 40217 → 40221, Enable/Disable, Wertebereich, Fehlerbehandlung |
| `test_feedin_controller.py` | Regler-Anbindung: Sensor lesen, Throttling, Fehlertoleranz, Schwellen-Änderung |
| `test_kostal_api.py` | Web-API-Wrapper: **modul-qualifizierte** ID-Discovery, Override, Nennwirkleistung, Abruf des gesamten Sensorkatalogs |
| `test_sunspec.py` | SunSpec-Registerdekodierung: Skalierungsfaktoren, NaN-Sentinels, Wiederholblöcke (Modell 160), Strings |
| `test_sensor_ac_power.py` | Kombinierte Sensoren: **Modbus-Vorrang**, Web-API-Fallback, Einheiten-Normierung, MPPT-Tracker |
| `test_api_sensors.py` | Sensorkatalog: Eindeutigkeit, gültige device/state_class, Abdeckung des echten Geräts, Kernsatz-Umfang |
| `test_imports.py` | Alle Module importierbar; SunSpec-Modelldefinitionen in sich konsistent |

Der Datensatz `REAL_PROCESS_DATA` in `test_kostal_api.py` ist die
**vollständige, echte Modulstruktur des Geräts** aus den Diagnosedaten der
offiziellen Kostal-Integration. `test_api_sensors.py` importiert ihn, damit
Katalogänderungen sofort gegen das reale Gerät geprüft werden.

### Warum die Suite Home Assistant stubbt

`tests/conftest.py` legt Stubs für `homeassistant.*` an und **entfernt dabei
bewusst ein evtl. bereits importiertes echtes Home Assistant** aus
`sys.modules`. So läuft die Suite unabhängig von der installierten
HA-Version. Damit das nicht mit `pytest-homeassistant-custom-component`
kollidiert (das sich als Plugin `homeassistant` automatisch registriert und
autouse-Fixtures mitbringt), deaktiviert die `pytest.ini` im
Wurzelverzeichnis dieses Plugin per `addopts = -p no:homeassistant`.

## Integrationstests (echte Home-Assistant-Instanz)

Nutzt `pytest-homeassistant-custom-component`: startet HA im Speicher, lädt die
Integration über den normalen Config-Entry-Mechanismus, prüft Entity-Registry,
Device-Registry und echte Service-Aufrufe. Web-API und Modbus sind gemockt –
es wird keine Hardware benötigt.

**Aus dem Verzeichnis `tests_integration/` heraus starten**, damit dessen
eigene `pytest.ini` greift (die Wurzel-`pytest.ini` würde das benötigte
Plugin deaktivieren):

```bash
python -m venv .venv-ha
.venv-ha/bin/pip install -r requirements-test-ha.txt
cd tests_integration && ../.venv-ha/bin/pytest -v
```

> **Python >= 3.12 erforderlich.** Die Integration nutzt `DeviceInfo` aus
> `homeassistant.helpers.device_registry` (dorthin verschoben in HA 2023.8)
> und `DeviceInfo.serial_number`. Unter Python 3.10 installiert pip maximal
> HA 2023.7.3 – dann überspringt `tests_integration/conftest.py` die Suite
> mit einer klaren Meldung, statt Dutzende irreführende
> „Platform not found"-Fehler zu produzieren.

| Datei | Was wird geprüft |
|---|---|
| `test_setup.py` | Setup/Unload, Entity- und Device-Registry, Sensorwerte aus der Web-API, WR startet bei 100 %, SunSpec-Sensoren, AC-Fallback |
| `test_regelung.py` | Echte Service-Aufrufe: `number.set_value`, `switch.turn_off`; Drosselung, Totband, Regelungs-Status-Sensor |
| `test_switch_restore.py` | Der Regelungs-Schalter überlebt Modbus-Fehler beim Wiederherstellen und beim Ausschalten |

Der Hilfsmechanismus in `tests_integration/conftest.py` verlinkt die Integration
automatisch in das Testconfig-Verzeichnis von PHCC – kein manueller Schritt nötig.
Der `SunSpecReader` ist dort per autouse-Fixture gemockt, sonst liefen alle
Tests in echte Modbus-Timeouts.

## Regressionstests für gemeldete Bugs

- **„Division durch null" beim Ändern der Abregelgrenze**
  `test_zero_peak_power_raises_regulation_error`,
  `test_peak_power_null_wirft_keine_exception`,
  `test_schwelle_aendern_mit_peak_null_kein_absturz` (E2E)
- **„Abregelung greift nicht"**
  `test_regelung_konvergiert` und `test_regelung_schwingt_nicht` simulieren
  40–50 Regelzyklen einer PV-Anlage; `test_drosselt_bei_ueberschreitung` (E2E)
  prüft den kompletten Weg bis zum Modbus-Write
- **Stiller Sensor-Ausfall**
  `test_kein_absturz_bei_fehlendem_sensor`,
  `test_regelungsstatus_bei_unavailable_sensor` (E2E)
- **0 % muss erlaubt bleiben** (vollständige Abregelung)
  `test_null_prozent_ist_erlaubt` (E2E)
- **Anlagenleistung 0 in bestehender Konfiguration**
  `test_peak_power_null_faellt_auf_nennleistung_zurueck` (E2E) – nutzt die vom
  Gerät gemeldete Nennwirkleistung statt die Regelung lahmzulegen
- **`get_process_data()` ohne Modul-Argument**
  `test_get_process_data_wird_ohne_argument_aufgerufen`
- **`sensor.*_wr_ausgangsleistung_ac` dauerhaft „unbekannt"**
  Die AC-Leistung liegt im Modul `devices:local:ac`, gesucht wurde aber nur
  in `devices:local`. Belegt durch die Diagnosedaten der offiziellen
  Kostal-Plenticore-Integration am selben Gerät.
  `test_echtes_geraet_ac_power_wird_erkannt`,
  `test_echtes_geraet_invout_p_liegt_nicht_in_devices_local`,
  `test_echtes_geraet_hat_keine_alten_kandidaten_in_devices_local`,
  `test_ac_modul_wird_zusaetzlich_abgefragt`,
  `test_ac_power_faellt_auf_sunspec_zurueck` (E2E)
- **Schalter verschwindet aus der Oberfläche**
  `test_schalter_bleibt_wenn_modbus_beim_restore_fehlschlaegt` – ein Modbus-Fehler
  in `async_added_to_hass()` ließ Home Assistant die Entity komplett verwerfen
- **Gerät ohne Namen bei paralleler Plattform-Einrichtung**
  `test_alle_entities_haben_ein_geraet` (E2E) – alle Plattformen liefern
  identische, vollständige `DeviceInfo`
