#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measure how fast the PL actually fills the DMA ring (no network involved).

If the fill rate is far below the TCP bench rate, the network path is not the
bottleneck: the data source is.
"""
import fcntl
import json
import os
import struct
import sys
import time
import urllib.request

PERIOD = 24576
IOCTL_START = 0x5401          # _IO('T', 1)
IOCTL_STOP = 0x5402           # _IO('T', 2)


def done_of(fd):
    return struct.unpack("<Q", os.read(fd, 8))[0]


def status():
    try:
        raw = urllib.request.urlopen("http://127.0.0.1:8080/api/status", timeout=4).read()
        return json.loads(raw.decode("utf-8"))
    except Exception as e:
        return {"err": str(e)}


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 6.0
    fd = os.open("/dev/tlu_dma", os.O_RDONLY)
    try:
        fcntl.ioctl(fd, IOCTL_START)
    except OSError as e:
        print("ioctl START failed: %s" % e)
    time.sleep(0.3)
    d0 = done_of(fd)
    t0 = time.time()
    total = 0
    t_end = t0 + secs
    while time.time() < t_end:
        time.sleep(1.0)
        d = done_of(fd)
        t = time.time()
        dp = d - d0
        dt = t - t0
        total += dp
        s = status()
        print("%4.1fs  periods=%d (+%d)  %7.0f p/s  %6.2f MB/s  fifo=%s/%s  evt=%s"
              % (dt, d, dp, dp / dt, dp * PERIOD / 1048576.0 / dt,
                 s.get("fifo_level"), s.get("fifo_csr"), s.get("rec")))
        d0 = d
        t0 = t
    el = time.time() - (t_end - secs)
    print("avg %.0f p/s = %.2f MB/s" % (total / el, total * PERIOD / 1048576.0 / el))
    try:
        fcntl.ioctl(fd, IOCTL_STOP)
    except OSError:
        pass
    os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
