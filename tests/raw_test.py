#!/usr/bin/env python3
"""Route calls through a real DMRGateway using the installer's raw mode rules.

    python3 -u tests/raw_test.py <DMRGateway>     (inside a network namespace; needs mosquitto)
"""
import os, subprocess, sys, time
import netlock_test as t

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'install', 'netlock-setup.sh')
BODY = open(SCRIPT).read().replace('\nmain "$@"\n', '\n')


def rules(mode, name, raw):
    num, _, prefix = t.NETS[name]
    digit = str(prefix % 10)
    return subprocess.run(['sh', '-c', BODY + '\nrules %d %s %d N0CALL %d 1' % (mode, digit, num, name == raw)],
                          capture_output=True, text=True, check=True).stdout.split()


class Raw(t.Rig):
    mode, raw = 8, t.TGIF

    def config(self, start_net):
        out, name = [], None
        for line in super().config(start_net).split('\n'):
            if line.startswith('['):
                name = None
            if line.startswith('Name=') and line[5:] in t.NETS:
                name = line[5:]
                out.append(line)
                continue
            if name and 'Rewrite' in line:
                if line.startswith('TGRewrite0='):
                    out += rules(self.mode, name, self.raw)
                continue
            out.append(line)
        return '\n'.join(out)


broker = subprocess.Popen(['mosquitto', '-p', '1883'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3)
try:
    r = Raw(sys.argv[1], 'MNet')
    try:
        t.check('plain 31665 goes to the raw network, not the main one', r.key(31665), {t.TGIF: 31665})
        t.check('then only the raw network is heard, untranslated', r.heard(), {t.TGIF: 31665})
        t.check('15031665 goes to MNet as 31665', r.key(15031665), {t.MNET: 31665})
        t.check('then only MNet heard', r.heard(), {t.MNET: 15031665})
        t.check('11000091 reaches the main network', r.key(11000091), {t.BM: 91})
        t.check('plain private call goes to the raw network', r.key(3141234, private=True), {t.TGIF: 3141234})
        t.check('prefixed private call to MNet', r.key(15000999, private=True), {t.MNET: 999})
        t.check('prefixed private call to the main network', r.key(11000999, private=True), {t.BM: 999})
    finally:
        r.close()
    Raw.mode = 7
    r = Raw(sys.argv[1], 'MNet')
    try:
        t.check('mode 7: plain 31665 to the raw network', r.key(31665), {t.TGIF: 31665})
        t.check('mode 7: 5000091 to MNet', r.key(5000091), {t.MNET: 91})
        t.check('mode 7: short private call to the raw network', r.key(999, private=True), {t.TGIF: 999})
        t.check('mode 7: prefixed private call to MNet', r.key(5000999, private=True), {t.MNET: 999})
    finally:
        r.close()
finally:
    broker.terminate()
print('%d failure(s)' % t.failures)
sys.exit(1 if t.failures else 0)
