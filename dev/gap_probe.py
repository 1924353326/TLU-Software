#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""While a NetStream is running, compare the DMA fill rate with the send rate.

If fill > send and lost stays 0, the overrun accounting is wrong (we are
silently dropping periods). If fill == send, the data source is the limit and
there is nothing to optimise on the network side.
"""
import json
import os
import struct
import sys
import time
import urllib.request

PERIOD = 24576


def done_of(fd):
    return struct.unpack("<Q", os.read(fd, 8))[0]


def net():
    try:
        raw = urllib.request.urlopen("http://127.0.0.1:8080/api/net", timeout=4).read()
        return json.loads(raw.decode("utf-8"))
    except Exception as e:
        return {"err": str(e)}


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 5.0
    fd = os.open("/dev/tlu_dma", os.O_RDONLY)
    d0 = done_of(fd)
    st = net().get("stream") or {}
    p0 = st.get("periods") or 0
    l0 = st.get("lost") or 0
    t0 = time.time()
    while time.time() - t0 < secs:
        time.sleep(1.0)
        d1 = done_of(fd)
        st = net().get("stream") or {}
        p1 = st.get("periods") or 0
        l1 = st.get("lost") or 0
        dt = 1.0
        fill = (d1 - d0) / dt
        send = (p1 - p0) / dt
        print("dma_fill=%5.0f p/s (%6.2f MB/s)  sent=%5.0f p/s (%6.2f MB/s)  "
              "gap=%6.2f MB/s  lost+%d  fifo=%s"
              % (fill, fill * PERIOD / 1048576.0, send, send * PERIOD / 1048576.0,
                 (fill - send) * PERIOD / 1048576.0, l1 - l0,
                 net().get("fifo_level")))
        d0, p0, l0 = d1, p1, l1
    os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
