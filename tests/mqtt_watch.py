#!/usr/bin/env python3
"""Print messages from an MQTT broker for N seconds (no client library needed).

Reach the Pi's local-only broker through SSH first:
    ssh -f -o ExitOnForwardFailure=yes -L 11883:127.0.0.1:1883 pi-star@<pi> sleep 120
    python3 mqtt_watch.py 11883 60 'dmr-gateway/#'
"""
import socket, struct, sys, time

port, seconds, topics = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3:]


def text(s):
    return struct.pack('>H', len(s)) + s.encode()


def packet(kind, body):
    n, length = len(body), b''
    while True:
        byte, n = n % 128, n // 128
        length += bytes([byte | (0x80 if n else 0)])
        if not n:
            return bytes([kind]) + length + body


s = socket.create_connection(('127.0.0.1', port), 10)
s.sendall(packet(0x10, text('MQTT') + bytes([4, 2]) + struct.pack('>H', 0) + text('watch%d' % time.time())))
s.sendall(packet(0x82, struct.pack('>H', 1) + b''.join(text(t) + b'\0' for t in topics)))
buf, end = b'', time.time() + seconds
while time.time() < end:
    s.settimeout(max(0.1, end - time.time()))
    try:
        data = s.recv(4096)
    except socket.timeout:
        break
    if not data:
        break
    buf += data
    while len(buf) >= 2:
        n, mult, i = 0, 1, 1
        while i < len(buf):
            n += (buf[i] & 127) * mult
            mult *= 128
            i += 1
            if not buf[i - 1] & 128:
                break
        if buf[i - 1] & 128 or len(buf) < i + n:
            break
        kind, body, buf = buf[0] >> 4, buf[i:i + n], buf[i + n:]
        if kind == 3:
            tl = struct.unpack('>H', body[:2])[0]
            print(time.strftime('%H:%M:%S'), body[2:2 + tl].decode(), body[2 + tl:].decode(errors='replace')[:300], flush=True)
