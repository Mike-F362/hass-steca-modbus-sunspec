# Steca 7013 – Custom Integration für Home Assistant (Standard-SunSpec über Modbus TCP)

Custom Integration für Home Assistant, die deinen Steca-Wechselrichter per
Modbus TCP ausliest **und** die Wirkleistung dynamisch so begrenzt, dass die
tatsächliche **Netzeinspeisung** nicht über eine konfigurierbare Schwelle
(Standard 70 %) deiner installierten Anlagenleistung steigt – geregelt
anhand deines vorhandenen Netz-Sensors in Home Assistant.

## v1.9.0 – Der Schreibpfad, endlich am Gerät verifiziert

`test_scripts/probe_write.py` hat die Frage beantwortet. Ergebnis am Gerät:

```
40217  WMaxLimPct     lesen  -> exception 4 (SERVER DEVICE FAILURE)
40221  WMaxLim_Ena    lesen  -> 0                            (lesbar)

FC6  write(40217, 1)                    -> exception 2 (ILLEGAL DATA ADDRESS)
FC6  write(40221, 1)   [enable]         -> OK
FC6  write(40217, 1)   [nach enable]    -> OK
FC6  write(40221, 0)   [disable]        -> OK
FC6  write(40217, 100) [Ena == 0]       -> exception 2
FC16 write(40217, [100])                -> exception 2
```

Daraus vier belastbare Regeln — keine Vermutungen mehr:

1. **`WMaxLimPct` ist reines Schreibregister.** Lesen schlägt immer fehl.
   Der angezeigte Sollwert kommt deshalb aus der Web-API (`LimitEvuRel`),
   ersatzweise aus dem zuletzt geschriebenen Wert.
2. **Erst `Ena`, dann Prozent.** Solange `WMaxLim_Ena` 0 ist, weist das Gerät
   jeden Schreibzugriff auf `WMaxLimPct` mit ILLEGAL DATA ADDRESS ab. Genau
   das war der Fehler: die Integration schrieb bisher **erst** den Sollwert
   und **dann** das Enable-Flag — also immer in der falschen Reihenfolge.
3. **FC16 geht hier nicht.** Write Multiple Registers wird auf diesen
   Adressen grundsätzlich abgewiesen. Der ganze Strategie-Apparat aus v1.8.1
   ist wieder raus, es bleibt FC6.
4. **Abschalten braucht Sorgfalt.** Erst 100 % schreiben (nur gültig, solange
   noch aktiviert), dann das Flag löschen. Ist bereits deaktiviert, würde der
   100-%-Schreibzugriff eine Exception werfen — deshalb wird vorher das
   Enable-Register gelesen, das ja lesbar ist.

Damit sind auch meine beiden Fehldiagnosen vom Tisch: weder war Modell 123
ein Stub, noch lag es an zwei Verbindungen. Es war schlicht die Reihenfolge.
Die gemeinsame Verbindung aus v1.8.2 bleibt trotzdem — sie ist richtig, nur
war sie nicht die Ursache.

### Debugging: PyCharm 2026 nutzt jetzt debugpy

PyCharm 2026.1 hat eine neue Debug-Engine auf Basis von **debugpy** bekommen
(*Settings | Python | Debugger | Debugger mode*) samt neuer
Run-Konfiguration **„Attach to DAP"**. Der Umweg über `pydevd-pycharm` mit
seiner Build-Nummern-Pinnerei entfällt damit — alles dazu ist wieder aus dem
Integrationscode entfernt.

Setup: `docker-compose.yml` startet HA unter `debugpy` auf Port 5678 (jetzt
veröffentlicht), das Dockerfile installiert nur noch `debugpy`. In PyCharm
Debugger-Mode auf debugpy stellen, „Attach to DAP" auf `localhost:5678`, und
die Pfade mappen:

```
<Projekt>/custom_components/steca_modbus_integration/custom_components
    ->  /config/custom_components
```

Für das Debuggen des Starts selbst `--wait-for-client` hinter
`--listen 0.0.0.0:5678` ergänzen.

## v1.8.2 – Eine gemeinsame Modbus-Verbindung (behebt die Schreibfehler)

