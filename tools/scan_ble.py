"""Диагностика iDeal LED через BlueZ. Без сопряжения и подключения к устройствам."""
from time import monotonic, sleep
import re
import sys
import dbus

BLUEZ = "org.bluez"
ADAPTER = BLUEZ + ".Adapter1"
DEVICE = BLUEZ + ".Device1"


def describe(device):
    name = str(device.get("Name", ""))
    by_name = re.match(r"^(ISP-|IDL-|ULK-|IDEAL[ -]?LED|WINKISON)", name, re.I)
    for key, data in device.get("ManufacturerData", {}).items():
        raw = bytes(data)
        if ((key == 0x5254 and raw.startswith(b"\x00a")) or
                (key == 0x05D6 and raw.startswith(b"AT"))):
            kind = raw[2] if len(raw) > 2 else None
            variant = "нужна проверка"
            if kind in (0x10, 0x11):
                variant = "TYPE2"
            elif kind in (0x0D, 0x0E, *range(0x18, 0x1D)):
                variant = "TYPE1"
            elif kind in (0x0F, *range(0x12, 0x18)):
                variant = "вне списка поддержки idealLED 0.1.0"
            return (f"{ascii(name[:40]) if by_name else 'по данным производителя'} "
                    f"company=0x{int(key):04X} data={raw[:12].hex(' ')} ({variant})")
    if by_name:
        return f"{ascii(name[:40])} — совпало имя, тип не определён"
    return None


def scan():
    bus = dbus.SystemBus()
    manager = dbus.Interface(bus.get_object(BLUEZ, "/"), "org.freedesktop.DBus.ObjectManager")
    adapters = [(p, i[ADAPTER]) for p, i in manager.GetManagedObjects().items() if ADAPTER in i]
    if not adapters:
        sys.exit("В BlueZ нет контроллера. Проверьте bluetoothctl list и lsusb.")
    path, adapter = next(((p, a) for p, a in adapters if a["Powered"]), adapters[0])
    print(f"{path} Powered={bool(adapter['Powered'])}")
    if not adapter["Powered"]:
        sys.exit("Bluetooth выключен. Включите его в панели рабочего стола и повторите.")
    controller = dbus.Interface(bus.get_object(BLUEZ, path), ADAPTER)
    controller.SetDiscoveryFilter(dbus.Dictionary({"Transport": dbus.String("le")}, signature="sv"))
    seen, matches = set(), {}
    controller.StartDiscovery()
    try:
        print("Сканирую BLE 15 секунд…", flush=True)
        end = monotonic() + 15
        while monotonic() < end:
            for key, interfaces in manager.GetManagedObjects().items():
                device = interfaces.get(DEVICE, {})
                if device.get("Adapter") != path or "RSSI" not in device:
                    continue
                seen.add(key)
                info = describe(device)
                if info:
                    matches[key] = f"{info} RSSI={int(device['RSSI'])} dBm"
            sleep(0.5)
    finally:
        controller.StopDiscovery()
    print(f"Устройств с уровнем сигнала: {len(seen)}. Кандидатов iDeal LED: {len(matches)}.")
    for info in matches.values():
        print(info)


if __name__ == "__main__":
    try:
        scan()
    except dbus.DBusException as exc:
        sys.exit(f"Ошибка BlueZ/D-Bus: {exc.get_dbus_name()} — {exc.get_dbus_message()}")
    except KeyboardInterrupt:
        sys.exit("Сканирование прервано.")
