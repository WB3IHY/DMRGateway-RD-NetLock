#!/usr/bin/env python3
"""Drive a real DMRGateway with a fake radio and fake DMR masters.

Needs mosquitto and python3. Run with no outside network, for example:
    python3 -u netlock_test.py <DMRGateway> [stock DMRGateway]     (inside a network namespace)
Everything is on 127.0.0.1. No real server, credential or callsign is used.
"""
import itertools, os, select, socket, struct, subprocess, sys, tempfile, time

GW = ('127.0.0.1', 62031)
RADIO_PORT = 62032
MY_ID = 1234567
XLX = 'XLX'
BM, DMRP, TGIF, MNET = 'BM', 'DMRplus', 'TGIF', 'MNet'
# name -> (section number, fake master port, prefix). Numbers skip 3 on
# purpose: StartNet means the section number, not the position in the file.
NETS = {BM: (1, 40001, 11), DMRP: (2, 40002, 12), TGIF: (4, 40004, 14), MNET: (5, 40005, 15)}
XLX_PORT = 40030
YSF, YSF_PORT = 'DMR2YSF', 40077
VOICE_HEADER, VOICE_TERM, CSBK = 1, 2, 3
stream = itertools.count(1000)


def dmrd(src, dst, private, frame, sid, seq):
    """One 55 byte Homebrew DMRD packet on slot 2. frame: 'sync' or a data type."""
    flags = 0x80 | (0x40 if private else 0)
    flags |= 0x10 if frame == 'sync' else 0x20 | frame
    return (b'DMRD' + bytes([seq]) + src.to_bytes(3, 'big') + dst.to_bytes(3, 'big')
            + MY_ID.to_bytes(4, 'big') + bytes([flags]) + struct.pack('<I', sid)
            + bytes(33) + b'\0\0')


def sock(port=0):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(('127.0.0.1', port))
    return s


