#!/usr/bin/env python3
"""Test nxlistener against a real broker with a fake screen. Everything is on 127.0.0.1.

From src/DMRGateway/nextion-screen, in the build root with no outside network:
    ENTER_OPTS=--unshare-net ../../../build/enter.sh sh -c 'cd /src/DMRGateway/nextion-screen && python3 -u tests/nxlistener_test.py ./nxlistener'
"""
import os, re, shutil, socket, struct, subprocess, sys, tempfile, threading, time


# A broker already on 1883 (the system's mosquitto service) is left alone: NXTEST_PORT=18830 runs the tests on another port.
PORT = int(os.environ.get('NXTEST_PORT', '1883'))
# NXTEST_QUICK=1 runs the answers and saves only (about 1 minute) and skips the tests that wait on timers: the heartbeat,
# stuck-screen recovery, Release TG and the broker wait. Run everything before a push.
QUICK = bool(os.environ.get('NXTEST_QUICK'))


# NXTEST_ONLY=wifi (or several, with commas) runs the start-up checks and those sections only: use it while working on one
# page. The sections are calls (network, last heard, command forms), colors, modes, menu (Auxiliary Menu), wifi, flash (the Flash page), weather and stuck (the stuck-screen recovery).
SECTIONS = ('calls', 'colors', 'modes', 'menu', 'wifi', 'flash', 'weather', 'stuck')
ONLY = set(filter(None, os.environ.get('NXTEST_ONLY', '').split(',')))
if ONLY - set(SECTIONS):
    sys.exit('NXTEST_ONLY: no section called %s (there are: %s)' % (', '.join(sorted(ONLY - set(SECTIONS))), ', '.join(SECTIONS)))


def wanted(section):
    return not ONLY or section in ONLY


class Quick(Exception):
    pass


def text(s):
    return struct.pack('>H', len(s)) + (s if isinstance(s, bytes) else s.encode())


def packet(kind, body):
    n, length = len(body), b''
    while True:
        byte, n = n % 128, n // 128
        length += bytes([byte | (0x80 if n else 0)])
        if not n:
            return bytes([kind]) + length + body


class Client:
    def __init__(self, name):
        self.s = socket.create_connection(('127.0.0.1', PORT), 10)
        self.s.sendall(packet(0x10, text('MQTT') + bytes([4, 2]) + struct.pack('>H', 0) + text(name)))
        self.buf = b''

    def subscribe(self, topic):
        self.s.sendall(packet(0x82, struct.pack('>H', 1) + text(topic) + b'\0'))

    def publish(self, topic, payload, retain=False):
        if isinstance(payload, str):
            payload = payload.encode()
        self.s.sendall(packet(0x30 | (1 if retain else 0), text(topic) + payload))

    def read(self, seconds):
        """[(topic, payload bytes)] arriving in the next `seconds`."""
        got, end = [], time.time() + seconds
        while time.time() < end:
            self.s.settimeout(max(0.05, end - time.time()))
            try:
                data = self.s.recv(4096)
            except socket.timeout:
                break
            if not data:
                break
            self.buf += data
            while len(self.buf) >= 2:
                n, mult, i = 0, 1, 1
                while i < len(self.buf):
                    n += (self.buf[i] & 127) * mult
                    mult *= 128
                    i += 1
                    if not self.buf[i - 1] & 128:
                        break
                if self.buf[i - 1] & 128 or len(self.buf) < i + n:
                    break
                kind, body, self.buf = self.buf[0] >> 4, self.buf[i:i + n], self.buf[i + n:]
                if kind == 3:
                    tl = struct.unpack('>H', body[:2])[0]
                    got.append((body[2:2 + tl].decode(), body[2 + tl:]))
        return got


failures = 0


def check(label, got, want):
    global failures
    ok = got == want
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       got  %r\n       want %r' % (got, want)))


def request(number, command, prefix=b'\xf1'):
    return prefix + bytes([number]) + ('sudo /usr/local/etc/Nextion_Support/' + command).encode()


RESUME, PAGE, REFILL = (c.encode() + b'\xff\xff\xff' for c in
                        ('printh 2A FC 00 FF FF FF', 'page MMDVM', 'printh 2A FE FE FF FF FF'))


def stuck_screen(binary, tmp):
    """The recovery of a screen left on hold, with the times recorded on 2026-12-03. A file stands for the serial port."""
    port = tmp + '/port'
    open(port, 'wb').close()
    out = open(tmp + '/rec.log', 'w')
    proc = subprocess.Popen([binary, '-p', str(PORT), '-s', port, '-S', '/bin/false'], stdout=out, stderr=subprocess.STDOUT)
    host = Client('rechost')
    time.sleep(1.5)

    def mode(name):
        host.publish('host/json', '{"MMDVM":{"mode":"%s"}}' % name)

    def hold():                                     # what MMDVM-Display logs for a hold and for a resume alike
        host.publish('display/log', 'M: 2026-12-03 15:58:51.164 Nextion command 0xFC')

    def asks(script):
        host.publish('display/nextion-out', request(5, script))

    def written(wait):
        time.sleep(wait)
        with open(port, 'rb') as f:
            data = f.read()
        open(port, 'wb').close()
        return data

    def idle_page(call_after=None, resumes=True, script='getlhtime.sh'):
        mode('DMR'); time.sleep(0.3); mode('idle')
        if call_after is not None:
            time.sleep(call_after); mode('DMR'); time.sleep(1.1 - call_after)
        else:
            time.sleep(1.1)
        hold(); asks(script)
        if resumes:
            time.sleep(0.5); hold()

    try:
        # the listener may have been started while the main page was up, which asks only when it loads: not asking
        # since the start does not make a call page left after the call any less stuck
        mode('DMR'); asks('getcolorset.sh 0 DMR '); time.sleep(0.3); mode('idle')
        check('no main page seen since the start: still asked to resume', written(5.5), RESUME)
        hold(); written(3)
        idle_page()
        check('normal idle page: nothing written to the screen', written(4), b'')
        # the slowest resume recorded on 2026-12-12: 1.7 s after the hold, getlhtime 1 s after it
        mode('DMR'); time.sleep(0.3); mode('idle'); time.sleep(1.1); hold(); time.sleep(0.9); asks('getlhtime.sh')
        time.sleep(0.8); hold()
        check('a slow resume, 1.7 s after the hold: nothing', written(4), b'')
        time.sleep(1.5); hold(); asks('gettemp.sh')
        check('a stray resume later on: nothing', written(2.5), b'')
        idle_page(resumes=False, script='getcrossmodes.sh')
        check("another page's hold (no getlhtime): nothing", written(2.5), b'')
        # Phil's freeze of 2026-12-08: Modes page during a call, back to the main page, no change to idle in between
        mode('DMR'); time.sleep(4); asks('getallmodes.sh '); written(0.5)
        hold(); asks('getlhtime.sh'); time.sleep(0.5); hold()
        check('main page loaded by hand during a call, its resume comes: nothing', written(2.5), b'')
        hold(); asks('getlhtime.sh')
        check('the same without the resume: asked to resume', written(3.8), RESUME)
        hold()
        check('call still on: nothing more', written(4), b'')
        mode('idle'); time.sleep(4); hold(); asks('gettemp.sh')
        check('a hold long after the idle page appeared, no getlhtime: nothing', written(2.5), b'')
        hold()

        idle_page(call_after=0.54, resumes=False)
        check('not before 3 s', written(2.5), b'')
        check('stuck during a call: asked to resume', written(1.2), RESUME)
        hold()
        check('call still on: nothing more, MMDVM-Display draws it', written(5), b'')

        idle_page(call_after=0.54, resumes=False)
        written(3.5); mode('idle'); time.sleep(0.2)
        # the idle that followed the call arms again; no hold comes from a screen that is stuck
        hold()
        check('idle by the time it resumes: idle page', written(1.5), PAGE)
        time.sleep(0.5); hold(); asks('getlhtime.sh'); time.sleep(0.5); hold()
        check('then, its own hold over, the fields', written(3), REFILL)
        check('and nothing after that', written(2.5), b'')

        idle_page(call_after=0.54, resumes=False)
        written(3.5); mode('idle'); hold(); written(1.5)
        time.sleep(0.3); mode('DMR')
        check('a call before the refill: no refill', written(3.5), b'')

        idle_page(call_after=0.54, resumes=False)
        written(3.5); mode('idle'); hold(); written(1.5)
        time.sleep(0.4); mode('DMR'); time.sleep(0.7); hold(); asks('getlhtime.sh')
        check("caught again while the recovery's page loads", written(3.7), RESUME)
        hold(); written(1)

        # The loop of 2026-12-12: the page the recovery loads is judged stuck as well. Freed again, but not loaded again
        idle_page(call_after=0.54, resumes=False)
        written(3.5); mode('idle'); hold()
        check('first time: the idle page', written(1.5), PAGE)
        hold(); time.sleep(0.9); asks('getlhtime.sh')
        check('its page judged stuck too: asked to resume', written(3), RESUME)
        hold()
        check('but the page is not loaded a second time', written(6), b'')

        idle_page(call_after=0.54, resumes=False)
        check('no answer: asked once', written(6), RESUME)
        idle_page()
        check('and a later normal page is read as normal', written(2.5), b'')

        # The freeze of 2026-12-09: the screen is left on the call page with MMDVM-Display held, and the host goes idle
        def call_page(name='DMR'):
            mode(name); time.sleep(0.2); asks('getcolorset.sh 0 %s ' % name)

        call_page(); time.sleep(0.3); mode('idle')
        check('stuck on the call page after the call: nothing before the grace time', written(3.5), b'')
        check('then asked to resume', written(1.2), RESUME)
        hold()
        check("resumed with the host idle: the main page, straight to the port", written(1.5), PAGE)
        time.sleep(0.5); hold(); asks('getlhtime.sh'); time.sleep(0.5); hold()
        check('then the fields', written(3), REFILL)
        check('and nothing more', written(5), b'')

        call_page(); time.sleep(0.3); mode('idle'); time.sleep(0.8); asks('getcolorset.sh 0 MMDVM ')
        check('the main page came by itself: nothing', written(5.5), b'')

        call_page(); asks('getuserinfo.sh ,N0AAA, 3567'); written(0.6); mode('idle')
        check('a name lookup from the call page does not stop the recovery', written(5.0), RESUME)
        written(5)

        call_page(); asks('getallmodes.sh '); written(0.6); mode('idle')
        check("a page of the screen's own, held on purpose: nothing", written(5.5), b'')

        call_page(); asks('getcolorset.sh 0 '); written(0.6); mode('idle')
        check('Colors 2 asking with the set alone is one of its own pages: nothing', written(5.5), b'')

        call_page(); time.sleep(0.3); mode('idle'); time.sleep(2); mode('DMR')
        check('a new call before the grace time: nothing', written(6), b'')
        mode('idle'); time.sleep(0.5); asks('getlhtime.sh')
        written(5)

        call_page('YSF'); time.sleep(0.3); mode('idle')
        check('another mode: asked to resume as well', written(5.0), RESUME)
        written(5)
        asks('getLH8.sh 0')
        check("Last 8 Heard holds MMDVM-Display off: the answer goes to the screen's port", written(0.5), b'result05.txt="|"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getLH1.sh')
        check('and so does the detail page', written(0.5), b'result05.txt="na|na|na|na|No call heard yet|na|na|na|na"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getallmodecolors.sh')
        check('and the Colors page', written(0.5), b'result05.txt="|||||||||||||"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getallmodes.sh ')
        check('and the Modes page', written(0.5), b'result05.txt="||||||"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getgate.sh 0')
        check('and the DMRGateway page', written(0.5), b'result05.txt="0||"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getsystem.sh')
        check('and System Parameters', written(0.5), b'result05.txt="||||||"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getallwifi.sh')
        check('and the Wi-Fi list', written(0.5), b'result05.txt="||||||||||||||"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getwifiprofile.sh 0')
        check('and a Wi-Fi profile', written(0.5), b'result05.txt="0||||"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getwifilist.sh 1 ')
        check('and the Wi-Fi scan', written(0.5), b'result05.txt="||||||||"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getallmodehang.sh ')
        check('and its hang times', written(0.5), b'result05.txt="|||||||||||"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getcolorset.sh 0')
        check('and one color set, as Colors 2 asks', written(0.5), b'result05.txt="||NA||||"\xff\xff\xffclick S0,1\xff\xff\xff')
        asks('getcolorset.sh 0 MMDVM ')
        check("but not a page's own colors", written(0.5), b'')
        asks('getDMRnetwork.sh')
        check('other answers do not', written(0.5), b'')

        def holds_port():
            d = '/proc/%d/fd' % proc.pid
            targets = []
            for f in os.listdir(d):
                try:
                    targets.append(os.readlink(d + '/' + f))
                except OSError:
                    pass
            return os.path.realpath(port) in targets

        check("the screen's port is not held between writes", holds_port(), False)
        os.rename(port, port + '.gone')
        asks('getLH8.sh 0')
        time.sleep(0.5)
        check('port missing: said so, and still running', (proc.poll(), 'cannot write to the screen' in open(tmp + '/rec.log').read()), (None, True))
        os.rename(port + '.gone', port)
        asks('getLH8.sh 0')
        check('port back: written again', written(0.5).startswith(b'result05.txt='), True)
    finally:
        proc.terminate()
        proc.wait(10)
        out.close()
        print('--- recovery output ---')
        print(open(tmp + '/rec.log').read()[-2500:])


