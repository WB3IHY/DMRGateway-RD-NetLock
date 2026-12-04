#!/usr/bin/env python3
"""Callers and talkgroups blocked from the networks ([General] NetDropID), through a real DMRGateway.

    python3 -u tests/drop_test.py <DMRGateway>     (inside a network namespace; needs mosquitto)
"""
import subprocess, sys, time
import netlock_test as t


def call(r, name, tg, private=False, src=2000001):
    """A call from a network's master; return the destinations the radio got."""
    r.got = []
    s = r.masters[name]
    dst = t.MY_ID if private else tg
    r.over(lambda p: s.sendto(p, r.peer[name]), src, dst, private, [t.VOICE_HEADER, 'sync', t.VOICE_TERM])
    return sorted({d for w, d, _ in r.got if w == 'radio'})


broker = subprocess.Popen(['mosquitto', '-p', '1883'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3)
try:
    r = t.Rig(sys.argv[1], None)
    try:
        t.check('without the setting, TG9998 from TGIF reaches the radio', call(r, t.TGIF, 9998), [14009998])
    finally:
        r.close()
    for start, label in ((None, 'lock off'), (4, 'locked to TGIF')):
        r = t.Rig(sys.argv[1], start, general=['NetDropID=9998'])
        try:
            t.check(label + ': TG9998 from TGIF is blocked', call(r, t.TGIF, 9998), [])
            t.check(label + ': another talkgroup is heard right after', call(r, t.TGIF, 31665), [14031665])
            t.check(label + ': a neighbouring number is not blocked', call(r, t.TGIF, 9990), [14009990])
            r.pump(25)
            t.check(label + ': caller 9998 on another talkgroup is blocked (the announcement)', call(r, t.TGIF, 31665, src=9998), [])
            t.check(label + ': the next caller there is heard', call(r, t.TGIF, 31665), [14031665])
            t.check(label + ': a private call from caller 9998 is blocked', call(r, t.TGIF, 0, private=True, src=9998), [])
            r.pump(25)
            t.check(label + ': a private call from 9990 is not (parrot)', call(r, t.TGIF, 0, private=True, src=9990) != [], True)
            r.pump(25)
            t.check(label + ': keying 14009998 still goes to TGIF', r.key(14009998), {t.TGIF: 9998})
            if start is None:
                r.pump(90)
                t.check('TG9998 through a pass-all network is blocked too', call(r, t.BM, 9998), [])
            log = r.logtext()
            t.check(label + ': said at start', 'Blocked from the networks: 9998' in log, True)
            t.check(label + ': each blocked call logged once', [log.count('TGIF, blocked a call from ' + w) for w in ('2000001 to TG9998', '9998 to TG31665')], [1, 1])
        finally:
            r.close()
    r = t.Rig(sys.argv[1], None, general=['NetDropID=9998,31665'])
    try:
        t.check('a list: both blocked', call(r, t.TGIF, 9998) + call(r, t.TGIF, 31665), [])
        t.check('a list: others heard', call(r, t.TGIF, 91), [14000091])
    finally:
        r.close()
finally:
    broker.terminate()
print('%d failure(s)' % t.failures)
sys.exit(1 if t.failures else 0)