Deine funktionierende Automation war der entscheidende Hinweis:

```yaml
action: modbus.write_register
data: {hub: steca_1502, slave: 71, address: 40217, value: "{{ ziel_pct }}"}
```

Gleiche Adresse, gleicher Slave, gleiches FC6 — und es geht. Damit war klar:
weder Register noch Funktionscode noch Unit-ID sind das Problem.

Der Vergleich mit `homeassistant/components/modbus/modbus.py` zeigt, dass HA
denselben Request absetzt (`write_register(address, value=…, device_id=…)`,
Standard-SOCKET-Framer). Der Unterschied lag in der **Verbindung**: Diese
Integration öffnete **zwei** Modbus-Sessions — eine im `SunSpecReader`, eine
im `ModbusWriter` — plus deine YAML-Hub als dritte. HAs Hub hält bewusst
**einen** Client hinter **einem** Lock und serialisiert alles.

Die SCB des Wechselrichters verträgt das offenbar nicht: Die Lesevorgänge auf
der ersten Verbindung liefen weiter, die Schreibvorgänge auf der zweiten
wurden mit ILLEGAL DATA ADDRESS abgewiesen. Das erklärt auch, warum genau die
Sollwert-Register betroffen schienen — sie sind die einzigen, auf die
überhaupt geschrieben wurde.

**Behebung:** Neues `modbus_hub.py` nach dem Vorbild von HAs `ModbusHub` —
ein Client, ein Lock, alle Anfragen serialisiert, dazu HAs
Verbindungsparameter (`timeout=5`, `retries=3`) statt der pymodbus-Defaults.
`SunSpecReader` und `ModbusWriter` teilen sich diese eine Verbindung.

Der FC16-Fallback und die Strategie-Erkennung aus v1.8.1 bleiben als
Absicherung erhalten, sollten jetzt aber gar nicht mehr greifen — beim ersten
Schreibversuch dürfte FC6 direkt durchgehen.

> **Hinweis zu deiner YAML-Hub:** Wenn die Integration die Abregelung
> übernimmt, solltest du die Automation abschalten. Sonst schreiben zwei
> Regler gegeneinander auf dasselbe Register, und die zusätzliche Session ist
> genau das, was hier den Ärger gemacht hat.

## v1.8.1 – Schreibpfad der Abregelung: Diagnose statt Dauerfehler

### Der Befund

Die Regelung schrieb im Betrieb dauerhaft Fehler ins Log:

```
Register 40217=97 → ExceptionResponse(dev_id=71, function_code=134, exception_code=2)
```

`function_code 134` = `0x86` = Fehlerantwort auf **FC6** (Write Single Register),
`exception_code 2` = **ILLEGAL DATA ADDRESS**.

Dazu passt ein Befund aus dem ursprünglichen Registerscan: **genau die drei
Sollwert-Register** von SunSpec-Modell 123 sind nicht lesbar
(`exception 4` = SERVER DEVICE FAILURE), während alle Nachbarregister
desselben Modells sauber lesen:

| Register | Feld | Lesen | Schreiben |
|---|---|---|---|
| 40216 | `Conn` | 1 | – |
| **40217** | **`WMaxLimPct`** | **exception 4** | **exception 2** |
| 40221 | `WMaxLim_Ena` | 1 | – |
| 40222 | `OutPFSet` | exception 4 | – |
| 40227 | `VArWMaxPct` | exception 4 | – |

Unterschiedliche Fehlercodes für Lesen und Schreiben auf derselben Adresse
sprechen dafür, dass die Adresse bekannt, aber **auf diesem Weg** nicht
beschreibbar ist. Die plausibelsten Ursachen, in dieser Reihenfolge:

1. Das Gerät verlangt **FC16** (Write Multiple Registers) statt FC6.
2. Das Gerät verlangt, dass die **ganze Control-Gruppe atomar** geschrieben
   wird (Sollwert + Fenster + Rückfall + Rampe + Enable in einer Transaktion).
3. Modell 123 ist auf dieser Firmware ein reiner **Kompatibilitäts-Stub**.

### Was diese Version ändert

