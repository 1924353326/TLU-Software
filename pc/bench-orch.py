#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run one board->PC throughput test: listen on this PC, drive tcp_bench.py on
the board over ssh, then report the board's own number and the received bytes.

Usage:
  python bench-orch.py --board 192.168.1.50 --chunk 1048576 --mode mmap
  python bench-orch.py --suite          # runs the standard set back to back
"""
import argparse
import os
import socket
import subprocess
import sys
import threading
import time

SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
SSH_OPTS = [
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "PreferredAuthentications=password",
    "-o", "PubkeyAuthentication=no",
    "-o", "HostKeyAlgorithms=+ssh-rsa",
    "-o", "KexAlgorithms=+diffie-hellman-group14-sha1,diffie-hellman-group1-sha1",
]


class Sink(threading.Thread):
    """Accept one connection and count bytes until the peer closes."""

    def __init__(self, port):
        threading.Thread.__init__(self)
        self.daemon = True
        self.port = port
        self.total = 0
        self.done = False
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("0.0.0.0", port))
        self.srv.listen(4)
        self.srv.settimeout(30)

    def run(self):
        try:
            conn, _ = self.srv.accept()
        except socket.timeout:
            self.done = True
            return
        conn.settimeout(20)
        buf = bytearray(1 << 20)
        try:
            while True:
                n = conn.recv_into(buf)
                if not n:
                    break
                self.total += n
        except socket.timeout:
            pass
        finally:
            conn.close()
            self.srv.close()
            self.done = True

    def wait(self, timeout=90):
        t = time.time()
        while not self.done and time.time() - t < timeout:
            time.sleep(0.05)
        return self.total


def board_ip_on(host):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, 9))
        return s.getsockname()[0]
    finally:
        s.close()


def run_one(board, chunk, mode, seconds, port, script_dir, sndbuf=0, piece=0):
    ip = board_ip_on(board)
    sink = Sink(port)
    sink.start()
    time.sleep(0.4)
    remote = ("python3 %s/tcp_bench.py --dest %s:%d --seconds %d "
              "--chunk %d --mode %s" % (script_dir, ip, port, seconds,
                                        chunk, mode))
    if sndbuf:
        remote += " --sndbuf %d" % sndbuf
    if piece:
        remote += " --piece %d" % piece
    env = dict(os.environ)
    env["SSH_ASKPASS"] = r"C:\Windows\Temp\ap\ap.cmd"
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env["DISPLAY"] = ":0"
    t0 = time.time()
    p = subprocess.run([SSH] + SSH_OPTS + ["root@" + board, remote],
                       capture_output=True, text=True, env=env, timeout=180)
    wall = time.time() - t0
    got = sink.wait(20)
    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()
    # ssh writes the known-hosts notice on stderr; keep only real errors
    err = "\n".join(l for l in err.splitlines()
                    if "Permanently added" not in l)
    label = "%-6s chunk=%-8d" % (mode, chunk)
    if got:
        sys.stdout.write("%s  PC recv %7.1f MB in %4.1f s = %6.1f MB/s\n"
                         % (label, got / 1048576.0, wall, got / 1048576.0 / wall))
    else:
        sys.stdout.write("%s  PC recv 0 bytes\n" % label)
    for line in out.splitlines():
        sys.stdout.write("    | %s\n" % line)
    if err:
        sys.stdout.write("    ! %s\n" % err)
    return got / 1048576.0 / wall if got and wall else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", default="192.168.1.50")
    ap.add_argument("--port", type=int, default=5002)
    ap.add_argument("--chunk", type=int, default=1048576)
    ap.add_argument("--mode", default="mmap", choices=["mem", "mmap", "iov"])
    ap.add_argument("--piece", type=int, default=0,
                    help="iov mode: bytes per iovec entry (default 24576 on the board side)")
    ap.add_argument("--seconds", type=int, default=5)
    ap.add_argument("--script-dir", default="/root/dma-build")
    ap.add_argument("--sndbuf", type=int, default=0)
    ap.add_argument("--suite", action="store_true")
    a = ap.parse_args()

    plan = ([(1048576, "mmap"), (262144, "mmap"), (65536, "mmap"),
             (1048576, "mem")] if a.suite
            else [(a.chunk, a.mode)])
    best = 0.0
    for chunk, mode in plan:
        best = max(best, run_one(a.board, chunk, mode, a.seconds, a.port,
                                 a.script_dir, a.sndbuf, a.piece))
        time.sleep(0.5)
    sys.stdout.write("best %.1f MB/s\n" % best)
    return 0


if __name__ == "__main__":
    sys.exit(main())
