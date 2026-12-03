#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sink for board/dep/tcp_bench.py - measures what actually arrives on the PC.

    python bench-recv.py --port 5002 --seconds 12
"""
import argparse
import socket
import sys
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=5002)
    ap.add_argument('--bind', default='0.0.0.0')
    ap.add_argument('--seconds', type=float, default=12.0)
    ap.add_argument('--rcvbuf', type=int, default=8 << 20)
    a = ap.parse_args()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, a.rcvbuf)
    except OSError:
        pass
    srv.bind((a.bind, a.port))
    srv.listen(1)
    srv.settimeout(a.seconds)
    sys.stdout.write('[bench] listening %s:%d rcvbuf=%d\n'
                     % (a.bind, a.port, srv.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)))
    sys.stdout.flush()
    try:
        conn, peer = srv.accept()
    except socket.timeout:
        sys.stdout.write('[bench] nobody connected\n')
        return 3
    conn.settimeout(20)
    buf = bytearray(1 << 20)
    nbytes = 0
    t0 = time.time()
    last = t0
    base = 0
    try:
        while True:
            n = conn.recv_into(buf, len(buf))
            if not n:
                break
            nbytes += n
            now = time.time()
            if now - last >= 1.0:
                sys.stdout.write('[bench] %.2f MB  %.2f MB/s\n'
                                 % (nbytes / 1048576.0,
                                    ((nbytes - base) / 1048576.0) / (now - last)))
                sys.stdout.flush()
                last = now
                base = nbytes
    except (socket.timeout, ConnectionResetError):
        pass
    el = max(time.time() - t0, 1e-6)
    sys.stdout.write('[bench] DONE %.2f MB in %.2f s = %.2f MB/s\n'
                     % (nbytes / 1048576.0, el, (nbytes / 1048576.0) / el))
    conn.close()
    srv.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