**Der Writer rät nicht mehr.** `modbus_writer.py` probiert der Reihe nach
FC6 → FC16 → atomares FC16-Blockschreiben, merkt sich die erste akzeptierte
Strategie und nutzt fortan nur noch diese. Erst wenn alle scheitern, gilt der
Schreibpfad als nicht unterstützt (`WriteNotSupported`).

**Kein Log-Spam mehr.** Bisher wurde jeder Regelzyklus (~12 s) erneut
versucht und ein vollständiger Traceback geschrieben. Jetzt:

- exponentieller Backoff von 30 s bis 15 min zwischen Fehlversuchen,
- vollständiger Traceback genau einmal, danach kompakte Warnungen,
- bei `WriteNotSupported` wird die Abregelung dauerhaft stillgelegt statt
  endlos zu retryen.

**Ehrlicher Status.** Der Sensor „Regelungs-Status" behauptete „100 % → 97 %",
obwohl nichts geschrieben wurde. Er zeigt jetzt den Fehler, die Anzahl
aufeinanderfolgender Fehlversuche und die Zeit bis zum nächsten Versuch. Neue
Attribute: `schreibfehler_in_folge`, `schreiben_moeglich`, `schreibstrategie`.
`aktuelles_wr_limit_pct` ist und bleibt der zuletzt **erfolgreich
geschriebene** Wert — das Register ist nicht lesbar.

### Was du tun musst: den echten Schreibpfad ermitteln

Welche der drei Ursachen zutrifft, lässt sich nur am Gerät klären. Dafür gibt
es `test_scripts/probe_write.py`:

```bash
pip install pymodbus
python test_scripts/probe_write.py --host 192.0.2.10           # nur lesen
python test_scripts/probe_write.py --host 192.0.2.10 --write   # probieren
```

Das Skript sucht Modell 123, zeigt den Ist-Zustand und probiert dann
FC6, FC16, Blockschreiben und die Reihenfolge „erst Enable, dann Sollwert"
durch. Geschrieben wird standardmäßig **100 % bei ausgeschalteter
Begrenzung** — ein erfolgreicher Test drosselt die Anlage also nicht.

Am Ende steht eine Zeile wie `Accepted write strategies: fc16_single`.
Schick mir die, dann kann die Integration fest darauf gesetzt werden.

### Falls gar nichts geht

Dann ist Modell 123 ein Stub und Abregelung über SunSpec ist auf diesem Gerät
nicht möglich. Die verbleibenden Wege, beide **nicht** über SunSpec:

- **Web-API mit Installateursrechten.** Laut deinen Diagnosedaten läuft die
  API-Sitzung als `role='USER'`; damit sind `Inverter:ActivePowerLimitation`
  und alle `ActivePower:ExtCtrl:*` **readonly**. Mit Master-Key und Service-Code
  werden sie üblicherweise schreibbar. Achtung: Installateurzugang kann
  Gewährleistungsfolgen haben.
- **RSE-Digitaleingänge** (Rundsteuerempfänger) am Wechselrichter — der
  klassische, zertifizierte Weg für Netzbetreibervorgaben.

## v1.7.0 – Vollständiger Sensorumfang, Modbus-Vorrang, getrennte Intervalle

### Alle Prozessdaten der Kostal-Integration verfügbar

Die Integration legt jetzt Sensoren für **alle Prozessdaten** an, die das
Gerät meldet – derselbe Umfang wie die offizielle „Kostal Plenticore"-
Integration: Energie je String und Zeitraum (Tag/Monat/Jahr/Gesamt),
Netzeinspeisung, Hausverbrauch nach Quelle, Autarkie, Eigenverbrauchsquote,
CO₂-Einsparung, Phasenwerte, Update- und Portalstatus.

Wie dort ist nach der Einrichtung nur ein **Kernsatz aktiv**; der Rest ist
angelegt, aber deaktiviert und in Home Assistant unter „deaktivierte
Entitäten" per Klick zuschaltbar. Das hält Entitätenliste und Recorder-Last
klein, ohne Werte zu verstecken.

Auf deinem Gerät (laut Diagnosedaten und Registerscan) ergibt das:

