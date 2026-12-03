#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TCP throughput probe, board -> PC. ASCII output only (board stdout is ASCII).

Compares sending from a normal cached buffer (--mode mem) with sending straight
out of the DMA ring mmap (--mode mmap, uncached coherent DDR). The difference is
the cost of reading a non-cacheable buffer on the A9.

Usage on the board:
    python3 /tmp/tcp_bench.py --dest 192.168.1.10:5002 --seconds 8 --mode mem
    python3 /tmp/tcp_bench.py --dest 192.168.1.10:5002 --seconds 8 --mode mmap
"""
import argparse
import fcntl
import mmap
import os
import socket
import struct
import sys
import time

IOCTL_GET_INFO = 0x80105403
DEV = '/dev/tlu_dma'


def cpu_jiffies():
    f = open('/proc/stat')
    try:
        parts = f.readline().split()
    finally:
        f.close()
    vals = [int(x) for x in parts[1:]]
    busy = sum(vals[:3]) + sum(vals[5:8])   # user nice sys irq softirq (+steal later)
    total = sum(vals)
    return busy, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dest', required=True, help='host:port')
    ap.add_argument('--seconds', type=float, default=8.0)
    ap.add_argument('--chunk', type=int, default=262144)
    ap.add_argument('--mode', default='mem', choices=['mem', 'mmap', 'iov'])
    ap.add_argument('--sndbuf', type=int, default=0,
                    help='bytes; >0 uses SO_SNDBUFFORCE (bypasses wmem_max)')
    ap.add_argument('--piece', type=int, default=24576,
                    help='iov mode: bytes per iovec entry (DMA period = 24576)')
    ap.add_argument('--dev', default=DEV)
    a = ap.parse_args()

    host, _, port = a.dest.rpartition(':')
    port = int(port)

    mm = None
    ring = 0
    views = None
    if a.mode in ('mmap', 'iov'):
        fd = os.open(a.dev, os.O_RDONLY)
        info = bytearray(16)
        fcntl.ioctl(fd, IOCTL_GET_INFO, info, True)
        ps, np, ring, _ = struct.unpack('<IIII', bytes(info))
        mm = mmap.mmap(fd, ring, mmap.MAP_SHARED, mmap.PROT_READ)
        if a.mode == 'mmap':
            src_desc = 'dma-mmap(cacheable) %d B ring' % ring
        else:
            # 把 chunk 切成 chunk//piece 个 iovec，模拟生产路径的碎片化发送
            cnt = max(1, a.chunk // a.piece)
            if cnt * a.piece > ring:
                cnt = ring // a.piece
            views = [memoryview(mm)[k * a.piece:(k + 1) * a.piece] for k in range(cnt)]
            a.chunk = cnt * a.piece
            src_desc = 'dma-mmap(cacheable) %d iovec x %d B' % (cnt, a.piece)
    else:
        buf = b'\x5a' * a.chunk
        src_desc = 'cached bytes'

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    for opt, val in ((socket.SO_SNDBUF, 4 << 20),):
        try:
            s.setsockopt(socket.SOL_SOCKET, opt, val)
        except OSError:
            pass
    # 必须在 SO_SNDBUF 之后: 后者会被 wmem_max 截断, 顺序反了会把 FORCE 的值压回去
    if a.sndbuf > 0:
        sndbufforce = getattr(socket, 'SO_SNDBUFFORCE', 32)   # py3.5 没有这个常量
        try:
            s.setsockopt(socket.SOL_SOCKET, sndbufforce, a.sndbuf)
        except (OSError, AttributeError) as e:
            sys.stdout.write('SO_SNDBUFFORCE failed: %s\n' % e)
    sndbuf = s.getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF)

    t0 = time.time()
    s.connect((host, port))
    tc = time.time() - t0
    sys.stdout.write('connect %.3f s | mode=%s | chunk=%d | sndbuf=%d | src=%s\n'
                     % (tc, a.mode, a.chunk, sndbuf, src_desc))

    b0, j0 = cpu_jiffies()
    t0 = time.time()
    sent = 0
    calls = 0
    deadline = t0 + a.seconds
    off = 0
    try:
        while time.time() < deadline:
            if a.mode == 'mmap':
                n = a.chunk
                if off + n > ring:
                    off = 0
                view = memoryview(mm)[off:off + n]
                s.sendall(view)
                off += n
            elif a.mode == 'iov':
                iov = list(views)
                while iov:
                    k = s.sendmsg(iov)
                    while iov and k >= len(iov[0]):
                        k -= len(iov[0])
                        iov.pop(0)
                    if iov and k:
                        iov[0] = iov[0][k:]
            else:
                s.sendall(buf)
            sent += a.chunk
            calls += 1
    except (BrokenPipeError, ConnectionResetError) as e:
        sys.stdout.write('peer closed early: %s\n' % e)
    el = time.time() - t0
    b1, j1 = cpu_jiffies()
    try:
        s.close()
    except Exception:
        pass

    dt = j1 - j0
    cpu = 100.0 * (b1 - b0) / dt if dt else 0.0
    sys.stdout.write('SENT %.2f MB in %.2f s = %.2f MB/s | calls=%d (%.1f KB/call) | cpu=%.0f%%\n'
                     % (sent / 1048576.0, el, (sent / 1048576.0) / el, calls,
                        a.chunk / 1024.0, cpu))
    return 0


if __name__ == '__main__':
    sys.exit(main())