RELEASE = b'sudo /usr/local/etc/Nextion_Support/releasetg.sh'


def release_tg(binary, tmp):
    """The Release TG buttons, against a stand-in for TGIF's web service."""
    asked = []
    web = socket.socket()
    web.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    web.bind(('127.0.0.1', 0))
    web.listen(8)
    silent = threading.Event()

    def serve():
        held = []
        while True:
            try:
                c, _ = web.accept()
            except OSError:
                return
            asked.append(c.recv(1000))
            if silent.is_set():
                held.append(c)                       # never answers
                continue
            c.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n')
            c.close()

    threading.Thread(target=serve, daemon=True).start()
    server = '127.0.0.1:%d' % web.getsockname()[1]
    pub, screen = Client('screen2'), Client('fakescreen2')
    screen.subscribe('display/nextion-in')
    screen.read(0.5)
    out = open(tmp + '/tg.log', 'w')
    proc = subprocess.Popen([binary, '-p', str(PORT), '-r', '1234567', '-A', server], stdout=out, stderr=subprocess.STDOUT)

    def press(message, wait=1.0):
        del asked[:]
        pub.publish('display/nextion-out', message)
        time.sleep(wait)
        return [a.split(b'\r\n')[0] for a in asked]

    def line(slot):
        return b'GET /api/sessions/update/1234567/%d/4000 HTTP/1.1' % slot

    try:
        time.sleep(2)
        check('release: the screen\'s message asks TGIF once', press(b'\xf1' + RELEASE + b' 1 4000'), [line(1)])
        check('request names the server, no extras', asked[0].split(b'\r\n')[1:4], [b'Host: ' + server.encode(), b'User-Agent: nxlistener', b'Accept: */*'])
        check('a second press at once: nothing', press(b'\xf1' + RELEASE + b' 1 4000'), [])
        time.sleep(3)
        check('sent as F0, timeslot 1', press(b'\xf0' + RELEASE + b' 0 4000'), [line(0)])
        time.sleep(3)
        check('no arguments: timeslot 2', press(b'\xf1' + RELEASE), [line(1)])
        time.sleep(3)
        for label, args in [('shell characters', b' 1 4000; reboot'), ('timeslot 2 as counted from 0', b' 2 4000'),
                            ('another talkgroup', b' 1 91'), ('something stuck to the name', b'x 1 4000')]:
            check('release refused: ' + label, press(b'\xf1' + RELEASE + args, 0.6), [])
        silent.set()
        check('a web service that never answers is asked', press(b'\xf1' + RELEASE + b' 1 4000', 0.5), [line(1)])
        screen.read(0.2)
        pub.publish('display/nextion-out', request(7, 'gettemp.sh'))
        check('and the screen is still answered meanwhile', any(p.startswith(b'result07') for t, p in screen.read(1.5)), True)
        time.sleep(5)
        silent.clear()
        proc.terminate()
        proc.wait(10)
        proc = subprocess.Popen([binary, '-p', str(PORT)], stdout=out, stderr=subprocess.STDOUT)
        time.sleep(2)
        check('no TGIF network: nothing sent', press(b'\xf1' + RELEASE + b' 1 4000'), [])
        bad = subprocess.run([binary, '-r', '12/34'], capture_output=True, timeout=10)
        check('an ID that is not a number is refused', bad.returncode, 2)
    finally:
        proc.terminate()
        proc.wait(10)
        web.close()
        out.close()
        said = open(tmp + '/tg.log').read()
        print('--- release output ---')
        print(said[-1800:])
    check('log: the answer, the silence, and no network', ('TGIF answered HTTP/1.1 200 OK' in said, 'no answer from' in said,
          'no TGIF network' in said, '1234567' in said), (True, True, True, False))