class Rig:
    def __init__(self, binary, start_net, general=(), cross=False):
        self.cross = cross                # add a DMR2YSF link as network 77
        self.general = list(general)      # extra [General] lines
        self.dir = tempfile.mkdtemp()
        self.radio = sock(RADIO_PORT)
        self.masters = {n: sock(p) for n, (_, p, _) in NETS.items()}
        self.masters[XLX] = sock(XLX_PORT)
        if cross:
            self.masters[YSF] = sock(YSF_PORT)
        self.peer = {}                       # master name -> gateway address
        self.got = []                        # (where, dstId, private)
        ini = os.path.join(self.dir, 'gw.ini')
        with open(ini, 'w') as f:
            f.write(self.config(start_net))
        self.logpath = os.path.join(self.dir, 'gw.log')
        self.log = open(self.logpath, 'w')
        self.proc = subprocess.Popen([binary, ini], stdout=self.log, stderr=subprocess.STDOUT)
        end = time.time() + 40
        while time.time() < end and len(self.peer) < len(self.masters):
            self.pump(0.2)
        self.pump(3)
        if len(self.peer) < len(self.masters) or self.proc.poll() is not None:
            raise RuntimeError('gateway did not log in: %s\n%s' % (list(self.peer), self.logtext()[-3000:]))

    def config(self, start_net):
        with open(os.path.join(self.dir, 'XLXHosts.txt'), 'w') as f:
            f.write('950;127.0.0.1;4001\n')
        out = ['[General]', 'Id=%d' % MY_ID, 'RptAddress=127.0.0.1', 'RptPort=%d' % RADIO_PORT,
               'LocalAddress=127.0.0.1', 'LocalPort=%d' % GW[1], 'RFTimeout=80', 'NetTimeout=20',
               'RuleTrace=1', 'Daemon=0']
        if start_net is not None:
            out.append('StartNet=%s' % start_net)
        out += self.general
        out += ['[Log]', 'DisplayLevel=1', 'MQTTLevel=0',
                '[Info]', 'Callsign=N0CALL', 'RXFrequency=445000000', 'TXFrequency=445000000',
                '[XLX Network]', 'Enabled=1', 'File=%s/XLXHosts.txt' % self.dir, 'Port=%d' % XLX_PORT,
                'Password=test', 'Slot=2', 'TG=6', 'Base=64000', 'Startup=950', 'Relink=0',
                'Id=%d' % MY_ID, 'UserControl=1']
        for name, (num, port, prefix) in NETS.items():
            out += ['[DMR Network %d]' % num, 'Enabled=1', 'Name=%s' % name, 'Address=127.0.0.1',
                    'Port=%d' % port, 'Password=test', 'Id=%d%02d' % (MY_ID, num),
                    'TGRewrite0=2,%d000001,2,1,999999' % prefix,
                    'TGRewrite1=2,1000001,2,1000001,5599999',
                    'PCRewrite0=2,%d000001,2,1,999999' % prefix,
                    'SrcRewrite0=2,1,2,N0CALL,9999999']
            if name == BM:
                out += ['PassAllTG=2', 'PassAllPC=2']
        if self.cross:
            out += ['[DMR Network 77]', 'Enabled=1', 'Name=%s' % YSF, 'Address=127.0.0.1',
                    'Port=%d' % YSF_PORT, 'Password=test', 'Id=%d77' % MY_ID,
                    'TGRewrite0=2,7700001,2,1,99999']
        out += ['[MQTT]', 'Address=127.0.0.1', 'Port=1883', 'Auth=0', 'Name=dmr-gateway',
                '[Remote Commands]', 'Enable=0', '']
        return '\n'.join(out)

    def pump(self, seconds):
        names = {s: n for n, s in self.masters.items()}
        end = time.time() + seconds
        while True:
            r, _, _ = select.select([self.radio, *names], [], [], max(0, min(0.05, end - time.time())))
            for s in r:
                pkt, addr = s.recvfrom(1024)
                where = names.get(s, 'radio')
                if pkt[:4] == b'DMRD':
                    self.got.append((where, int.from_bytes(pkt[8:11], 'big'), bool(pkt[15] & 0x40)))
                elif where != 'radio':
                    self.peer[where] = addr
                    if pkt[:7] == b'RPTPING':
                        s.sendto(b'MSTPONG' + pkt[7:11], addr)
                    elif pkt[:5] != b'RPTCL':
                        s.sendto(b'RPTACK' + b'\x01\x02\x03\x04', addr)
            if time.time() >= end:
                return

    def over(self, send, src, dst, private, frames):
        sid = next(stream)
        for seq, frame in enumerate(frames):
            send(dmrd(src, dst, private, frame, sid, seq))
            self.pump(0.06)
        self.pump(0.4)

    def key(self, dst, private=False, data=False):
        """Transmit from the radio; return {network: dstId} that received it."""
        self.got = []
        frames = [CSBK, CSBK] if data else [VOICE_HEADER, 'sync', VOICE_TERM]
        self.over(lambda p: self.radio.sendto(p, GW), MY_ID, dst, private, frames)
        return {w: d for w, d, _ in self.got if w != 'radio'}

    def heard(self):
        """Offer a call from every master in turn; return {network: TG seen by the radio}."""
        result = {}
        for name, s in self.masters.items():
            self.got = []
            tg = 9 if name == XLX else 31665   # XLX servers send TG9
            self.over(lambda p: s.sendto(p, self.peer[name]), 2000001, tg, False,
                      [VOICE_HEADER, 'sync', VOICE_TERM])
            for w, d, _ in self.got:
                if w == 'radio':
                    result[name] = d
        return result

    def private_reply(self, name):
        """A master sends a private call from 9990; what the radio gets."""
        self.got = []
        s = self.masters[name]
        self.over(lambda p: s.sendto(p, self.peer[name]), 9990, MY_ID, True, [VOICE_HEADER, 'sync', VOICE_TERM])
        return {(d, private) for w, d, private in self.got if w == 'radio'}

    def heard_apart(self):
        """Like heard(), waiting out NetTimeout so one call cannot block the next."""
        result = {}
        for name in self.masters:
            self.pump(22)
            result.update(self.heard_one(name))
        return result

    def heard_one(self, name):
        s = self.masters[name]
        self.got = []
        tg = 9 if name == XLX else 31665
        self.over(lambda p: s.sendto(p, self.peer[name]), 2000001, tg, False, [VOICE_HEADER, 'sync', VOICE_TERM])
        return {name: d for w, d, _ in self.got if w == 'radio'}

    def logtext(self):
        self.log.flush()
        with open(self.logpath, errors='replace') as f:
            return f.read()

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        for s in [self.radio, *self.masters.values()]:
            s.close()


failures = 0


def check(label, got, want):
    global failures
    ok = got == want
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       got  %r\n       want %r' % (got, want)))


