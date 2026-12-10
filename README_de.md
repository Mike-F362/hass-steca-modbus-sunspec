# Steca / Kostal SunSpec – Home-Assistant-Integration

[![CI](https://github.com/Mike-F362/hass-steca-modbus-sunspec/actions/workflows/ci.yml/badge.svg)](https://github.com/Mike-F362/hass-steca-modbus-sunspec/actions/workflows/ci.yml)
[![hacs](https://img.shields.io/badge/HACS-custom-41BDF5.svg)](https://hacs.xyz)

> Steca und coolcept sind Marken der Steca Elektronik GmbH, KOSTAL und
> Plenticore Marken der KOSTAL Industrie Elektrik GmbH & Co. KG, SunSpec ist
> eine Marke der SunSpec Alliance. Die Namen dienen ausschließlich der
> Identifikation der Hardware und der Protokolle, mit denen diese Integration
> spricht. Das Projekt ist inoffiziell, steht in keiner Verbindung zu den
> Genannten und wird von ihnen weder unterstützt noch autorisiert. Dieses
> Repository enthält kein Logo; das Integrationssymbol wird separat bei
> [home-assistant/brands](https://github.com/home-assistant/brands) eingereicht.

*English version: [README.md](README.md)*

Home-Assistant-Integration für Steca-Wechselrichter, die SunSpec über Modbus
TCP sprechen und zusätzlich die Kostal-Web-API anbieten – der Steca 7013
(`coolcept-flex`) baut auf der Kostal-Plenticore-Plattform auf, deshalb sind
beide Schnittstellen auf demselben Gerät vorhanden.

Die Integration macht zwei Dinge:

* Sie **liest** alles, was das Gerät hergibt, aus zwei unabhängigen Quellen.
* Sie **regelt** die Wirkleistung dynamisch ab, sodass die tatsächliche
  *Einspeisung* unter einem einstellbaren Anteil der Anlagenleistung bleibt –
  geregelt gegen einen Netz-Leistungssensor, den du in Home Assistant schon
  hast.

## Warum zwei Quellen

| | Modbus TCP (SunSpec) | Web-API (pykoplenti) |
|---|---|---|
| Geschwindigkeit | schnell, Standard 10 s | langsamer, Standard 30 s |
| Liefert | Live-Messwerte, Typenschild, MPP-Tracker | alles davon **plus** sämtliche Statistiken |
| Schreiben | ja – der einzige Weg zur Abregelung | nein (für ein normales Benutzerkonto nur lesend) |

Beide sind optional und werden bei der Einrichtung unabhängig voneinander
geprüft. Auch mit nur einer Quelle lädt die Integration und liefert, was diese
Quelle hergibt. Werte, die es in beiden gibt, ergeben **eine einzige** Entity:
Modbus gewinnt, die Web-API ist der Fallback, und beide werden auf dieselbe
Einheit normiert – ein Quellenwechsel erzeugt also keinen Sprung im Verlauf.

## Installation

Voraussetzung ist Home Assistant **2026.9 oder neuer**: Die Integration prüft
ihre Formulare mit `probatio`, das in dieser Version `voluptuous` abgelöst hat.

### HACS

Dieses Repository als Custom Repository der Kategorie *Integration* hinzufügen,
installieren, Home Assistant neu starten und die Integration unter
**Einstellungen → Geräte & Dienste** hinzufügen.

### Manuell

`custom_components/steca_modbus` in das Verzeichnis
`config/custom_components/` deiner Home-Assistant-Installation kopieren und
neu starten.

## Konfiguration

| Feld | Bedeutung |
|---|---|
| Host | IP des Wechselrichters; gilt für beide Schnittstellen |
| Modbus-Port | üblicherweise 1502 |
| Unit-ID | üblicherweise 71 |
| Web-API-Passwort | das Passwort der Web-Oberfläche. **Leer lassen für reinen Modbus-Betrieb.** |
| Abfrageintervall Modbus | Standard 10 s |
| Abfrageintervall Web-API | Standard 30 s |
| Entity-Umfang | siehe unten |
| Netz-Sensor | ein Leistungssensor in Watt; positiv muss *Einspeisung* bedeuten (es gibt einen Schalter zur Vorzeichenumkehr) |
| Anlagenleistung (Wp) | wird aus dem Typenschild vorbelegt, sofern die Web-API verfügbar ist |

### Entity-Umfang

Das Gerät bietet rund 230 Werte. Wie viele davon aktiv sind, ist eine
Einstellung und lässt sich später ändern, ohne die Integration neu anzulegen:

| Stufe | Aktive Entities |
|---|---|
| `minimal` | Leistungen plus die Entities der Regelung |
| `default` | kuratierte Auswahl; der Rest wird angelegt, aber deaktiviert |
| `all` | alles, was das Gerät meldet, abzüglich dessen, was die offizielle Kostal-Integration bewusst deaktiviert |
| `verbose` | wirklich alles, inklusive Skalierungsfaktor-Registern, Padding und Heartbeats. In UI und Log mit Warnung versehen; nicht für den Dauerbetrieb gedacht |

Entities entstehen nur für Prozessdaten, die das Gerät tatsächlich meldet. Die
Erkennung ist kumulativ: `scb:event/ErrMc` etwa taucht erst auf, nachdem
einmal ein Fehler aufgetreten ist. Deshalb werden einmal gesehene IDs am
Config-Entry gemerkt, statt beim nächsten Neuladen wieder zu verschwinden.

## Abregelung

```
Ziel-Einspeisung [W] = Anlagenleistung [Wp] × Schwelle [%] / 100
```

In jedem Regelzyklus wird der Netz-Sensor gelesen. Wird mehr eingespeist als
das Ziel, wird `WMaxLimPct` des Wechselrichters proportional abgesenkt; fällt
die Einspeisung, wird das Limit wieder angehoben, bis 100 %. Die Anlage darf
also *mehr* als die Schwelle erzeugen, solange der Überschuss im Haus
verbraucht wird – abgeregelt wird nur, was tatsächlich ins Netz flösse.

### Die Schreibsequenz, am Gerät verifiziert

Das hat mehrere Fehlversuche gekostet, deshalb hier präzise. Ermittelt mit
`test_scripts/probe_write.py`:

```
40217  WMaxLimPct     lesen  -> Exception 4 (SERVER DEVICE FAILURE)
40221  WMaxLim_Ena    lesen  -> 0                            (lesbar)

FC6  write(40217, 1)                    -> Exception 2 (ILLEGAL DATA ADDRESS)
FC6  write(40221, 1)   [enable]         -> OK
FC6  write(40217, 1)   [nach enable]    -> OK
FC6  write(40221, 0)   [disable]        -> OK
FC6  write(40217, 100) [Ena == 0]       -> Exception 2
FC16 write(40217, [100])                -> Exception 2
```

1. `WMaxLimPct` ist **nur schreibbar**. Der angezeigte Sollwert kommt deshalb
   aus der Web-API (`LimitEvuRel`), ersatzweise aus dem zuletzt geschriebenen
   Wert.
2. **Erst aktivieren, dann den Prozentwert.** Solange `WMaxLim_Ena` 0 ist,
   weist das Gerät jeden Schreibzugriff auf `WMaxLimPct` zurück.
3. **FC16 wird auf diesen Adressen nicht unterstützt**, nur FC6 funktioniert.
4. Beim Ausschalten wird 100 % geschrieben, *solange noch aktiviert*, danach
   das Flag gelöscht. Das Enable-Register wird vorher gelesen, weil der
   Prozentwert auf einem bereits deaktivierten Gerät abgelehnt wird.

Die beiden Adressen sind **nicht fest verdrahtet**. Der Reader läuft die
SunSpec-Modellkette ab, findet die Position von Modell 123 und leitet
`WMaxLimPct` und `WMaxLim_Ena` aus dessen Datenblock ab. Die oben genannten
Konstanten sind nur ein Rückfall für den Fall, dass die Erkennung das Modell
nicht findet. Welche Adressen tatsächlich benutzt werden und ob sie vom Gerät
oder aus dem Rückfall stammen, steht in den Attributen des Sensors
*Regelungsstatus*.

Leser und Schreiber teilen sich **eine** Modbus-Verbindung hinter einem
gemeinsamen Lock – genau die Bauform, die auch der `modbus`-Hub von Home
Assistant verwendet.

> **Läuft parallel eine YAML-`modbus:`-Automation auf diesen Registern, schalte
> sie ab.** Zwei Regler auf demselben Register vertragen sich nicht.

## Dienste

| Dienst | Zweck |
|---|---|
| `steca_modbus.rediscover` | Startet die Erkennung neu. Neue Entities kommen dazu, verschwundene werden entfernt – ohne die Integration zu löschen und neu anzulegen. |

Dazu gibt es einen Button *Erkennung erneut ausführen*.

## Fehlersuche

Debug-Logging aktivieren:

```yaml
logger:
  default: warning
  logs:
    custom_components.steca_modbus: debug
    pymodbus: debug
```

`pymodbus: debug` protokolliert die tatsächlichen Frames auf der Leitung. Das
ist der schnellste Weg, jede Frage darüber zu klären, was das Gerät annimmt
und was nicht.

Bei Schreibproblemen hilft das eigenständige Probe-Skript: eine einzige
Verbindung, keine Retry-Logik dazwischen, und es schreibt 100 % bei
abgeschalteter Begrenzung – ein erfolgreicher Lauf regelt die Anlage also
nicht ab:

```bash
pip install pymodbus
python test_scripts/probe_write.py --host <inverter-ip> --write
```

Der Diagnose-Sensor **Available process data IDs** listet alle vom Gerät
gemeldeten Prozessdaten modul-qualifiziert auf – in genau der Schreibweise,
die die Option *AC power id* erwartet.

### Wortreihenfolge

Die Modbus-Spezifikation legt die Byte-Reihenfolge *innerhalb* eines 16-Bit-
Registers fest, sagt aber nichts darüber, wie ein 32-Bit-Wert auf zwei Register
verteilt wird. Deshalb unterscheiden sich die Hersteller:

| | Register 0 | Register 1 | |
|---|---|---|---|
| `ABCD` | AB | CD | Big-Endian, von SunSpec vorgeschrieben |
| `CDAB` | CD | AB | die beiden Register vertauscht |

KOSTAL- und Steca-Wechselrichter sind ab Werk auf CDAB eingestellt
(*„little-endian (CDAB) Standard Modbus"*, unter *Einstellungen →
Modbus/Sunspec (TCP)*). **Die Integration beherrscht beides** — du musst am
Gerät nichts umstellen.

Die Erkennung läuft automatisch und stützt sich allein auf die SunSpec-Kennung:

1. Kommt sie mit vertauschten Registern an, arbeitet das Gerät mit CDAB — dann
   werden auch Textfelder zurückgetauscht.
2. Sonst ABCD, wie SunSpec es vorschreibt.

KOSTAL-Register 5, das die Geräteeinstellung meldet, wird bewusst nicht
verwendet. Ein auf CDAB eingestellter Steca 7013 meldet dort CDAB, liefert im
SunSpec-Block aber trotzdem ABCD. Glaubt man dem Register, wird zum Beispiel
aus einem Gesamtertrag von 28.550,8 kWh ein Wert von rund 2,8 Millionen kWh.

Ergebnis und Quelle stehen in den Attributen des Sensors *Available process
data IDs*. Die Option *32-Bit-Wortreihenfolge* überschreibt das — für den Fall,
dass die Erkennung danebenliegt. Das Symptom wären unsinnige Leistungs- oder
Energiewerte bei gleichzeitig plausiblen 16-Bit-Werten.

Eine Variante wird *nicht* korrigiert: `BADC`, vertauschte Bytes innerhalb
jedes Registers. Kein bekanntes Gerät braucht das, und es zu korrigieren wäre
geraten; die Einrichtung scheitert dann mit einer entsprechenden Meldung.

## Andere Geräte

Entwickelt und verifiziert an einem Steca 7013 (`coolcept-flex`), der auf der
KOSTAL-Plenticore-Plattform aufbaut. Alles wird aus der Modellkette des Geräts
abgeleitet, deshalb sollte jeder Wechselrichter mit SunSpec-Modell 123
funktionieren.

Für die KOSTAL-Plattform gibt es einen Beleg aus der Dokumentation statt eines
Hardware-Tests: die Startadressen in *PIKO IQ/PLENTICORE – KOSTAL Interface
description MODBUS (TCP) & SunSpec*, Rev. 2.9, legen Modell 123 an dieselbe
Stelle, woraus sich exakt die beiden am Steca verifizierten Adressen ergeben.
`tests/test_sunspec_discovery.py` bildet diese Kette ab und prüft das Ergebnis.
Ein Plenticore meldet zusätzlich Modell 203, über das die Integration
hinwegläuft, ohne es zu decodieren. **An echter KOSTAL-Hardware ist nichts
davon bestätigt.** Wer eines hat: ein
[Kompatibilitätsbericht](../../issues/new?template=compatibility_report.yml)
ist willkommen — der dafür nötige Scan liest nur.

## Bekannte Einschränkungen

* Die Abregelung braucht SunSpec-Modell 123. Es ist in SunSpec optional; ohne
  es werden gar keine Schreib-Entities angelegt, statt Entities zu hinterlassen,
  die nie funktionieren können.
* Die Web-API ist für ein normales Benutzerkonto nur lesend.
  `Inverter:ActivePowerLimitation` und `ActivePower:ExtCtrl:*` sind `readonly`,
  solange man sich nicht mit Installateurs-Zugangsdaten anmeldet – was
  Garantiefolgen haben kann.
* Standard-SunSpec kennt nur einen Gesamtzähler, keinen Tagesertrag. Dafür
  einen `utility_meter`-Helper oder das Energie-Dashboard verwenden.
* Dies ersetzt keine zertifizierte Lösung zur Einhaltung der Netzanschluss-
  regeln. Die Verantwortung dafür bleibt bei dir.

## Entwicklung

```bash
pip install -r requirements-test.txt
pytest                    # 683 hermetische Unit-Tests, ohne Home Assistant
ruff check .
ruff format --check .
mypy custom_components/
```

`tests/` stubbt Home Assistant, damit die Suite unabhängig von der
installierten Version läuft. `tests_integration/` läuft gegen ein echtes Home
Assistant und braucht Python 3.12+; warum beide getrennt laufen müssen, steht
in [tests/README.md](tests/README.md).

Die Versionshistorie steht in [CHANGELOG.md](CHANGELOG.md) – inklusive der
Diagnosen, die sich unterwegs als falsch herausgestellt haben.

## Danksagung

Entwickelt mit Unterstützung von Claude (Anthropic).

## Lizenz

[MIT](LICENSE). Steca, KOSTAL, Plenticore und SunSpec sind Marken ihrer
jeweiligen Inhaber; dieses Projekt ist inoffiziell und steht in keiner
Verbindung zu ihnen. Siehe [NOTICE](NOTICE).
