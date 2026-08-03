import asyncio
import time
from typing import Any

from pymodbus.client import ModbusTcpClient

from sunspec_profiles import sunspec_profiles
# from test_scb_api import print_limit_status, check_curtailment_states, scan_process_data

# === KONFIGURATION ===
INVERTER_IP = "192.0.2.10"  # Bitte mit Ihrer Inverter-IP ersetzen
PORT = 1502  # Steca Standard-Port
SLAVE_ID = 71  # Steca Standard-Unit-ID (wird als device_id genutzt)


# =====================

def scan_sunspec():
    client = ModbusTcpClient(INVERTER_IP, port=PORT)
    if not client.connect():
        print(f"❌ Verbindung zu {INVERTER_IP}:{PORT} fehlgeschlagen.")
        return

    print(f"🔌 Verbunden mit Steca Inverter ({INVERTER_IP}). Starte SunSpec-Strukturscan...")

    # SunSpec startet laut Spezifikation bei Basis-Adresse 40000 (0-basiert)
    # Register 40000-40001 enthalten den "SunS" Magic-String Identifier
    current_register = 40000

    try:
        # Erster Test: Magic String prüfen (Jetzt mit korrekten Keyword-Argumenten)
        res = client.read_holding_registers(address=current_register, count=2, device_id=SLAVE_ID)
        if res.isError():
            # Falls Versatz um 1 existiert, 40001 testen
            current_register = 40001
            res = client.read_holding_registers(address=current_register, count=2, device_id=SLAVE_ID)
            if res.isError():
                print("❌ SunSpec Basis-Identifikator nicht lesbar. Prüfen Sie die Slave-ID!")
                return

        print(f"✨ SunSpec-Struktur erfolgreich bei Register {current_register} erkannt.")

        # Springe hinter den "SunS" Identifier (+2 Register)
        current_register += 2

        while True:
            # Lese die Block-ID (1 Register) und die Block-Länge (1 Register)
            res = client.read_holding_registers(address=current_register, count=2, device_id=SLAVE_ID)
            if res.isError() or not res.registers:
                print(f"⏹️ Ende der lesbaren Registerkette erreicht bei Adresse {current_register}.")
                break

            model_id = res.registers[0]
            model_length = res.registers[1]

            # SunSpec End-Marker ist Modell 0xFFFF (65535) oder Länge 0
            if model_id == 65535 or model_id == 0 or model_length == 0:
                print(f"🏁 SunSpec End-Modell gefunden am Register {current_register}.")
                break

            print(f"📦 Gefunden: [Model ID {model_id}] | Register: {current_register} | Länge: {model_length} Register")

            if model_id == 123:
                print_model(
                    'SunSpec Model 123 (Immediate Controls Model)', 'tabelle_123',
                    client, current_register, model_length)
            if model_id == 103:
                print_model(
                    'SunSpec Model 101, 102, 103 (Inverter Integer Map)', 'tabelle_103',
                    client, current_register, model_length)
            # else:
            # Wir springen um die Länge des aktuellen Modells + 2 Register (für ID und Länge des nächsten Blocks) nach vorne
            current_register += (model_length + 2)
            time.sleep(0.1)  # Kurze Pause zur Entlastung des Inverters

    except Exception as e:
        print(f"❌ Fehler während des Scans: {e}")
    finally:
        client.close()
        print("🔌 Verbindung geschlossen.")


def print_model(model_name, model_key, client: ModbusTcpClient, current_register: int | Any, model_length: int) -> int | Any:
    print("\n" + "=" * 70)
    print(f"🎉 TREFFER: {model_name} lokalisiert!")
    print(f"   -> Start-Adresse des Modells: {current_register}")
    print("=" * 70 + "\n")
    end_model = current_register + model_length + 2

    sunspec_start_register = list(sunspec_profiles[model_key].keys())[0]  # 40344
    offset = sunspec_start_register - current_register
    current_register += 2
    for i in range(model_length):
        next_step = 1
        try:
            res = client.read_holding_registers(address=current_register, count=1, device_id=SLAVE_ID)
            details = sunspec_profiles[model_key].get(current_register + offset)
            if details:
                next_step = details.get('laenge')
                if not res.isError():
                    print(
                        f'- register {i} {current_register} ({current_register + offset}) value: {res.registers[0]} \t\t {details['konstantenname']} \t {details['beschreibung']}')
                else:
                    print(
                        f'- register {i} {current_register} ({current_register + offset}) exception: {res.exception_code} \t\t {details['konstantenname']} \t {details['beschreibung']}')
            else:
                pass
                # print(
                #     f'- register {i} {current_register} ({current_register + offset}) exception: {res.exception_code} \t\t {details['konstantenname']} \t {details['beschreibung']}')
        except Exception as e:
            print(
                f'- register {i} {current_register} ({current_register + offset}) exception: {e} \t\t {details['konstantenname']} \t {details['beschreibung']}')

        current_register += next_step
        if current_register > end_model:
            break

    if current_register != end_model:
        print(f"Model end {end_model} doesn't match current register {current_register}.")
    return current_register

def test_write():
    client = ModbusTcpClient(INVERTER_IP, port=PORT)
    if not client.connect():
        print(f"❌ Verbindung zu {INVERTER_IP}:{PORT} fehlgeschlagen.")
        return

    print(f"🔌 Verbunden mit Steca Inverter ({INVERTER_IP}). Starte SunSpec-Strukturscan...")

    # SunSpec startet laut Spezifikation bei Basis-Adresse 40000 (0-basiert)
    # Register 40000-40001 enthalten den "SunS" Magic-String Identifier
    write_register(client, 40217, 100)
    write_register(client, 40218, 50)
    write_register(client, 40219, 50)
    write_register(client, 40220, 50)
    write_register(client, 40221, 0)


def write_register(client: ModbusTcpClient, current_register: int, value: int):
    client.write_register(current_register, value, device_id=SLAVE_ID)
    res = client.read_holding_registers(current_register, device_id=SLAVE_ID)
    if res.isError() or not res.registers:
        print(
            f'- register {current_register} exception: {res.exception_code}')
    else:
        print(
            f'- register {current_register} value: {res.registers[0]} ')


if __name__ == "__main__":
    # test_write()
    scan_sunspec()
    # for i in range(10):
    #     asyncio.run(scan_process_data())
    #     asyncio.run(print_limit_status())
    #     time.sleep(1)