def lock_tests(binary):
    r = Rig(binary, 5)
    try:
        check('startup on StartNet=5: only MNet heard', r.heard(), {MNET: 15031665})
        check('key 14031665 goes to TGIF as 31665', r.key(14031665), {TGIF: 31665})
        check('then only TGIF heard', r.heard(), {TGIF: 14031665})
        check('key 31665 (no prefix) goes to BrandMeister', r.key(31665), {BM: 31665})
        check('then only BrandMeister heard', r.heard(), {BM: 11031665})
        check('switch at once, during the hold, to MNet', r.key(15000091), {MNET: 91})
        check('then only MNet heard', r.heard(), {MNET: 15031665})
        check('data call to BrandMeister is delivered', r.key(310999, private=True, data=True), {BM: 310999})
        check('data call did not move the lock', r.heard(), {MNET: 15031665})
        check('key TG6 goes to XLX', r.key(6), {XLX: 9})
        check('then only XLX heard', r.heard(), {XLX: 6})
        check('key 14031665 leaves XLX', r.key(14031665), {TGIF: 31665})
        check('then only TGIF heard again', r.heard(), {TGIF: 14031665})
        r.pump(100)
        check('still TGIF only after both timeouts have passed', r.heard(), {TGIF: 14031665})
    finally:
        r.close()

    for value in ('MNet', 'mnet'):
        r = Rig(binary, value)
        try:
            check('StartNet=%s (a name): only MNet heard' % value, r.heard(), {MNET: 15031665})
        finally:
            r.close()

    # What the Pi-Star dashboard does to the file: the same networks, renumbered
    saved = dict(NETS)
    for number, name in enumerate(saved, 1):
        NETS[name] = (number,) + saved[name][1:]
    try:
        r = Rig(binary, 'MNet')
        try:
            check('renumbered headings, StartNet by name: still MNet', r.heard(), {MNET: 15031665})
        finally:
            r.close()
    finally:
        NETS.update(saved)

    r = Rig(binary, 'NoSuchNetwork')
    try:
        check('unknown name: nothing heard', r.heard(), {})
        check('and the log names it', 'StartNet=NoSuchNetwork is not an enabled network' in r.logtext(), True)
    finally:
        r.close()

    r = Rig(binary, 9)
    try:
        check('StartNet=9 (no such network): nothing heard', r.heard(), {})
        check('and the log says why', 'StartNet=9 is not an enabled network' in r.logtext(), True)
        check('first keyed network is then selected', r.key(12000091), {DMRP: 91})
        check('and heard', r.heard(), {DMRP: 12031665})
    finally:
        r.close()


def code_tests(binary):
    """9000-9006 in the digit modes."""
    r = Rig(binary, 5)
    try:
        for code in range(9000, 9007):
            check('digit mode, lock on: group %d sent nowhere' % code, r.key(code), {})
        check('digit mode, lock on: private 9004 sent nowhere', r.key(9004, private=True), {})
        check('codes did not move the lock', r.heard(), {MNET: 15031665})
        check('9007 is an ordinary number', r.key(9007), {BM: 9007})
    finally:
        r.close()
    r = Rig(binary, 0)
    try:
        check('lock off: 9004 passes as stock does', r.key(9004), {BM: 9004})
    finally:
        r.close()


def raw_mode_tests(binary):
    selects = ['RawMode=1', 'Select1=%s' % BM, 'Select2=%s' % DMRP, 'Select4=tgif', 'Select5=%s' % MNET]
    r = Rig(binary, 5, selects)
    try:
        check('raw: starts on MNet, TG unchanged', r.heard(), {MNET: 31665})
        check('raw: 31665 goes to MNet as it is', r.key(31665), {MNET: 31665})
        check('raw: a prefixed number is not translated', r.key(14031665), {MNET: 14031665})
        check('raw: a 7 digit talkgroup goes as it is', r.key(3100012), {MNET: 3100012})
        check('raw: private call goes to MNet', r.key(9990, private=True), {MNET: 9990})
        check('raw: lock did not move', r.heard(), {MNET: 31665})
        check('raw: 9004 sent nowhere', r.key(9004), {})
        check('raw: 9004 locks TGIF', r.heard(), {TGIF: 31665})
        check('raw: parrot reply arrives as a private call', r.private_reply(TGIF), {(MY_ID, True)})
        check('raw: private from another network ignored', r.private_reply(MNET), set())
        check('raw: private 9001 sent nowhere', r.key(9001, private=True), {})
        check('raw: private 9001 locks BrandMeister', r.heard(), {BM: 31665})
        check('raw: 9003 (no network) sent nowhere', r.key(9003), {})
        check('raw: and keeps the lock', r.heard(), {BM: 31665})
        check('raw: data to 9005 sent nowhere', r.key(9005, private=True, data=True), {})
        check('raw: and does not move the lock', r.heard(), {BM: 31665})
        check('raw: TG6 still goes to XLX', r.key(6), {XLX: 9})
        check('raw: only XLX heard then', r.heard(), {XLX: 6})
        check('raw: 9004 leaves XLX', r.key(9004), {})
        check('raw: TGIF again', r.heard(), {TGIF: 31665})
        check('raw: 9000 sent nowhere', r.key(9000), {})
        every = {BM: 31665, DMRP: 31665, TGIF: 31665, MNET: 31665, XLX: 6}
        check('raw: released, all heard unchanged', r.heard_apart(), every)
        r.pump(22)
        check('raw: released, 31665 goes to the main network', r.key(31665), {BM: 31665})
        r.pump(82)
        check('raw: keyed number did not lock again', r.heard_apart(), every)
        r.pump(22)
        check('raw: 9002 locks again', r.key(9002), {})
        check('raw: on DMR+', r.heard(), {DMRP: 31665})
    finally:
        r.close()

    r = Rig(binary, 0, selects)
    try:
        check('raw, StartNet=0: starts released', r.heard_apart(),
              {BM: 31665, DMRP: 31665, TGIF: 31665, MNET: 31665, XLX: 6})
        r.pump(22)
        check('raw, StartNet=0: 9005 sent nowhere', r.key(9005), {})
        check('raw, StartNet=0: then only MNet', r.heard(), {MNET: 31665})
    finally:
        r.close()


