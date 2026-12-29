#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wiiu_gyro_bridge.py — DSU (cemuhook) мост для гироскопа Nintendo Switch -> Cemu.

Запуск:  python wiiu_gyro_bridge.py
Cemu (второй <controller> с <api>DSUClient</api>) подключается к 127.0.0.1:26760,
скрипт switch_gyro_client.py на Switch шлёт JSON по UDP на порт 26761.

Кнопки/стики остаются на DirectInput (виртуальный Xbox от Sunshine); этот мост
отдаёт Cemu только motion (accel в g, gyro в °/с). Флаги:
  --patch-cemu  добавить DSU-контроллер в %APPDATA%\\Cemu\\controllerProfiles\\controller0.xml
  --simulate    тестовый режим без Switch (вращение)
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import socket
import struct
import sys
import time
import zlib
from pathlib import Path

DSU_PORT = 26760
MOTION_PORT = 26761
VERSION = 1001
MAGIC_CLIENT = b"DSUC"
MAGIC_SERVER = b"DSUS"
MSG_VERSION = 0x100000
MSG_INFO = 0x100001
MSG_DATA = 0x100002
MAC = b"\x01\x02\x03\x04\x05\x06"


def pack_msg(uid: int, msg_type: int, payload: bytes) -> bytes:
    """DSU packet: magic(4) ver(2) size(2) crc(4) uid(4) type(4) payload."""
    total = 20 + len(payload)
    pkt = bytearray(struct.pack("<4sHHIII", MAGIC_SERVER, VERSION, total - 16, 0, uid, msg_type))
    pkt += payload
    crc = zlib.crc32(bytes(pkt)) & 0xFFFFFFFF
    struct.pack_into("<I", pkt, 8, crc)
    return bytes(pkt)


def port_info(index: int, connected: bool) -> bytes:
    state = 2 if connected else 0
    return struct.pack("<BBBB6sBB", index & 0xFF, state, 3, 2, MAC, 5, 1 if connected else 0)


def data_response(index: int, packet_index: int, ts_us: int, accel, gyro) -> bytes:
    info = port_info(index, True)
    data = struct.pack(
        "<I4B4B4B4B4B6s6sQ3f3f",
        packet_index,
        0, 0, 0, 0,              # state1, state2, ps, touch
        128, 128, 128, 128,      # lx, ly, rx, ry
        0, 0, 0, 0,              # dpad left/down/right/up
        0, 0, 0, 0,              # square/cross/circle/triangle
        0, 0, 0, 0,              # r1, l1, r2, l2
        b"\0" * 6, b"\0" * 6,    # touchpads
        ts_us,
        float(accel[0]), float(accel[1]), float(accel[2]),
        float(gyro[0]), float(gyro[1]), float(gyro[2]),
    )
    return info + data


class Motion:
    def __init__(self):
        self.accel = (0.0, 0.0, 0.0)
        self.gyro = (0.0, 0.0, 0.0)
        self.updated = 0.0

    def set(self, d: dict) -> None:
        self.accel = (float(d.get("ax", 0.0)), float(d.get("ay", 0.0)), float(d.get("az", 0.0)))
        self.gyro = (float(d.get("gx", 0.0)), float(d.get("gy", 0.0)), float(d.get("gz", 0.0)))
        self.updated = time.monotonic()

    def get(self, simulate: bool):
        if simulate:
            t = time.monotonic()
            return ((0.0, 0.0, 1.0), (30.0 * __import__("math").sin(t * 2.0), 0.0, 0.0))
        if self.updated and time.monotonic() - self.updated > 2.0:
            return ((0.0, 0.0, 1.0), (0.0, 0.0, 0.0))
        return (self.accel, self.gyro)


def run_bridge(simulate: bool = False) -> int:
    dsu = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dsu.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    dsu.bind(("127.0.0.1", DSU_PORT))
    motion_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    motion_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    motion_sock.bind(("0.0.0.0", MOTION_PORT))
    dsu.setblocking(False)
    motion_sock.setblocking(False)
    motion = Motion()
    packet_index = 0
    print(f"DSU bridge: DSU 127.0.0.1:{DSU_PORT}, motion UDP 0.0.0.0:{MOTION_PORT}", flush=True)
    while True:
        try:
            while True:
                data, addr = motion_sock.recvfrom(4096)
                try:
                    motion.set(json.loads(data.decode("utf-8")))
                except Exception:
                    pass
        except BlockingIOError:
            pass
        except OSError:
            pass
        try:
            data, addr = dsu.recvfrom(2048)
        except BlockingIOError:
            time.sleep(0.001)
            continue
        except OSError:
            break
        if len(data) < 20 or data[:4] != MAGIC_CLIENT:
            continue
        try:
            _magic, _ver, _size, _crc, uid, mtype = struct.unpack_from("<4sHHIII", data, 0)
        except struct.error:
            continue
        if mtype == MSG_VERSION:
            dsu.sendto(pack_msg(uid, MSG_VERSION, struct.pack("<HH", VERSION, 0)), addr)
        elif mtype == MSG_INFO:
            count = struct.unpack_from("<I", data, 20)[0] if len(data) >= 24 else 4
            indices = data[24:28] if len(data) >= 28 else bytes(range(4))
            for i in range(min(count, 4)):
                idx = indices[i]
                dsu.sendto(pack_msg(uid, MSG_INFO, port_info(idx, idx == 0)), addr)
        elif mtype == MSG_DATA:
            flags = data[20] if len(data) >= 21 else 0
            idx = data[21] if len(data) >= 22 else 0
            if flags == 0:
                idx = 0
            packet_index += 1
            accel, gyro = motion.get(simulate)
            ts = int(time.monotonic() * 1_000_000)
            dsu.sendto(pack_msg(uid, MSG_DATA, data_response(idx, packet_index, ts, accel, gyro)), addr)
    return 0


def patch_cemu() -> int:
    path = Path(os.environ.get("APPDATA", "")) / "Cemu" / "controllerProfiles" / "controller0.xml"
    if not path.is_file():
        print(f"Не найден {path}", file=sys.stderr)
        return 1
    txt = path.read_text(encoding="utf-8")
    if "DSUClient" in txt:
        print("DSUClient уже есть в профиле — ничего не меняю.")
        return 0
    node = (
        "\t<controller>\n"
        "\t\t<api>DSUClient</api>\n"
        "\t\t<uuid>0</uuid>\n"
        "\t\t<display_name>DSU Motion (Switch gyro)</display_name>\n"
        "\t\t<motion>true</motion>\n"
        "\t\t<ip>127.0.0.1</ip>\n"
        "\t\t<port>26760</port>\n"
        "\t</controller>\n"
    )
    if "</emulated_controller>" not in txt:
        print("Неожиданный формат controller0.xml", file=sys.stderr)
        return 1
    path.with_suffix(".xml.bak2").write_text(txt, encoding="utf-8")
    path.write_text(txt.replace("</emulated_controller>", node + "</emulated_controller>"), encoding="utf-8")
    print(f"Готово: DSU-контроллер добавлен в {path} (Cemu должен быть закрыт).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--simulate", action="store_true", help="тест без Switch")
    ap.add_argument("--patch-cemu", action="store_true", help="добавить DSU-контроллер в профиль Cemu")
    args = ap.parse_args()
    if args.patch_cemu:
        return patch_cemu()
    try:
        return run_bridge(args.simulate)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
