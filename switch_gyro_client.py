#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
switch_gyro_client.py — читает гироскоп/акселерометр Nintendo Switch (L4T Ubuntu)
и шлёт по UDP на ПК для wiiu_gyro_bridge.py.

Запуск на Switch (рядом с Moonlight):
    python3 switch_gyro_client.py 192.168.1.50
Опции: --port 26761 --rate 60 --accel-device /sys/... --gyro-device /sys/...
       --accel-signs 1,1,1 --gyro-signs 1,1,1
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import socket
import sys
import time


def read_attr(path: str, name: str, default=None):
    try:
        with open(os.path.join(path, name), "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return default


def find_devices():
    accel, gyro = [], []
    for d in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
        name = (read_attr(d, "name", "") or "").lower()
        if any(k in name for k in ("nintendo", "switch", "joycon", "joy-con", "pro controller")):
            if os.path.exists(os.path.join(d, "in_accel_x_raw")):
                accel.append(d)
            if os.path.exists(os.path.join(d, "in_anglvel_x_raw")):
                gyro.append(d)
    if not accel:
        for d in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
            if os.path.exists(os.path.join(d, "in_accel_x_raw")):
                accel.append(d)
    if not gyro:
        for d in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
            if os.path.exists(os.path.join(d, "in_anglvel_x_raw")):
                gyro.append(d)
    return (accel[0] if accel else None, gyro[0] if gyro else None)


def read_vec(dev: str, prefix: str):
    if not dev:
        return None
    try:
        scale = float(read_attr(dev, prefix + "_scale", "1") or "1")
    except ValueError:
        scale = 1.0
    vals = []
    for axis in ("x", "y", "z"):
        raw = read_attr(dev, f"{prefix}_{axis}_raw")
        if raw is None:
            return None
        vals.append(float(raw) * scale)
    return vals


def parse_signs(s: str):
    parts = [float(x) for x in s.split(",")]
    return parts if len(parts) == 3 else [1.0, 1.0, 1.0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("host", help="IP ПК")
    ap.add_argument("--port", type=int, default=26761)
    ap.add_argument("--rate", type=float, default=60.0)
    ap.add_argument("--accel-device")
    ap.add_argument("--gyro-device")
    ap.add_argument("--accel-signs", default="1,1,1")
    ap.add_argument("--gyro-signs", default="1,1,1")
    args = ap.parse_args()

    acc_dev, gyr_dev = find_devices()
    if args.accel_device:
        acc_dev = args.accel_device
    if args.gyro_device:
        gyr_dev = args.gyro_device
    if not acc_dev or not gyr_dev:
        print("Не найдены IIO-устройства гироскопа/акселерометра. Доступные:", file=sys.stderr)
        for d in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
            print(" ", d, read_attr(d, "name", "?"), file=sys.stderr)
        return 1
    print(f"accel: {acc_dev}\ngyro:  {gyr_dev}\n-> {args.host}:{args.port}", flush=True)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    asg, gsg = parse_signs(args.accel_signs), parse_signs(args.gyro_signs)
    period = 1.0 / max(1.0, args.rate)
    next_t = time.monotonic()
    while True:
        acc = read_vec(acc_dev, "in_accel")
        gyr = read_vec(gyr_dev, "in_anglvel")
        if acc and gyr:
            # accel: m/s^2 -> g; gyro: rad/s -> deg/s
            payload = {
                "ax": acc[0] / 9.80665 * asg[0],
                "ay": acc[1] / 9.80665 * asg[1],
                "az": acc[2] / 9.80665 * asg[2],
                "gx": gyr[0] * 57.29578 * gsg[0],
                "gy": gyr[1] * 57.29578 * gsg[1],
                "gz": gyr[2] * 57.29578 * gsg[2],
            }
            try:
                sock.sendto(json.dumps(payload).encode("utf-8"), (args.host, args.port))
            except OSError:
                pass
        next_t += period
        delay = next_t - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        else:
            next_t = time.monotonic()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