def claim_tests(binary):
    """The locked network has first claim; cross-mode keeps its own rules."""
    r = Rig(binary, 5)
    try:
        check('locked MNet: 7 digit talkgroup goes to MNet', r.key(3100012), {MNET: 3100012})
        check('and the lock stays', r.heard(), {MNET: 15031665})
        check('a dropped digit stays on MNet too', r.key(1503101), {MNET: 1503101})
        check('short number MNet does not take goes to main', r.key(31012), {BM: 31012})
        check('another prefix still moves', r.key(14031012), {TGIF: 31012})
        check('then 7 digit goes to TGIF', r.key(3100012), {TGIF: 3100012})
        check('and TGIF stays locked', r.heard(), {TGIF: 14031665})
    finally:
        r.close()

    r = Rig(binary, 0)
    try:
        check('lock off: 7 digit goes to the first network, as stock', r.key(3100012), {BM: 3100012})
    finally:
        r.close()

    r = Rig(binary, 5, cross=True)
    try:
        check('digit mode: 7700001 goes to cross-mode', r.key(7700001), {YSF: 1})
        check('and only cross-mode is heard', r.heard(), {YSF: 7731665})
    finally:
        r.close()

    r = Rig(binary, 5, ['RawMode=1', 'Select4=%s' % TGIF, 'Select5=%s' % MNET], cross=True)
    try:
        check('raw: cross-mode not heard while locked on MNet', r.heard(), {MNET: 31665})
        check('raw: 7700001 goes to cross-mode, translated', r.key(7700001), {YSF: 1})
        check('raw: its replies arrive translated', r.heard(), {YSF: 7731665})
        check('raw: 7700005 stays on cross-mode', r.key(7700005), {YSF: 5})
        check('raw: 9004 leaves cross-mode', r.key(9004), {})
        check('raw: then TGIF, unchanged', r.heard(), {TGIF: 31665})
        check('raw: 7 digit talkgroup goes to the locked network', r.key(3100012), {TGIF: 3100012})
        check('raw: 9000 releases', r.key(9000), {})
        r.pump(22)
        check('raw, released: cross-mode reply still translated', r.heard_one(YSF), {YSF: 7731665})
        r.pump(22)
        check('raw, released: 7700001 reaches cross-mode', r.key(7700001), {YSF: 1})
    finally:
        r.close()


def snapshot(binary, start_net):
    """The same actions with no expectations, to compare two binaries."""
    r = Rig(binary, start_net)
    try:
        out = [r.heard()]
        for dst, private, data in [(14031665, False, False), (31665, False, False), (15000091, False, False),
                                   (310999, True, True), (6, False, False), (14031665, False, False)]:
            out.append((r.key(dst, private, data), r.heard()))
        r.pump(100)
        out.append(r.heard())
        return out
    finally:
        r.close()


if __name__ == '__main__':
    lock = sys.argv[1]
    stock = sys.argv[2] if len(sys.argv) > 2 else None
    broker = subprocess.Popen(['mosquitto', '-p', '1883'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    try:
        lock_tests(lock)
        code_tests(lock)
        raw_mode_tests(lock)
        claim_tests(lock)
        if stock:
            base = snapshot(stock, None)
            check('no StartNet: identical to stock', snapshot(lock, None), base)
            check('StartNet=0: identical to stock', snapshot(lock, 0), base)
            print('     (stock heard at startup: %r)' % base[0])
    finally:
        broker.terminate()
    print('%d failure(s)' % failures)
    sys.exit(1 if failures else 0)