def main(binary):
    tmp = tempfile.mkdtemp()
    with open(tmp + '/mosquitto.conf', 'w') as f:
        f.write('user root\nlistener %d 127.0.0.1\nallow_anonymous true\n' % PORT)
    broker = subprocess.Popen(['mosquitto', '-c', tmp + '/mosquitto.conf'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for attempt in range(100):          # as soon as the broker listens (slow under emulation)
        try:
            socket.create_connection(('127.0.0.1', PORT), 1).close()
            break
        except OSError:
            time.sleep(0.2)
    with open(tmp + '/temp', 'w') as f:
        f.write('45000\n')
    pub = Client('screen')
    # the gateway's retained message exists before the listener starts
    pub.publish('dmr-gateway/network', '{"network":{"locked":true,"id":2,"name":"TGIF_Network"}}', retain=True)
    time.sleep(1)
    screen = Client('fakescreen')
    screen.subscribe('display/nextion-in')
    screen.read(0.5)
    with open(tmp + '/ids', 'w') as f:
        f.write('1000002\tN0BBB\tPat\n1000001\tN0AAA\tSam\n1000003\tN0CALL\tNobody\n')
    log = open(tmp + '/log', 'w')
    with open(tmp + '/users', 'wb') as f:
        f.write(b'RADIO_ID,CALLSIGN,FIRST_NAME,LAST_NAME,CITY,STATE,COUNTRY\r\n'
                b'1000001,N0AAA,Sam,,Leeds,New Mexico,USA\r\n'
                b'3155780,KD8UJS,Al,,"Jones""ville",,USA\r\n'
                b'2000001,W1ABC,Pat,Jones,Dover,Ohio,USA\r\n'
                b'1000009,N0ZZZ,Jos\xc3\xa9,,,,Can\r\n')
    # a pretend gateway: a copy of sleep under another name, which the listener looks for by that name (-g)
    shutil.copy('/bin/sleep', tmp + '/fakegw')
    fake = subprocess.Popen([tmp + '/fakegw', '600'])
    proc = subprocess.Popen([binary, '-g', 'fakegw', '-p', str(PORT), '-t', tmp + '/temp', '-d', tmp + '/ids', '-c', tmp + '/users', '-T', tmp + '/themes', '-H', tmp + '/host.ini', '-G', tmp + '/gateway.ini', '-D', tmp + '/display.ini', '-B', tmp + '/bin',
                             '-O', tmp + '/os-release', '-P', tmp + '/pistar-release', '-C', tmp + '/cpuinfo', '-M', tmp + '/meminfo', '-S', tmp + '/scan.sh', '-R', '300',
                             '-F', tmp + '/profiles.ini',
                             '-L', tmp + '/mcp.ini', '-E', 'sh ' + tmp + '/fetch.sh', '-Y', tmp + '/wifi.sh', '-Z', 'sh ' + tmp + '/copy.sh', '-I', tmp + '/spot', '-J', 'sh ' + tmp + '/flash.sh', '-j', tmp + '/flash.result', '-X', 'sh ' + tmp + '/apply.sh'], stdout=log, stderr=subprocess.STDOUT)
    try:
        got = [p for t, p in screen.read(3.5) if t == 'display/nextion-in']
        check('nothing is sent to the screen unprompted', [p for p in got if p in (b'MMDVM.status.val=24', b'click S0,1')], [])

        def ask(number, command, prefix=b'\xf1', wait=1.2):
            pub.publish('display/nextion-out', request(number, command, prefix))
            return [p.decode() for t, p in screen.read(wait) if t == 'display/nextion-in'
                    and p not in (b'MMDVM.status.val=24', b'click S0,1', b'status.val=25')]

        # click S0,1 follows every answer too; count answers by their field
        def answers(number, command, **kw):
            pub.publish('display/nextion-out', request(number, command, kw.get('prefix', b'\xf1')))
            return [p.decode() for t, p in screen.read(kw.get('wait', 1.2)) if t == 'display/nextion-in' and p.startswith(b'result')]

        def one(slot, script):
            got = answers(slot, script)
            return got[0].split('"')[1] if got else None

        def mode(name):
            pub.publish('host/json', '{"MMDVM":{"mode":"%s"}}' % name)
            time.sleep(0.5)
            screen.read(0.3)

        check('getDMRnetwork from the retained message', answers(9, 'getDMRnetwork.sh'), ['result09.txt="DMR TGIF GW:2"'])
        # the retained message outlives a gateway that has stopped: the top line must not
        fake.kill()
        fake.wait()
        check('gateway process gone: the top line says NA', answers(9, 'getDMRnetwork.sh'), ['result09.txt="NA|NA|NA"'])
        fake = subprocess.Popen([tmp + '/fakegw', '600'])
        check('gateway process back: the network shows again', answers(9, 'getDMRnetwork.sh'), ['result09.txt="DMR TGIF GW:2"'])
        check('gettemp (45.0 C = 113.0 F)', answers(7, 'gettemp.sh'), ['result07.txt="45.0C|113.0F"'])
        check('getlhtime before any call', answers(5, 'getlhtime.sh', wait=2.0), ['result05.txt="--:--/0.0|NA"'])
        reply = [p.decode() for t, p in (pub.publish('display/nextion-out', request(9, 'getDMRnetwork.sh')) or screen.read(1.2))]
        check('an answer is result, status.val=25, click S0,1',
              [r for r in reply if not r.startswith('MMDVM.') and r != 'click S0,1' or r == 'click S0,1'][:1] and
              ('status.val=25' in reply and 'result09.txt="DMR TGIF GW:2"' in reply), True)

        if wanted('calls'):
            pub.publish('dmr-gateway/keyup', '{"keyup":{"id":3,"name":"Mnet","slot":2,"src_id":1,"dst_id":15031665,"net_dst_id":31665,"group":true}}')
            time.sleep(0.5)
            check('a key-up changes the network', answers(9, 'getDMRnetwork.sh'), ['result09.txt="DMR MNET GW:3"'])
            pub.publish('dmr-gateway/network', '{"network":{"locked":false}}', retain=True)
            time.sleep(0.5)
            check('lock off gives NA', answers(9, 'getDMRnetwork.sh'), ['result09.txt="NA|NA|NA"'])

            pub.publish('host/json', '{"DMR":{"action":"end","ber":0.2,"duration":1.08,"rssi":{"ave":-50,"max":-47,"min":-60},"slot":2}}')
            time.sleep(0.5)
            # the screen holds its updates for about 0.5 s after asking: nothing may arrive in that window
            pub.publish('display/nextion-out', request(5, 'getlhtime.sh'))
            early = [p for t, p in screen.read(0.7) if p.startswith(b'result')]
            late = [p for t, p in screen.read(1.3)]
            check('getlhtime is held back 0.7 s or more, then sent with status and click',
                  (early, any(p.startswith(b'result05') for p in late), b'status.val=25' in late), ([], True, True))
            pub.publish('display/nextion-out', request(5, 'getlhtime.sh'))
            pub.publish('display/nextion-out', request(9, 'getDMRnetwork.sh'))
            order = [p.split(b'.')[0] for t, p in screen.read(2.0) if p.startswith(b'result')]
            check('a request arriving during the delay is answered first', order, [b'result09', b'result05'])
            a = answers(5, 'getlhtime.sh', wait=2.0)
            check('getlhtime after a DMR call', bool(a) and re.fullmatch(r'result05\.txt="\d\d:\d\d/1\.1\|DMR"', a[0]) is not None, True)
            for name in ('D-Star', 'P25', 'NXDN', 'YSF'):
                pub.publish('host/json', '{"%s":{"action":"end","duration":3.1,"loss":6.4}}' % name)
                time.sleep(0.5)
                a = answers(5, 'getlhtime.sh', wait=2.0)
                check('getlhtime after a %s call' % name, bool(a) and re.fullmatch(r'result05\.txt="\d\d:\d\d/3\.1\|%s"' % name, a[0]) is not None, True)
            pub.publish('host/json', '{"DMR":{"action":"start","dst_id":1}}')
            pub.publish('host/json', '{"RSSI":{"value":-47}}')
            pub.publish('host/json', 'not json')
            time.sleep(0.5)

            check('getlhd before any call',
                  [a for a in answers(1, 'getlhd.sh')], ['result01.txt="na|na|na|Heard|Data|Available|No Last"'])
            rf = '{"DMR":{"action":"start","dst_id":14000215,"group":"yes","slot":2,"source":"rf","src_id":1000001,"src_info":"N0AAA"}}'
            pub.publish('host/json', rf)
            pub.publish('host/json', '{"RSSI":{"value":-47}}')
            pub.publish('host/json', '{"DMR":{"action":"end","ber":0.2756,"duration":1.08,"rssi":{"ave":-53,"max":-47,"min":-90},"slot":2}}')
            time.sleep(0.5)
            a = answers(1, 'getlhd.sh')
            check('getlhd after an RF call', bool(a) and re.fullmatch(r'result01\.txt="\d{4}-\d\d-\d\d\|\d\d:\d\d\|DMR\|N0AAA\|Sam\|Leeds, New Mexico, USA\|14000215\|N/A\|0\.3%"', a[0]) is not None, True)
            pub.publish('host/json', '{"DMR":{"action":"start","dst_id":14009990,"group":"yes","slot":2,"source":"network","src_id":9990,"src_info":"9990"}}')
            pub.publish('host/json', '{"DMR":{"action":"end","ber":0.0,"duration":10.2,"loss":1.6,"slot":2}}')
            time.sleep(0.5)
            a = answers(1, 'getlhd.sh')
            check('getlhd after a network call from an unknown ID', bool(a) and re.fullmatch(r'result01\.txt="[\d-]+\|\d\d:\d\d\|DMR\|9990\|\|N/A\|14009990\|2%\|0\.0%"', a[0]) is not None, True)
            pub.publish('host/json', '{"DMR":{"action":"start","dst_id":9,"group":"yes","slot":1,"source":"network","src_id":1000003,"src_info":""}}')
            pub.publish('host/json', '{"DMR":{"action":"end","ber":0.0,"duration":2.0,"loss":0.0,"slot":1}}')
            time.sleep(0.5)
            a = answers(1, 'getlhd.sh')
            check('getlhd: no src_info, call and name come from the ID file (slot 1)', bool(a) and '|N0CALL|Nobody|N/A|9|0%|0.0%' in a[0], True)
            pub.publish('host/json', '{"DMR":{"action":"end","ber":0.0,"duration":2.0,"slot":2}}')   # an end with no start
            time.sleep(0.5)
            a2 = answers(1, 'getlhd.sh')
            check('an end with no start leaves the last call alone', a2, a)
            # the last-8 pages: four callers each, newest first, one entry per callsign
            a = answers(2, 'getLH8.sh 0')
            check('getLH8 page 0: newest first, one entry per call', len(a) == 1 and re.fullmatch(
                r'result02\.txt="\d\d:\d\d:\d\d DMR N0CALL Nobody \|\d\d:\d\d:\d\d DMR 9990 NoName \|\d\d:\d\d:\d\d DMR N0AAA Sam New Mexico USA \|"', a[0]) is not None, True)
            for i, call in enumerate(['A1', 'A2', 'A3', 'A4', 'A5', 'A6', 'A7', 'A8', 'A9']):
                pub.publish('host/json', '{"DMR":{"action":"start","dst_id":9,"group":"yes","slot":2,"source":"network","src_id":%d,"src_info":"%s"}}' % (100 + i, call))
                pub.publish('host/json', '{"DMR":{"action":"end","ber":0.0,"duration":1.0,"loss":0.0,"slot":2}}')
            time.sleep(0.5)
            p0, p1, p2, p3 = [answers(2, 'getLH8.sh %d' % n)[0] for n in range(4)]
            check('getLH8 pages hold 4 each, newest first; an empty page is a lone |', (p0.count('|'), p0.split()[2], p1.count('|'), p2.count('|'), p3.count('|')), (4, 'A9', 4, 4, 1))
            check('getLH8 page 4 and a bad page are not answered', answers(2, 'getLH8.sh 4') + answers(2, 'getLH8.sh 1;2'), [])
            a = answers(1, 'getlhd.sh')
            check('getlhd is the latest call', bool(a) and '|DMR|A9|NoName|' not in a[0] and '|DMR|A9||' in a[0], True)
            pub.publish('host/json', '{"DMR":{"action":"late_entry","dst_id":14030093,"group":"yes","slot":2,"source":"network","src_id":3155780,"src_info":"KD8UJS"}}')
            pub.publish('host/json', '{"Text":{"mode":"DMR","slot":2,"value":"KD8UJS Jonesville, MI MMDVM"}}')
            pub.publish('host/json', '{"DMR":{"action":"end","ber":0.0,"duration":35.7,"loss":0.0,"slot":2}}')
            time.sleep(0.5)
            a = answers(1, 'getlhd.sh')
            check('a call joined part-way (late_entry) is recorded', bool(a) and '|DMR|KD8UJS|Al|Jonesville, USA|14030093|0%|0.0%' in a[0], True)
            check('and it heads the last-8 list', answers(2, 'getLH8.sh 0')[0].split('"')[1].split()[2], 'KD8UJS')

            def detail(args):
                got = answers(1, 'getLH1.sh' + args)
                return re.sub(r'\d{4}-\d\d-\d\d\|\d\d:\d\d', 'WHEN', got[0]) if got else None

            kd = 'result01.txt="WHEN|DMR|KD8UJS|Al|Jonesville, USA|14030093|0%|35.7"'
            check('getLH1: a caller heard, in detail with the duration', detail(' KD8UJS'), kd)
            check('getLH1: trailing spaces are trimmed', detail(' KD8UJS   '), kd)
            check('getLH1 without a callsign: the latest caller', detail(''), kd)
            check('getLH1: an RF call has no loss', detail(' N0AAA'), 'result01.txt="WHEN|DMR|N0AAA|Sam|Leeds, New Mexico, USA|14000215|N/A|1.1"')
            check('getLH1: not heard, found in the list by the part before "/"', detail(' N0ZZZ/Joe'), 'result01.txt="na|na|na|N0ZZZ/Joe|Jos?|Can|na|na|na"')
            check('getLH1: unknown callsign', detail(' X9XXX'), 'result01.txt="na|na|na|X9XXX||N/A|na|na|na"')
            def other(mode, start, end='"duration":3.5,"loss":2.0'):
                pub.publish('host/json', '{"%s":{"action":"start",%s}}' % (mode, start))
                pub.publish('host/json', '{"%s":{"action":"end",%s}}' % (mode, end))
                time.sleep(0.5)
                got = answers(1, 'getlhd.sh')
                return re.sub(r'\d{4}-\d\d-\d\d\|\d\d:\d\d', 'WHEN', got[0]) if got else None

            where = 'W1ABC|Pat|Dover, Ohio, USA'
            check('getlhd after a D-Star call: the reflector in the talkgroup place',
                  other('D-Star', '"src_callsign":"W1ABC   B","src_ext":"QSO1","dst_callsign":"CQCQCQ","reflector":"REF030 C"'),
                  'result01.txt="WHEN|D-Star|%s|REF030 C|2%%"' % where)
            check('getlhd after a YSF call: the DG-ID in the talkgroup place',
                  other('YSF', '"src_callsign":"W1ABC","dg-id":0,"reflector":"N5YX"'), 'result01.txt="WHEN|YSF|%s|DG-ID 0|2%%"' % where)
            check('getlhd after an NXDN call: no talkgroup, as the script; no loss given',
                  other('NXDN', '"src_info":"W1ABC","src_id":17461,"dst_id":65000', '"duration":6.6'), 'result01.txt="WHEN|NXDN|%s||N/A"' % where)
            check('getlhd after a P25 call: empty, the script has no P25 branch',
                  other('P25', '"src_info":"W1ABC","src_id":2000001,"dst_id":10100'), 'result01.txt=""')
            check('a P25 call heads the last-8 list with its mode',
                  answers(2, 'getLH8.sh 0')[0].split('"')[1].split('|')[0].split()[1:], ['P25', 'W1ABC', 'Pat', 'Ohio', 'USA'])
            check('getLH1 shows first and last name, and the talkgroup', detail(' W1ABC'), 'result01.txt="WHEN|P25|W1ABC|Pat Jones|Dover, Ohio, USA|10100|2%|3.5"')
            other('D-Star', '"src_callsign":"X9XXX","reflector":""')
            check('one entry per caller across modes, unknown callsigns kept',
                  [e.split()[1:3] for e in answers(2, 'getLH8.sh 0')[0].split('"')[1].split('|')[:2]], [['D-Star', 'X9XXX'], ['P25', 'W1ABC']])

            def info(args):
                got = answers(1, 'getuserinfo.sh' + args)
                return got[0].split('"')[1] if got else None

            leeds = 'Sam|Leeds|New Mexico|USA'
            check('getuserinfo: as the screen asks, commas around the callsign', info(' ,N0AAA, 3567'), leeds)
            check('getuserinfo: a bare callsign', info(' N0AAA 3567'), leeds)
            check('getuserinfo: without fields it is city, state, country', info(' N0AAA'), 'Leeds|New Mexico|USA')
            check('getuserinfo: single and paired fields', [info(' N0AAA %s' % f) for f in ('1', '2', '34')], ['1000001', 'N0AAA', 'Sam|'])
            check('getuserinfo: by DMR ID', info(' 1000001 2'), 'N0AAA')
            check('getuserinfo: what follows "/" or "-" is cut off', [info(' N0AAA/P 2'), info(' N0AAA-7 2')], ['N0AAA', 'N0AAA'])
            check('getuserinfo: part of a callsign or ID is not a match', [info(' N0AA 2'), info(' 100000 2')], ['Not Found'] * 2)
            check('getuserinfo: any case', info(' n0aaa 2'), 'N0AAA')
            check('getuserinfo: with commas, part of a callsign is not either', info(' ,N0AA, 2'), 'Not Found')
            check('getuserinfo: unknown callsign', info(' X9XXX 3567'), 'Not Found')
            check('getuserinfo: nothing to look up, or a field choice the script has not', [info(''), info(' N0AAA 99')], ['', ''])
            check('getuserinfo: shell characters are not answered', answers(1, 'getuserinfo.sh A;reboot') + answers(1, 'getuserinfo.sh $(id)'), [])
            check('no answer: "/" outside getLH1, or shell characters in it', answers(2, 'getLH8.sh /0') + answers(1, 'getLH1.sh A;reboot') + answers(1, 'getLH1.sh $(id)'), [])
            pub.publish('host/json', '{"DMR":{"action":"late_entry","dst_id":14009050,"group":"yes","slot":2,"source":"network","src_id":3101210,"src_info":"W4END"}}')
            pub.publish('host/json', '{"DMR":{"action":"lost","ber":0.0,"duration":11.46,"loss":12.6,"slot":2}}')
            time.sleep(0.5)
            a = answers(1, 'getlhd.sh')
            check('a lost call is recorded with its loss', bool(a) and '|DMR|W4END||N/A|14009050|13%|0.0%' in a[0], True)
            for label, number, command, prefix in [
                    ('restartMMDVM is never answered', 5, 'restartMMDVM.sh', b'\xf1'),
                    ('a command with shell characters', 9, 'getDMRnetwork.sh; reboot', b'\xf1'),
                    ('a command with a path trick', 9, '../../../bin/sh', b'\xf1'),
                    ('no reply wanted (F0)', 9, 'getDMRnetwork.sh', b'\xf0'),
                    ('reply number 0', 0, 'getDMRnetwork.sh', b'\xf1'),
                    ('reply number 40', 40, 'getDMRnetwork.sh', b'\xf1')]:
                check('no answer: ' + label, answers(number, command, prefix=prefix), [])
            def raw(text):
                screen.read(0.2)
                pub.publish('display/nextion-out', b'\xf1\x09' + text)
                return [p for t_, p in screen.read(1.0) if p.startswith(b'result09')]

            usual = raw(b'sudo /usr/local/etc/Nextion_Support/getDMRnetwork.sh')
            # the forms found in the 2026-12-04 screen file, and near relatives
            for label, text in [
                    ('new folder', b'sudo /home/pi-star/TGIFSpot/getDMRnetwork.sh'),
                    ('sudo twice', b'sudo sudo /home/pi-star/TGIFSpot/getDMRnetwork.sh'),
                    ('leading space', b' sudo /home/pi-star/TGIFSpot/getDMRnetwork.sh'),
                    ('misspelled folder', b'sudo /home/pi-star/TGIFSpotrt/getDMRnetwork.sh'),
                    ('no sudo', b'/home/pi-star/TGIFSpot/getDMRnetwork.sh'),
                    ('trailing space', b'sudo /home/pi-star/TGIFSpot/getDMRnetwork.sh ')]:
                got = raw(text)
                check('screen form accepted: ' + label, (len(got), got == usual), (1, True))
            for label, text in [
                    ('no folder at all', b'sudo getDMRnetwork.sh'),
                    ('another program first', b'sudo /bin/sh /x/getDMRnetwork.sh'),
                    ('shell characters in the folder', b'sudo /x;reboot/getDMRnetwork.sh'),
                    ('.sh followed by more', b'sudo /x/getDMRnetwork.shx')]:
                check('not accepted: ' + label, raw(text), [])
            # what is not supported is named in the log, without its arguments
            screen.read(0.3)
            for sent in (b'\xf0sudo /usr/local/etc/Nextion_Support/resetpw.sh HomeNet s3cretpw 90',
                         b'\xf1 /home/pi-star/TGIFSpot/setsystem.sh s3cretpw',
                         request(2, 'savewifistr.sh s3cretpw;x'),
                         b'\xf0sudo mount -o remount,rw /'):
                pub.publish('display/nextion-out', sent)
            check('unsupported commands: nothing sent to the screen',
                  [p for t_, p in screen.read(1.5) if p.startswith(b'result')], [])
            log.flush()
            said = open(tmp + '/log', errors='replace').read()
            for line in ('ignored: resetpw (no answer expected)',
                         'ignored: setsystem (no answer expected)', 'ignored: savewifistr (arguments not understood)'):
                check('log: ' + line, line in said, True)
            check('log: no arguments of those', ('s3cretpw' in said, 'HomeNet' in said), (False, False))
            # a command that cannot be read is named once in the log (first word only), as with Phil's 2026-12-09 screen
            for sent in (b'sudo /home/pi-star/TGIFSpot/setcolorset.sh6 30213 0 9900 65535',
                         b'sudo /home/pi-star/TGIFSpot/setcolorset.sh6 30213 0 9900 65535',
                         b'sudo /x/setsystem.shx s3cretpw'):
                raw(sent)
            log.flush()
            said = open(tmp + '/log', errors='replace').read()
            check('log: unreadable command named, once',
                  (said.count('not understood, ignored: "/home/pi-star/TGIFSpot/setcolorset.sh6"'),
                   'not understood, ignored: "/x/setsystem.shx"' in said), (1, True))
            check('log: no arguments of the unreadable ones', ('s3cretpw' in said, '30213' in said), (False, False))
        if wanted('colors'):
            # page colors: the file is read at each request
            def colors(args):
                got = answers(3, 'getcolorset.sh' + args)
                return got[0].split('"')[1] if got else None
            check('colors: no file, an empty answer', colors(' 0 MMDVM '), '||MMDVM||||')
            with open(tmp + '/themes', 'wb') as f:
                f.write(b'\r\n[MMDVM]\r\nTheme=4\r\nSplit=1\r\n[DMR]\r\n Theme = 5 \r\nSplit=0\r\n\t\r\n[D-Star]\r\nTheme=1\r\n'
                        b'[YSF]\r\nTheme=99\r\nSplit=1\r\n[P25]\r\nTheme=8\r\nSplit=1\r\n'
                        b'[Theme1]\r\nColor=Black\r\nCB1=0\r\nCT1=65535\r\nCB2=65535\r\nCT2=0\r\n'
                        b'[Theme4]\r\nColor=Blue\r\nCB1=2047\r\nCT1=14\r\nCB2=14\r\nCT2=2047\r\n'
                        b'[Theme5]\r\nCB1=63488\r\nCT1=65504\r\nCB2=65504\r\nCT2=63588\r\n'
                        b'[Theme8]\r\nCB1=70000\r\nCT1=1"x\r\nCB2=31\r\n')
            for label, args, want in [
                    ('the idle page, as the screen sends it', ' 0 MMDVM ', '4|1|MMDVM|2047|14|14|2047'),
                    ('the DMR page, spaces around =', ' 0 DMR ', '5|0|DMR|63488|65504|65504|63588'),
                    ('D-Star, no Split', ' 0 D-Star', '1||D-Star|0|65535|65535|0'),
                    ('a theme by number', ' 4', '4||Blue|2047|14|14|2047'),
                    ('a color set with no name', ' 5', '5||NA|63488|65504|65504|63588'),
                    ('a theme the file lacks', ' 0 YSF', '99|1|YSF||||'),
                    ('values that are not colors are left out', ' 0 P25', '8|1|P25|||31|'),
                    ('a page the file lacks', ' 0 M17', '||M17||||'),
                    ('an unknown page', ' 4 Theme4', '||NA||||'),
                    ('no argument', '', '||NA||||')]:
                check('colors: ' + label, colors(args), want)
            def modes(slot):
                got = answers(slot, 'getallmodecolors.sh')
                return got[0].split('"')[1] if got else None
            check('all mode colors, Colors 2: theme and split per page', modes(3), '4|1|5|0|99|1|||8|1|1|||')
            check('all mode colors, Colors 1 (result01): M17 first', modes(1), '||4|1|5|0|99|1|||8|1|1|')
            # the Colors 2 save buttons, as recorded 2026-12-05
            def themes():
                with open(tmp + '/themes', 'rb') as f:
                    return f.read()
            def saves(message):
                screen.read(0.2)
                pub.publish('display/nextion-out', message)
                back = [p for t_, p in screen.read(0.8) if p.startswith(b'result')]
                return back
            base = (b'\r\n[MMDVM]\r\nTheme=4\r\nSplit=1\r\n[DMR]\r\n Theme = 4 \r\nSplit=1\r\n\t\r\n[YSF]\r\nTheme=4\r\nSplit=1\r\n'
                    b'[NXDN]\r\nTheme=4\r\nSplit=1\r\n[P25]\r\nTheme=5\r\nSplit=1\r\n[D-Star]\r\nTheme=1\r\nSplit=1\r\n'
                    b'[M17]\r\nTheme=2\r\nSplit=1\r\n#####\r\n[Theme0]\r\nColor=Original\r\nCB1=2047\r\nCT1=0\r\nCB2=0\r\nCT2=2047\r\n'
                    b'[Theme1]\r\nCB1=0\r\nCT1=65535\r\nCB2=65535\r\nCT2=0')
            with open(tmp + '/themes', 'wb') as f:
                f.write(base)
            folder = b'sudo /usr/local/etc/Nextion_Support/'
            check('save modes: nothing sent back', saves(b'\xf0' + folder + b'setmodeset.sh 4 4 4 4 5 1 2'), [])
            check('save modes: the same themes leave the file alone', themes(), base)
            saves(b'\xf0' + folder + b'setmodesplit.sh 1 0 1 1 1 1 1')
            want = base.replace(b' Theme = 4 \r\nSplit=1', b' Theme = 4 \r\nSplit=0')
            check('save splits: only the DMR split changes', themes(), want)
            saves(b'\xf0' + folder + b'setmodeset.sh 0 12 4 4 5 1 3')
            want = (want.replace(b'[MMDVM]\r\nTheme=4', b'[MMDVM]\r\nTheme=0').replace(b' Theme = 4 ', b' Theme = 12 ')
                    .replace(b'[M17]\r\nTheme=2', b'[M17]\r\nTheme=3'))
            check('save modes: themes of three pages, longer and shorter', themes(), want)
            saves(b'\xf1' + folder + b'setcolorset.sh 0 34580 0 0 2047')
            want = want.replace(b'CB1=2047\r\nCT1=0', b'CB1=34580\r\nCT1=0')
            check('save a color set, as the screen sends it', themes(), want)
            saves(b'\xf1' + folder + b'setcolorset.sh 1 7 8 9 10')
            want = want.replace(b'CB1=0\r\nCT1=65535\r\nCB2=65535\r\nCT2=0', b'CB1=7\r\nCT1=8\r\nCB2=9\r\nCT2=10')
            check('save a color set: the last line has no line end', themes(), want)
            check('the saved set is what is read back', colors(' 0'), '0||Original|34580|0|0|2047')
            saves(b'\xf1' + folder + b'setmodecolor.sh DMR 3 1')                    # a mode box, as recorded 2026-12-15
            want = want.replace(b' Theme = 12 \r\nSplit=0', b' Theme = 3 \r\nSplit=1')
            check('mode box: theme and split of one page', themes(), want)
            check('mode box: read back (M17 pair first, then MMDVM, DMR...)', modes(1), '3|1|0|1|3|1|4|1|4|1|5|1|1|1')
            saves(b'\xf1' + folder + b'setmodecolor.sh MMDVM  0')                   # no set chosen: the split goes missing
            want = want.replace(b'[MMDVM]\r\nTheme=0\r\nSplit=1', b'[MMDVM]\r\nTheme=0\r\nSplit=')
            check('mode box with two spaces: theme 0, split blank, as the script', themes(), want)
            for label, sent in [('mode box: unknown mode', b'setmodecolor.sh Foo 1 1'), ('mode box: not a number', b'setmodecolor.sh DMR x 1'),
                                ('mode box: too many words', b'setmodecolor.sh DMR 1 1 1'), ('mode box: no mode', b'setmodecolor.sh '),
                                ('too few', b'setmodeset.sh 1 2 3'), ('too many', b'setmodesplit.sh 1 1 1 1 1 1 1 1'),
                                ('not a split', b'setmodesplit.sh 1 2 1 1 1 1 1'), ('not a color', b'setcolorset.sh 0 70000 0 0 0'),
                                ('not a number', b'setcolorset.sh 0 1;reboot 0 0 0'), ('no arguments', b'setcolorset.sh '),
                                ('a set the file lacks', b'setcolorset.sh 9 1 2 3 4')]:
                saves(b'\xf1' + folder + sent)
                check('not saved: ' + label, themes(), want)
            log.flush()
            said = open(tmp + '/log', errors='replace').read()
            check('log: saved, refused and missing lines', [s in said for s in ('setcolorset: saved', 'setmodeset: nothing to change',
                  'ignored: setmodeset (arguments not understood)', 'setcolorset: 4 of 4 values have no line')], [True] * 4)
            os.remove(tmp + '/themes')
            saves(b'\xf0' + folder + b'setmodeset.sh 4 4 4 4 5 1 2')
            check('save without a color file: none is made', os.path.exists(tmp + '/themes'), False)
            check('all mode colors: no file, every field empty', (modes(1), modes(3)), ('|' * 13, '|' * 13))
            check('colors: the file gone again', colors(' 0 MMDVM '), '||MMDVM||||')

        if wanted('modes'):
            # the Modes page: MMDVM-Host.ini is read at each request
            check('modes: no file, every field empty', (one(1, 'getallmodes.sh '), one(2, 'getallmodehang.sh ')), ('|' * 6, '|' * 11))
            with open(tmp + '/host.ini', 'wb') as f:
                f.write(b'[General]\nEnable=1\n[DMR]\nEnable=1\nModeHang=10\n[D-Star]\nEnable = 0\n[System Fusion]\nEnable=2\n'
                        b'[P25]\nEnable=0\nModeHang=5\n[POCSAG]\nEnable=0\n[DMR Network]\nEnable=1\nModeHang=10\n'
                        b'[NXDN Network]\nModeHang=abc\n[M17 Network]\nModeHang=7\n')
            check('modes: Enable of seven modes, 0 or 1, empty otherwise', one(1, 'getallmodes.sh '), '1|0||0||0|')
            check('modes: ModeHang of twelve sections, numbers only', one(2, 'getallmodehang.sh '), '||10|10|||5|||||7')
            check('modes: asked from the Hang page too (no trailing space)', one(1, 'getallmodes.sh'), '1|0||0||0|')
            os.remove(tmp + '/host.ini')
            check('modes: the file gone again', one(1, 'getallmodes.sh '), '|' * 6)
            # Apply Mode: the bytes recorded on 2026-12-06, from the screen's own folder; the helper is a stand-in
            def applied(args, prefix=b'\xf0'):
                if os.path.exists(tmp + '/applied'):
                    os.remove(tmp + '/applied')
                with open(tmp + '/apply.sh', 'w') as f:
                    f.write('echo "$*" >>%s/applied\necho "stand-in: done"\n' % tmp)
                pub.publish('display/nextion-out', prefix + b'sudo /usr/local/etc/Nextion_Support/setallmode.sh' + args)
                screen.read(1.5)
                return open(tmp + '/applied').read().split('\n')[:-1] if os.path.exists(tmp + '/applied') else []
            check('setallmode: no button touched, nothing run', applied(b'      '), [])
            check('setallmode: DMR on', applied(b' 1     '), ['apply 1 _ _ _ _'])
            check('setallmode: DMR off, D-Star on', applied(b' 0 1    '), ['apply 0 1 _ _ _'])
            check('setallmode: YSF, P25, NXDN; M17 left out', applied(b'   1 1 1 1'), ['apply _ _ 1 1 1'])
            check('setallmode: M17 alone, nothing run', applied(b'      1'), [])
            check('setallmode: bad values not run', (applied(b' 2     '), applied(b' 1;reboot'), applied(b' 1 1 1 1 1 1 1')), ([], [], []))
            os.remove(tmp + '/apply.sh')
            pub.publish('display/nextion-out', b'\xf0sudo /usr/local/etc/Nextion_Support/setallmode.sh 1')
            screen.read(1.5)
            said = open(tmp + '/log').read()
            check('setallmode: the helper\'s line and the failures are in the log',
                  [s in said for s in ('stand-in: done', 'M17 is not a mode', 'no mode button was touched', 'the helper could not be run')], [True] * 4)

        if wanted('menu'):
            # the Auxiliary Menu pages
            os.mkdir(tmp + '/bin')
            for name, line in (('MMDVM-Host', 'MMDVM-Host version 20261028 git #456ecdf'), ('DMRGateway', 'DMRGateway version 20261028-RD git #0000000'),
                               ('MMDVM-Display', 'MMDVM-Display version 20260828 git #4964375')):
                with open(tmp + '/bin/' + name, 'w') as f:
                    f.write('#!/bin/sh\necho "%s"\n' % line)
                os.chmod(tmp + '/bin/' + name, 0o755)
            with open(tmp + '/host.ini', 'wb') as f:
                f.write(b'[General]\nCallsign=W9SYS\nId=2999777\nDuplex=0\n[Modem]\nRXOffset=-50\nTXOffset=-50\nRXFrequency=445000000\n'
                        b'TXFrequency=445000000\n[DMR]\nWhiteList=1,2\n[DMR Network]\nGatewayAddress=127.0.0.1\nPassword="se|cret"\n')
            with open(tmp + '/gateway.ini', 'wb') as f:
                f.write(b'[DMR Network 1]\nEnabled=1\nName=BM_3103\nAddress=bm.example.net\n[DMR Network 2]\nEnabled=0\nName=TGIF_Network\nAddress=tgif.network\n'
                        b'[DMR Network 3]\nEnabled=x\nName=Mnet"x\n')
            with open(tmp + '/display.ini', 'wb') as f:
                f.write(b'[Nextion]\nBrightness=50\nIdleBrightness=20\n')
            with open(tmp + '/os-release', 'w') as f:
                f.write('NAME="Alpine Linux"\nID=alpine\n')
            with open(tmp + '/pistar-release', 'w') as f:
                f.write('Pi-Star OS\nBuild Date: 2026-12-06\nVersion: 2026.12.06.1\nAlpine Version: 3.23\n')
            with open(tmp + '/cpuinfo', 'w') as f:
                f.write('processor\t: 0\nBogoMIPS\t: 108.00\nModel\t\t: Raspberry Pi 4 Model B Rev 1.5\n')
            with open(tmp + '/meminfo', 'w') as f:
                f.write('MemTotal:         938756 kB\nMemFree:          754880 kB\nMemAvailable:     841352 kB\n')
            check('getgate 0: gateway flag, host address, whitelist', one(1, 'getgate.sh 0'), '1|127.0.0.1|1,2')
            check('getgate 1: networks enabled', one(1, 'getgate.sh 1'), '1|1|0||||')
            check('getgate 2: network addresses', one(2, 'getgate.sh 2'), '1|bm.example.net|tgif.network||||')
            check('getgate 3: network names, bad characters dropped', one(3, 'getgate.sh 3'), '1|BM_3103|TGIF_Network|Mnetx|||')
            check('getgate with no or an odd argument: not answered', (answers(1, 'getgate.sh '), answers(1, 'getgate.sh 7'), answers(1, 'getgate.sh 0 1')), ([], [], []))
            check('getsystem', one(1, 'getsystem.sh'), '-50|-50|445000000|445000000|2999777|W9SYS|0')
            with open(tmp + '/host.ini', 'ab') as f:
                f.write(b'[Info]\nRXFrequency=146520000\nTXFrequency=146520000\n')
            check('getsystem: the Pi-Star 4 layout (frequencies in [Info]) is used when there is one', one(1, 'getsystem.sh'), '-50|-50|146520000|146520000|2999777|W9SYS|0')
            check('getpiprofile, with the password the page shows and corrects', one(1, 'getpiprofile.sh'), '0|Current|-50|-50|146520000|146520000||1,2|secret')
            check('getnextion: no driver section, brightness from the display file', one(1, 'getnextion.sh'), '||||50|20|')
            check('getversions: host, gateway and display, \\r between version and git', one(2, 'getversions.sh'), '20261028\\r#456ecdf|20261028-RD\\r#0000000|20260828')
            check('getinfo', one(1, 'getinfo.sh'), 'Alpine Linux|2026.12.06.1|Raspberry Pi 4 Model B Rev 1.5|MemTotal:938756kB|MemAvailable:841352kB|AlpineVersion:3.23')
            log.flush()
            said = open(tmp + '/log', errors='replace').read()
            check('log: the answers of getpiprofile and getsystem, the password as xxxx', ('secret' in said, '|1,2|xxxx' in said, 'W9SYS' in said, '2999777' in said), (False, True, True, True))
            check('log: but the others are', ('getgate 0 -> result01.txt = 1|127.0.0.1|1,2' in said), True)
        if wanted('wifi'):
            with open(tmp + '/scan.sh', 'w') as f:
                f.write('#!/bin/sh\n')
                f.write('m=$(cat %s/scanmode 2>/dev/null)\n' % tmp)
                f.write('if [ "$m" = slow ]; then echo slow2 > %s/scanmode; echo "Signal level=-60 dBm"; echo \'ESSID:"Only"\'; exit; fi\n' % tmp)
                f.write('if [ "$m" = slow2 ]; then for x in "-70 Weak" "-40 Strong" "-60 Only"; do set -- $x; echo "Signal level=$1 dBm"; echo "ESSID:\\"$2\\""; done; exit; fi\n')
                for i in range(1, 12):
                    f.write('echo \'                    ESSID:"Net%d"\'\n' % i)
                f.write('echo \'                    ESSID:"Net1"\'\necho \'                    ESSID:"\\x00\\x00"\'\necho \'                    ESSID:""\'\n')
            os.chmod(tmp + '/scan.sh', 0o755)
            def put(path, data):
                with open(tmp + path, 'w') as f:
                    f.write(data)

            def got(path):
                with open(tmp + path) as f:
                    return f.read()

            def fresh(data=''):
                put('/profiles.ini', data)

            def ini(*nets):
                return ''.join('[Profile%d]\nssid=%s\npassword=%s\npriority=%s\nid_str=%s\n\n' % ((n,) + net) for n, net in enumerate(nets))

            empty = ('', '', '', '')
            saved = ini(('HomeNet', 'hunter2pw', '1', ''), ('Shop Net', 'plainpass', '3', 'shop'), empty, empty, empty)
            fresh()
            check('an empty file: five empty profiles are made', (one(1, 'getallwifi.sh'), got('/profiles.ini')), ('||||||||||||||', ini(empty, empty, empty, empty, empty)))
            put('/profiles.ini', saved)
            check('getallwifi: SSIDs, priorities, ID strings of the saved profiles', one(1, 'getallwifi.sh'), 'HomeNet|Shop Net||||1|3|||||shop|||')
            check('getwifiprofile 0', one(2, 'getwifiprofile.sh 0'), '0|HomeNet|hunter2pw|1|')
            check('getwifiprofile 1: a name with a space, an ID string', one(2, 'getwifiprofile.sh 1'), '1|Shop Net|plainpass|3|shop')
            check('getwifiprofile 4: an empty slot', one(2, 'getwifiprofile.sh 4'), '4||||')
            check('getwifiprofile: bad or missing numbers not answered', (answers(2, 'getwifiprofile.sh '), answers(2, 'getwifiprofile.sh 5'), answers(2, 'getwifiprofile.sh 0 1')), ([], [], []))
            check('reading does not change the file', got('/profiles.ini'), saved)
            check('getwifilist 1: nine names, no repeats, none hidden', one(1, 'getwifilist.sh 1 '), 'Net1|Net2|Net3|Net4|Net5|Net6|Net7|Net8|Net9')
            check('getwifilist 2: the rest', one(1, 'getwifilist.sh 2'), 'Net10|Net11|||||||')
            with open(tmp + '/scanmode', 'w') as f:
                f.write('slow')
            check('getwifilist: a first read of one network is read again, strongest first', one(1, 'getwifilist.sh 1 '), 'Strong|Only|Weak||||||')
            os.remove(tmp + '/scanmode')
            check('getwifilist: another page not answered', answers(1, 'getwifilist.sh 3'), [])
            os.remove(tmp + '/profiles.ini')
            check('no profiles file: empty fields, and why in the log', (one(1, 'getallwifi.sh'), 'cannot read ' + tmp + '/profiles.ini' in got('/log')), ('||||||||||||||', True))
            fresh('# mine\n' + saved)
            check('a file with comments is read and kept', (one(2, 'getwifiprofile.sh 0'), got('/profiles.ini')), ('0|HomeNet|hunter2pw|1|', '# mine\n' + saved))
            said = open(tmp + '/log').read()
            check('log: Wi-Fi answers shown, passwords as xxxx', ('hunter2pw' in said, 'plainpass' in said, '0|HomeNet|xxxx|1|' in said, '1|Shop Net|xxxx|3|shop' in said, '4||||' in said, 'Net5' in said), (False, False, True, True, True, True))
            # the Save buttons write the file and nothing else
            fresh()

            def press(command):
                pub.publish('display/nextion-out', b'\xf0sudo /home/pi-star/TGIFSpot/' + command.encode())
                time.sleep(0.6)

            def slot(n):
                return got('/profiles.ini').split('[Profile%d]\n' % n)[1].split('\n\n')[0]

            press('savewifiprofile.sh 3 Stage1-Test dummypw77 0')            # as recorded 2026-12-13
            check('Save: the chosen profile is written', slot(3), 'ssid=Stage1-Test\npassword=dummypw77\npriority=0\nid_str=None')
            check('Save: Load reads it back', one(2, 'getwifiprofile.sh 3'), '3|Stage1-Test|dummypw77|0|None')
            press('savewifiprofile.sh 2 "Two Words" "a&b/c\\1$d" 55')
            check('Save: quoted words and odd characters are kept as typed', slot(2), 'ssid=Two Words\npassword=a&b/c\\1$d\npriority=55\nid_str=None')
            press('savewifiprofile.sh 4 NoPri pw4')
            check('Save without a priority: (10-n)*10+n', slot(4), 'ssid=NoPri\npassword=pw4\npriority=64\nid_str=None')
            press('savewifiprofile.sh 0 HomeNet changedpw 9')
            check('Save over a profile again', one(2, 'getwifiprofile.sh 0'), '0|HomeNet|changedpw|9|None')
            press('savewifiprofile.sh 1 FiveNet pw5 70 GGGG')                # five values, 2026-12-15 tag
            check('Save: the fifth value is id_str', slot(1), 'ssid=FiveNet\npassword=pw5\npriority=70\nid_str=GGGG')
            check('Save: Load reads id_str back', one(2, 'getwifiprofile.sh 1'), '1|FiveNet|pw5|70|GGGG')
            press('savewifiprofile.sh 3 BadPri pw3 abc')
            check('Save: a priority that is not digits gets the default, as the script', slot(3), 'ssid=BadPri\npassword=pw3\npriority=73\nid_str=None')
            press('savewifiprofile.sh 1   ')
            check('Save of blank fields clears the profile', slot(1), 'ssid=\npassword=\npriority=91\nid_str=None')
            check('and the List line is blank', one(1, 'getallwifi.sh').split('|')[1], '')
            before = got('/profiles.ini')
            for bad in ('', ' 5 a b 1', ' x a b 1', ' 1 My Net pw 5 GGGG x'):
                press('savewifiprofile.sh' + bad)
            check('Save: no number, a wrong number or too many words changes nothing', got('/profiles.ini'), before)
            press('savewifipri.sh 50 40 30 20 10')
            check('savewifipri: the five priorities', [slot(n).split('\n')[2] for n in range(5)], ['priority=%d' % v for v in (50, 40, 30, 20, 10)])
            press('savewifistr.sh a0 b1 c2 d3 e4')
            check('savewifistr: the five ID strings', [slot(n).split('\n')[3] for n in range(5)], ['id_str=' + v for v in ('a0', 'b1', 'c2', 'd3', 'e4')])
            check('and nothing else changed', slot(2), 'ssid=Two Words\npassword=a&b/c\\1$d\npriority=30\nid_str=c2')
            press('savewifipri.sh 7 8 9')
            check('three values: the rest are blanked, as the script does', [slot(n).split('\n')[2] for n in range(5)], ['priority=7', 'priority=8', 'priority=9', 'priority=', 'priority='])
            before = got('/profiles.ini')
            press('savewifipri.sh 1 2')
            press('savewifistr.sh x y')
            check('fewer than three values changes nothing', got('/profiles.ini'), before)
            said = open(tmp + '/log').read()
            # Apply and Reset Lan go to the root helper: the name and password down a pipe
            with open(tmp + '/wifi.sh', 'w') as f:
                f.write('#!/bin/sh\n{ echo "$*"; cat; echo END; } >> %s/wifi.got\n' % tmp)
            os.chmod(tmp + '/wifi.sh', 0o755)

            def helper(payload):
                put('/wifi.got', '')
                pub.publish('display/nextion-out', payload)
                time.sleep(0.8)
                return got('/wifi.got')

            sh = b'sudo /home/pi-star/TGIFSpot/'
            check('Apply, single: as recorded', helper(b'\xf0' + sh + b'setwifi.sh aa bb'), 'single\naa\nbb\nEND\n')
            check('Apply, single, blank fields', helper(b'\xf0' + sh + b'setwifi.sh  '), 'single\n\n\nEND\n')
            check('Apply, single, no password typed', helper(b'\xf0' + sh + b'setwifi.sh homenet ""'), 'single\nhomenet\n\nEND\n')
            check('Apply, multi', helper(b'\xf0' + sh + b'setwifi2.sh'), 'multi\nEND\n')
            check('Reset Lan: as recorded', helper(b'\xf1sudo sudo wpa_cli -i wlan0 reconfigure'), 'reset\nEND\n')
            check('another wpa_cli command is not run', helper(b'\xf1sudo sudo wpa_cli -i wlan0 disconnect'), '')
            helper(b'\xf0' + sh + b'setwifi.sh homenet s3cretpw7')
            check('log: Apply shown, no password', ('s3cretpw7' in got('/log'), 'setwifi: one network, homenet, password xxxx' in got('/log')), (False, True))
            check('log: saves shown, passwords as xxxx', ('dummypw77' in said, 'changedpw' in said, 'a&b' in said, 'saved profile 3 = Stage1-Test|xxxx|0|None' in said), (False, False, False, True))
        if wanted('flash'):
            os.mkdir(tmp + '/spot')

            def copier(body):
                with open(tmp + '/copy.sh', 'w') as f:
                    f.write('echo "$*" >>%s/copy.got\n%s\n' % (tmp, body))
                open(tmp + '/copy.got', 'w').close()

            def ask(number, command):
                pub.publish('display/nextion-out', request(number, command, b'\xf1'))

            def results(wait):
                return [p.decode() for t, p in screen.read(wait) if t == 'display/nextion-in' and p.startswith(b'result')]

            def ran():
                with open(tmp + '/copy.got') as f:
                    return f.read()

            def flashes(body):
                with open(tmp + '/flash.sh', 'w') as f:
                    f.write('echo run >>%s/flash.got\n%s\n' % (tmp, body))
                open(tmp + '/flash.got', 'w').close()

            def presses():
                with open(tmp + '/flash.got') as f:
                    return f.read().count('run')

            def tap(payload, wait=1.2):
                pub.publish('display/nextion-out', payload)
                return results(wait)

            flashes('echo started')
            check('OK to Flash: the loader is started, nothing written over the page', (tap(b'\xfb'), presses()), ([], 1))
            check('OK to Flash: the FB 06 form', (tap(b'\xfb\x06'), presses()), ([], 2))
            check('OK to Flash: other requests with that byte are not it', (tap(b'\xfb\x01'), presses()), ([], 2))
            command = b'sudo /home/pi-star/Scripts/flash5.sh'
            check('OK to Flash: screen tag 2026-12-22-F runs flash5.sh', (tap(b'\xf0' + command), presses()), ([], 3))
            check('OK to Flash: the same with a space after it', (tap(b'\xf0' + command + b' '), presses()), ([], 4))
            check('OK to Flash: the menu script and arguments are not the button',
                  (tap(b'\xf0sudo /home/pi-star/Scripts/flash5b.sh'), tap(b'\xf0' + command + b' --run'), presses()), ([], [], 4))
            flashes('echo "ERROR: no screen file. Press GIT Copy first"; exit 1')
            check('OK to Flash: why it did not start is shown', tap(b'\xfb'),
                  ['result02.txt="ERROR: no screen file. Press GIT Copy first"'])
            flashes('exit 1')
            check('OK to Flash: nothing printed is an error on the screen', tap(b'\xfb'),
                  ['result02.txt="ERROR: load did not start. Run Update"'])
            with open(tmp + '/flash.result', 'w') as f:
                f.write('ERROR: another program still has the port\n')
            check('a load that failed later is shown, once', results(5), ['result02.txt="ERROR: another program still has the port"'])
            os.remove(tmp + '/flash.result')

            ask(2, 'checkfortft.sh')
            got = [p for t, p in screen.read(1.5) if t == 'display/nextion-in']
            check('checkfortft: the page is refreshed a second time', got.count(b'click S0,1'), 2)

            missing = 'result02.txt="No TFT File Available to Flash - Try Again"'
            ask(2, 'checkfortft.sh')
            check('no screen file', results(1.2), [missing])
            open(tmp + '/spot/NX4832K035.tft', 'w').close()
            stamp = time.mktime((2026, 12, 22, 14, 5, 9, 0, 0, -1))
            os.utime(tmp + '/spot/NX4832K035.tft', (stamp, stamp))
            ask(2, 'checkfortft.sh')
            check('screen file, no tag', results(1.2), ['result02.txt="NX4832K035.tft 2026-12-22 14:05\\r Repo Tag: none"'])
            with open(tmp + '/spot/tag.txt', 'w') as f:
                f.write('v1"x\nmore\n')
            found = 'result02.txt="NX4832K035.tft 2026-12-22 14:05\\r Repo Tag: v1x"'
            ask(2, 'checkfortft.sh')
            check('screen file and tag', results(1.2), [found])

            done = 'result01.txt="NX4832K035 Ready to Flash!\\r v1 3 secs"'
            def flag(args):
                ask(1, 'getflag.sh' + args)
                return results(1.2)

            def said(value):
                return ['result01.txt="%s"' % value]

            check('getflag: no table', flag(' N0AAA'), said('Not Found'))
            with open(tmp + '/spot/flags.txt', 'w') as f:
                f.write('# prefix flag [user picture]\nN 246\nN0 100\nEA 216\nEA7KDO 216 295\nVE 59\r\n\nBAD\n')
            check('getflag: longest prefix, a user picture, as the screen puts commas',
                  [flag(' ,N0AAA,'), flag(' N1AAA'), flag(' ea7kdo'), flag(' EA1AA')],
                  [said('100|'), said('246|'), said('216|295'), said('216|')])
            check('getflag: what follows "/" or "-" is cut off, CRLF line',
                  [flag(' VE3RD/P'), flag(' VE3RD-7')], [said('59|')] * 2)
            check('getflag: unknown, nothing, a line with no flag',
                  [flag(' X9XXX'), flag(''), flag(' BAD')], [said('Not Found')] * 3)
            check('getflag: shell characters are not answered', flag(' A;reboot'), [])
            os.remove(tmp + '/spot/flags.txt')
            copier('sleep 2\necho chatter\nprintf "NX4832K035 Ready to Flash!\\r v1 3 secs\\n"')
            ask(1, 'gitcopy.sh NX4832K035 Upgrade')
            ask(2, 'checkfortft.sh')
            ask(1, 'gitcopy.sh NX4832K035 Upgrade')
            check('Upgrade: nothing while it runs', results(1.2), [])
            check('then the last line, and checkfortft after it', results(2.5), [done, found])
            check('run once, with the screen\'s arguments', ran(), 'NX4832K035 Upgrade\n')

            copier('echo "ERROR: Original package is for Pi-Star 4 only"; exit 1')
            ask(1, 'gitcopy.sh NX4832K035-Original')
            check('Original: the refusal is shown', results(1.5), ['result01.txt="ERROR: Original package is for Pi-Star 4 only"'])
            copier('exit 1')
            ask(1, 'gitcopy.sh NX4832K035-Original')
            check('nothing printed is an error on the screen', results(1.5), ['result01.txt="ERROR: download did not run. Reinstall screen support"'])
            copier('echo ran')
            ask(1, 'gitcopy.sh NX3224K024')
            check('another download is refused, not run', (results(1.2), ran()), (['result01.txt="ERROR: not a download this knows"'], ''))

            for name in ('NX4832K035 Beta', 'NX4832K035-Beta', 'NX4832K035-PS45'):
                copier('echo ok')
                ask(1, 'gitcopy.sh ' + name)
                check('older name: ' + name, (results(1.2), ran()), (['result01.txt="ok"'], name + '\n'))

            for line in ('wget -qO- github.com/TGIF-Network/Scripts/raw/main/update.sh|sh',
                         "sudo sh -c 'wget -qO /tmp/tgif-update.sh https://raw.githubusercontent.com/TGIF-Network/Scripts/main/update.sh && sh /tmp/tgif-update.sh'"):
                copier('echo "Scripts Directory Updated: 2026-12-30-A"')
                ask(3, line)
                check('Update Scripts: ' + line[:12], (results(1.2), ran()),
                      (['result03.txt="Scripts Directory Updated: 2026-12-30-A"'], 'Scripts\n'))
            copier('echo ran')
            ask(3, 'wget -qO- github.com/Someone-Else/Scripts/raw/main/update.sh|sh')
            check("another repo's update.sh is not taken", (results(1.2), ran()), ([], ''))

            copier('sleep 1.5\necho late')
            ask(1, 'gitcopy.sh NX4832K035 Upgrade')
            ask(9, 'getDMRnetwork.sh')
            check('back on the main page: the result is not sent', [r for r in results(2.5) if not r.startswith('result09')], [])
            with open(tmp + '/log') as f:
                check('but it is logged', 'late (not shown' in f.read(), True)
        if wanted('weather'):
            def fetcher(body):
                with open(tmp + '/fetch.sh', 'w') as f:
                    f.write('echo "$1" >> %s/fetch.urls\n%s\n' % (tmp, body))

            def urls():
                try:
                    with open(tmp + '/fetch.urls') as f:
                        return f.read().split()
                except FileNotFoundError:
                    return []

            def weather(args='', wait=1.5, number=1):
                return answers(number, 'getweather.sh' + args, wait=wait)

            def said(value):
                return ['result01.txt="%s"' % value]

            def forecast(t, code, direction):
                return ('{"latitude":1,"current_units":{"temperature_2m":"x"},"current":{"time":"2026-12-20T13:15",'
                        '"temperature_2m":%s,"relative_humidity_2m":76,"apparent_temperature":-1.5,"weather_code":%d,'
                        '"wind_speed_10m":25.6,"wind_direction_10m":%d,"is_day":1}}' % (t, code, direction))

            def serve(*a):
                with open(tmp + '/forecast.json', 'w') as f:
                    f.write(forecast(*a))

            with open(tmp + '/host.ini', 'w') as f:
                f.write('[General]\nCallsign=WB0TST\n')
            fetcher('cat %s/forecast.json' % tmp)
            serve(6.4, 2, 225)
            check('getweather: no location set', weather(), said('NA|NA|No location set'))
            with open(tmp + '/mcp.ini', 'w') as f:
                f.write('[radio]\nlatitude=0\nlongitude=0.0\nlocation=Nowhere\n')
            check('getweather: 0,0 is no location', (weather(), urls()), (said('NA|NA|No location set'), []))
            with open(tmp + '/mcp.ini', 'w') as f:
                f.write('[dashboard]\npassword=x\n[radio]\nLongitude=-79.5149\nlocation="Grims|by"\nlatitude=43.1966\n')
            fetcher('sleep 2\nexit 1')
            pub.publish('display/nextion-out', request(1, 'getweather.sh'))
            pub.publish('display/nextion-out', request(9, 'getDMRnetwork.sh'))
            check('getweather: the page was left while fetching, nothing is written to it',
                  [p for t, p in screen.read(3.5) if p.startswith(b'result01')], [])
            def hostmode(name):
                pub.publish('host/json', '{"MMDVM":{"mode":"%s"}}' % name)

            fetcher('sleep 2\nexit 1')
            pub.publish('display/nextion-out', request(1, 'getweather.sh'))
            hostmode('DMR')
            check('getweather: a call while fetching does not stop the answer',
                  [p for t, p in screen.read(3.5) if p.startswith(b'result01')] != [], True)
            hostmode('idle')
            fetcher('exit 1')
            check('getweather: no answer and nothing kept', weather(), said('NA|NA|Weather not available'))
            fetcher('cat %s/forecast.json' % tmp)
            fahrenheit = said('6|F|Partly cloudy|76|26|mph|SW|-2|2|1|Grimsby|13:15')
            check('getweather: a US call sign gets F', weather(), fahrenheit)
            url = urls()[-1]
            check('getweather: the location is sent with 2 decimals, in F and mph',
                  ('latitude=43.20&longitude=-79.51&' in url, url.endswith('&temperature_unit=fahrenheit&wind_speed_unit=mph'),
                   url.startswith('https://api.open-meteo.com/v1/forecast?')), (True, True, True))
            count = len(urls())
            serve(30.0, 0, 0)
            check('getweather: kept for 30 minutes, nothing fetched', (weather(), len(urls())), (fahrenheit, count))
            serve(-2.5, 53, 350)
            check('getweather C: its own answer, rounding away from zero, north, drizzle', weather(' C'),
                  said('-3|C|Drizzle|76|26|km/h|N|-2|53|1|Grimsby|13:15'))
            check('getweather C: km/h asked for', urls()[-1].endswith('&wind_speed_unit=kmh'), True)

            with open(tmp + '/host.ini', 'w') as f:
                f.write('[General]\nCallsign=VE3TST\n')
            check('getweather: another call sign gets C, the kept one', weather(), said('-3|C|Drizzle|76|26|km/h|N|-2|53|1|Grimsby|13:15'))

            def transmission(of):
                pub.publish('host/json', '{"%s":{"action":"end","duration":2.0,"loss":0.0,"slot":2}}' % of)
                time.sleep(0.3)
                screen.read(0.3)

            transmission('DMR')
            check('getDMRnetwork after a DMR call', len(answers(9, 'getDMRnetwork.sh')), 1)
            for name in ('D-Star', 'YSF', 'P25', 'NXDN', 'M17'):
                transmission(name)
                check('getDMRnetwork after a %s call: nothing, as the script' % name, answers(9, 'getDMRnetwork.sh'), [])
            transmission('DMR')
            check('and after DMR again', len(answers(9, 'getDMRnetwork.sh')), 1)
            pub.publish('dmr-gateway/network', '{"network":{"locked":true,"id":2,"name":"TGIF_Network"}}', retain=True)
            time.sleep(0.5)
            screen.read(0.3)

            def line():
                pub.publish('display/nextion-out', request(9, 'getDMRnetwork.sh'))
                return [p.decode() for t, p in screen.read(1.5) if p.startswith((b'result', b'MMDVM.t105', b'click'))]

            check('the network is also written over the top line, after the click', line(),
                  ['result09.txt="DMR TGIF GW:2"', 'click S0,1', 'MMDVM.t105.txt="DMR TGIF GW:2"'])
            transmission('D-Star')
            check('but not after a D-Star call', line(), [])
            transmission('DMR')
            pub.publish('dmr-gateway/network', '{"network":{"locked":false}}', retain=True)
            time.sleep(0.5)
            screen.read(0.3)
            check('and NA is not written over it', line(), ['result09.txt="NA|NA|NA"', 'click S0,1'])

        if ONLY:
            if 'stuck' in ONLY:
                proc.terminate()                    # the recovery tests start a listener of their own
                proc.wait(10)
                stuck_screen(binary, tmp)
            print('only %s: the other sections were not run' % ', '.join(sorted(ONLY)))
            raise Quick
        if QUICK:
            print('quick run: the restart, broker-wait, stuck-screen and Release TG tests were skipped')
            raise Quick
        mode('DMR')
        check('requests are answered while the host is in DMR mode', len(answers(9, 'getDMRnetwork.sh')), 1)
        mode('idle')
        check('no timed heartbeat at idle', [p for t, p in screen.read(3.5) if t == 'display/nextion-in'], [])
        mode('YSF')
        pub.publish('display/nextion-out', b'\xf1 /home/pi-star/Scripts/restartMMDVM.sh')    # as the screen sends it
        check('restartMMDVM from the screen sends nothing back', [p for t, p in screen.read(1.5) if t == 'display/nextion-in'], [])
        second = subprocess.run([binary, '-p', str(PORT)], capture_output=True, timeout=10)
        check('a second copy refuses to start', (second.returncode, b'already running' in second.stderr), (3, True))
        check('the first copy keeps running', proc.poll(), None)
        pub.publish('display/nextion-out', b'reboot')
        pub.publish('display/nextion-out', b'\xf1')
        pub.publish('display/nextion-out', b'')
        time.sleep(0.5)
        check('odd and short messages leave it running', proc.poll(), None)
        check('still answers afterwards', len(answers(9, 'getDMRnetwork.sh')), 1)
        early = open(tmp + '/early', 'w')
        waiter = subprocess.Popen([binary, '-p', '1884'], stdout=early, stderr=subprocess.STDOUT)
        time.sleep(2.5)
        check('no broker yet: waits instead of quitting', waiter.poll(), None)
        with open(tmp + '/late.conf', 'w') as f:
            f.write('user root\nlistener 1884 127.0.0.1\nallow_anonymous true\n')
        late = subprocess.Popen(['mosquitto', '-c', tmp + '/late.conf'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(15)
        said = open(tmp + '/early').read()
        check('connects when the broker appears, said it was waiting once',
              (said.count('waiting for the broker'), 'connected' in said), (1, True))
        for p in (waiter, late):
            p.terminate()
            p.wait(10)
        proc.terminate()
        proc.wait(10)
        stuck_screen(binary, tmp)
        release_tg(binary, tmp)
    except Quick:
        pass
    finally:
        fake.kill()
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        broker.terminate()
    log.flush()
    print('--- listener output ---')
    print(open(tmp + '/log').read()[-1500:])
    print('%d failure(s)' % failures)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