| Kategorie | angelegt | davon aktiv |
|---|---:|---:|
| Kombiniert (Modbus + Web-API) | 19 | 10 |
| Nur Web-API | 108 | 16 |
| Nur SunSpec | 98 | 12 |
| Regelung/Diagnose | 4 | 3 |
| **Summe** | **229** | **41** |

Sensoren entstehen ausschließlich für Prozessdaten, die die Discovery
tatsächlich gemeldet hat. PV3 und Batterie fehlen an deinem Gerät – dafür
werden folglich auch keine Entities angelegt (kein „unavailable"-Rauschen).

### Modbus hat Vorrang

Werte, die es in **beiden** Quellen gibt (AC-Leistung, DC-Leistung,
Frequenz, Spannungen, Ströme, Leistungsfaktor, DC-Strings, Gesamtertrag),
erzeugen nur **eine** Entity statt zweier konkurrierender. Vorrang hat
SunSpec/Modbus; die Web-API ist Rückfallebene, falls ein Modell fehlt oder
ein Register keinen Wert liefert.

Beide Quellen werden auf dieselbe Einheit normiert (z. B. Gesamtertrag: Wh →
kWh aus beiden Pfaden), damit ein Quellenwechsel keinen Sprung im Verlauf
erzeugt. Die Attribute zeigen jederzeit beide Rohwerte:

```yaml
quelle: SunSpec Modbus, Modell 103
vorrang: Modbus/SunSpec
wert_modbus: 3400
wert_web_api: 3428.0
```

Nicht überlappende Werte bleiben eigenständig: Statistiken gibt es nur über
die Web-API, Temperaturen/Ereignisfelder/Typenschild nur über SunSpec.

### Getrennte Abfrageintervalle

Zwei unabhängige Coordinator mit eigenen Intervallen:

| Quelle | Standard | Begründung |
|---|---|---|
| Modbus/SunSpec | **10 s** | günstiger Registerblock, liefert die schnellen Messwerte |
| Web-API (pykoplenti) | **30 s** | REST-Aufrufe je Modul, überwiegend träge Statistikwerte |

Beide sind im Einrichtungsdialog und nachträglich unter *Konfigurieren*
einstellbar. Bestehende Konfigurationen ohne den neuen Schlüssel bekommen
automatisch die 30 s – ein Reload genügt, keine Neueinrichtung nötig.

## v1.6.0 – Zusammenführung + Fix „WR Ausgangsleistung AC unbekannt"

Diese Version führt zwei Entwicklungsstände zusammen:

- **Regelung, Tests, Diagnose** (aus `steca_modbus_integration_11`):
  Regelmathematik in `regulation_math.py`, gemeinsame Geräteinfo in
  `device.py`, Regelungs-Status-Sensor, Unit- und HA-Integrationstests.
- **Vollständige SunSpec-Registerauswertung** (aus
  `steca_modbus_integration_8`): `sunspec_models.py` + `modbus_reader.py`,
  siehe Abschnitt „Zusätzliche SunSpec-Register-Sensoren".

### Behobener Fehler: `sensor.*_wr_ausgangsleistung_ac` blieb „unbekannt"

**Ursache.** Die Kostal/Steca-Web-API gruppiert Prozessdaten in *Module*.
Die AC-Ausgangsleistung liegt im Modul `devices:local:ac` – die Integration
hat aber ausschließlich `devices:local` nach `InvOut_P` / `Inverter:P_AC`
durchsucht. Dort existiert keiner dieser Namen, die Erkennung schlug still
fehl und der Sensorwert blieb `None`.

Belegt durch die Diagnosedaten der parallel eingerichteten offiziellen
„Kostal Plenticore"-Integration am selben Gerät
(`data.client.available_process_data`):

| Modul | Enthält u. a. |
|---|---|
| `devices:local` | `Dc_P`, `Grid_P`, `LimitEvuAbs`, `LimitEvuRel`, `Home_P`, `Inverter:State` – **kein** `InvOut_P` |
| `devices:local:ac` | **`P`**, **`InvOut_P`**, `InvIn_P`, `L1_P`…`L3_P`, `Frequency`, `CosPhi` |
| `devices:local:pv1/pv2` | `I`, `P`, `U` |
| `scb:event` | `ErrMc`, `ErrSFH`, `Event:ActiveErrorCnt` |

**Behebung.** Discovery, Kandidatenliste und der zyklische Datenabruf sind
jetzt durchgängig modul-qualifiziert (Schreibweise `modul/id`, z. B.
`devices:local:ac/P`). Bevorzugt wird `devices:local:ac/P` – dasselbe Paar,
das die offizielle Home-Assistant-Integration `kostal_plenticore` als
„AC Power – output power of the inverter" verwendet; `InvOut_P` im selben
Modul dient als Alternative für abweichende Firmwares.

**Zusätzliche Absicherung.** Der Sensor hat jetzt zwei voneinander
unabhängige Quellen: primär die Web-API, ersatzweise SunSpec-Modell 103
Feld `W` über Modbus TCP. Das Attribut `quelle` am Sensor zeigt, welcher
Pfad den aktuellen Wert geliefert hat, `verwendete_id` die konkret erkannte
Prozessdaten-ID.

**Manuelle Übersteuerung.** Unter *Einstellungen → Geräte & Dienste →
Konfigurieren* ist „AC-Leistungs-ID" jetzt eine Auswahlliste aller vom Gerät
gemeldeten Prozessdaten (statt eines freien Textfelds). Der Diagnose-Sensor
„Verfügbare Prozessdaten-IDs" zeigt dieselbe Liste inklusive Modulzuordnung;
sein State ist die erkannte Quelle.

## Versionshistorie (wichtig für Verständnis)

- **v0.1 - v0.2**: Erste Annahme war, dass der Steca 7013 die proprietäre
  KOSTAL-Registertabelle (Float-Register) spricht, da das Gerät vermutlich
  auf derselben Hardware-Plattform wie KOSTAL PIKO IQ / PLENTICORE basiert.
  Ein Verbindungstest beim Nutzer hat das **widerlegt**.
- **v0.3 (aktuell)**: Das Gerät implementiert tatsächlich **Standard-
  SunSpec** (offener, herstellerübergreifender Modbus-Informationsmodell-
  Standard, siehe sunspec.org). Bestätigt durch eine bereits funktionierende
  Modbus-YAML-Konfiguration des Nutzers (int16-Werte + separates Scale-
  Factor-Register, klassischer SunSpec-Aufbau). Die Integration wurde
  komplett auf SunSpec-Dekodierung umgestellt und sucht die relevanten
  Modell-Adressen jetzt automatisch per Scan, statt sie fest anzunehmen.

## Funktionsweise: SunSpec-Modellkette

```
40000-40001:  "SunS"-Marker
40002:        Modell-ID = 1 (Common Block: Hersteller, Modell, Seriennummer)
40003:        Länge des Common Block
40004...:     Common-Block-Daten
40070:        Modell-ID = 101/102/103 (Inverter-Modell: AC/DC-Leistung, ...)
40071:        Länge des Inverter-Modells
40072...:     Inverter-Modell-Daten
...:          ggf. weitere Modelle, u. a. optional Modell 123
              ("Immediate Controls" - enthält WMaxLimPct, das Register zur
              Wirkleistungsbegrenzung)
...0xFFFF:    Ende der Modellkette
```

Die Integration läuft diese Kette beim Verbindungstest und bei jedem Start
automatisch ab (`discover_models`) und merkt sich die gefundenen Adressen -
dadurch ist sie robust gegenüber leicht abweichenden Modellketten
(verschiedene Geräte können unterschiedliche/zusätzliche Modelle haben).

**Wichtige Einschränkung:** Modell 123 (Immediate Controls), das für das
*Schreiben* der Wirkleistungsbegrenzung benötigt wird, ist in SunSpec
**optional**. Implementiert dein Gerät es nicht, funktionieren alle
Lesewerte (AC/DC-Leistung, Ertrag, Temperatur, Status) trotzdem - nur die
automatische Regelung kann dann nichts schreiben. Die Integration erkennt
das automatisch, loggt eine Warnung, und markiert die betroffenen
Schreib-Entities (Schalter, manuelles Leistungs-Limit) als "nicht verfügbar"
statt eine Fehlfunktion vorzutäuschen.

## ⚠️ Wichtig, bitte zuerst lesen

1. Integration installieren, **SunSpec-Basisadresse** im Setup-Dialog
   angeben (Standard 40000 - bei den meisten Direktanschlüssen korrekt;
   nur bei Gateways mit abweichender Konvention ändern).
2. Beim Verbindungstest wird sofort geprüft, ob ein Common Block (Modell 1)
   und ein Inverter-Modell (101/102/103) gefunden werden - schlägt das fehl,
   bricht die Einrichtung mit einer aussagekräftigen Fehlermeldung ab.
3. Sensoren beobachten (AC-Leistung, DC-Leistung, Status) und mit dem
   WR-Display vergleichen, bevor du dich auf die automatische Regelung
   verlässt.
4. Prüfe in den Logs, ob "Control-Modell 123 gefunden" geloggt wird. Falls
   nicht: Die automatische Regelung kann auf deinem Gerät nicht schreiben
   (siehe oben) - die Integration funktioniert dann nur lesend.

## Funktionsprinzip der dynamischen Einspeisegrenze

```
Ziel-Einspeisegrenze [W] = installierte Anlagenleistung [Wp] × Einspeisegrenze [%] / 100
```

Alle paar Sekunden (konfigurierbar) wird dein Netz-Sensor ausgelesen. Speist
du gerade mehr ein als die Ziel-Einspeisegrenze, wird das WMaxLimPct-
Register (SunSpec Modell 123) proportional reduziert. Sinkt die Einspeisung
wieder, wird das Limit schrittweise wieder angehoben (bis maximal 100 %).
Dadurch darf die Anlage **mehr als die Schwelle ihrer Nennleistung
produzieren**, solange der Überschuss selbst verbraucht wird - gedrosselt
wird nur, was tatsächlich ins Netz fließen würde.

## Installation

1. Ordner `custom_components/steca_modbus` in dein Home-Assistant
   `config/custom_components/` Verzeichnis kopieren.
2. Home Assistant neu starten.
3. Einstellungen → Geräte & Dienste → Integration hinzufügen → "Steca
   Wechselrichter (Modbus TCP)" suchen.
4. Schritt 1: IP-Adresse, Port (Standard 1502), Unit-ID (Standard 71),
   SunSpec-Basisadresse (Standard 40000), Abfrageintervall.
5. Schritt 2: deinen Netz-Sensor auswählen (Leistung in Watt; Vorzeichen ggf.
   per Schalter "umkehren", sodass **positiv = Einspeisung ins Netz**
   bedeutet), installierte Anlagenleistung in Wp, Einspeisegrenze (Standard
   70 %, später live im Dashboard änderbar), Totzone, Regler-Verstärkung,
   Minimal-Limit, Regelzyklus.

## Voraussetzungen

- Home Assistant installiert automatisch `pymodbus>=3.7.0,<4.0.0` (siehe
  `manifest.json`). Diese Version ist erforderlich, da pymodbus den
  Verbindungsparameter ab 3.7 von `slave` auf `device_id` umbenannt hat -
  die Integration nutzt durchgehend die neue Schreibweise.

## Erzeugte Entities

- `sensor.*_ac_leistung`, `*_dc_leistung`, `*_netzfrequenz`,
  `*_gesamtertrag`, `*_kuhlkorpertemperatur`, `*_wechselrichter_status`
- `sensor.*_aktuelles_leistungs_limit_register` – aktueller Wert von
  WMaxLimPct (nur verfügbar, falls Modell 123 gefunden wurde)
- `sensor.*_ziel_einspeisegrenze` – berechneter Soll-Wert in Watt
- `sensor.*_aktuelle_netzleistung_normalisiert` – zuletzt vom Regler
  verwendeter, vorzeichenkorrigierter Netzwert
- `number.*_einspeisegrenze_abregelungsschwelle` – **die Abregelungsschwelle
  selbst (Standard 70 %), direkt im Dashboard einstellbar.** Änderungen
  wirken sofort (kein Reload der Integration) und bleiben über HA-Neustarts
  erhalten.
- `number.*_leistungs_limit_manuell` – manuelles Override des WMaxLimPct-
  Registers (nur verfügbar, falls Modell 123 gefunden wurde; nur wirksam,
  solange der Schalter unten AUS ist)
- `switch.*_dynamische_70_regelung` – Regelung ein/aus (nur verfügbar, falls
  Modell 123 gefunden wurde)

## Zusätzliche SunSpec-Register-Sensoren

Über die Web-API-Sensoren hinaus liest die Integration **alle Register der
beim Start per SunSpec-Registerscan gefundenen Modelltabellen** direkt per
Modbus TCP (eigener Coordinator, siehe `modbus_reader.py` /
`sunspec_models.py`). Sensoren entstehen nur für Modelle, die dein Gerät
tatsächlich meldet – fehlt ein Modell, gibt es dafür auch keine
„nicht verfügbar"-Entities.

| Modell | Inhalt | Standard |
|---|---|---|
| 1 (Common) | Hersteller, Modell, Firmware, Seriennummer – füllt zusätzlich die Geräteinfo | Diagnose |
| 103 (Inverter, 3-phasig) | AC-Strom/-Spannung je Phase, Wirk-/Schein-/Blindleistung, Frequenz, Leistungsfaktor, Gesamtertrag, DC-Werte, Temperaturen, Status | aktiv |
| 120 (Nameplate) | Typenschildwerte (Nennleistung etc.) | Diagnose |
| 160 (Multiple MPPT) | pro MPP-Tracker: DC-Strom/-Spannung/-Leistung/-Temperatur/-Status | aktiv |
| 802 (Battery) | vollständig implementiert, aber **standardmäßig deaktiviert** – der Steca 7013 hat keinen Speicher, der Block ist nur ein Kompatibilitäts-Platzhalter mit NaN-Werten | aus |

Das inhaltsgleiche Float-Modell 113 wird bewusst **nicht** zusätzlich als
Sensoren angelegt (sonst gäbe es jeden Messwert doppelt). Modell 123
(Immediate Controls) bleibt ausgespart – das ist der bestehende, empirisch
Schreibpfad (`modbus_writer.py`, Register 40217/40221 — siehe v1.8.1) und am
Gerät ohnehin nicht zuverlässig lesbar.

Scheitert der Registerscan komplett (Gerät kurz nicht erreichbar), fehlen
nur diese Zusatzsensoren – Web-API-Sensoren und die Abregelung laufen
unbeeinflusst weiter. Nicht implementierte oder NaN-liefernde Einzelregister
werden als „nicht verfügbar" markiert statt Fantasiewerte anzuzeigen.

## Kein Tagesertrag-Sensor mehr

Standard-SunSpec kennt nur einen kumulativen Gesamtertrag-Zähler (`WH`,
lifetime energy), keinen separaten Tagesertrag. Nutze dafür HA-Bordmittel:
einen `utility_meter`-Helfer auf Basis von `sensor.*_gesamtertrag`, oder das
Energie-Dashboard, das aus dem `total_increasing`-Zähler automatisch
Tageswerte berechnet.

## Bekannte Einschränkungen

- Modell 123 ist optional in SunSpec - manche Geräte implementieren nur
  Lesewerte, kein Schreiben der Begrenzung. Wird automatisch erkannt.
- Die genauen Offsets innerhalb von Modell 123 (insbesondere `WMaxLim_SF`,
  ein eventueller Scale-Factor für WMaxLimPct) sind je nach Hersteller nicht
  zu 100 % einheitlich dokumentiert. Schlägt das Lesen von WMaxLimPct fehl
  (z. B. "Server Device Failure"), deaktiviert die Integration die
  automatische Regelung für diese Sitzung selbstständig und loggt eine
  Warnung - alle anderen Lesewerte (AC/DC-Leistung, Ertrag, Temperatur,
  Status) funktionieren davon unbeeinflusst weiter. Das Setup schlägt in
  diesem Fall NICHT mehr fehl.
- Diese Integration ersetzt keine fest verdrahtete/zertifizierte
  EEG-Konformitätslösung. Du bleibst verantwortlich für die Einhaltung der
  netzbetreiberseitigen Vorgaben.
