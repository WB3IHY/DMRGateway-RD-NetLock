#!/usr/bin/env python3
"""Check the MQTT messages dmr-gateway/network (retained) and dmr-gateway/keyup.

Run like netlock_test.py, from src/DMRGateway, in a network namespace:
    python3 -u tests/mqtt_publish_test.py <DMRGateway>
"""
import json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netlock_test as nt

WATCH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mqtt_watch.py')


def watch(seconds, out):
    return subprocess.Popen([sys.executable, WATCH, '1883', str(seconds), 'dmr-gateway/network', 'dmr-gateway/keyup'],
                            stdout=open(out, 'w'))


def lines(path):
    """[(topic, parsed json)] from mqtt_watch output: 'HH:MM:SS topic payload'."""
    got = []
    with open(path) as f:
        for line in f:
            _, topic, payload = line.rstrip('\n').split(' ', 2)
            got.append((topic, json.loads(payload)))
    return got


def main(binary):
    check = nt.check
    tmp = nt.tempfile.mkdtemp()
    # 'user root': in the rootless build root the broker cannot drop privileges
    with open(tmp + '/mosquitto.conf', 'w') as f:
        f.write('user root\nlistener 1883 127.0.0.1\nallow_anonymous true\n')
    broker = subprocess.Popen(['mosquitto', '-c', tmp + '/mosquitto.conf'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(8)
    try:
        r = nt.Rig(binary, 5)
        try:
            a = watch(40, tmp + '/a')
            r.pump(2)
            r.key(14031665)                     # TGIF, lock changes
            r.key(14031665)                     # TGIF again, lock does not change
            r.key(15000091)                     # MNet
            r.key(310999, private=True, data=True)   # data call: no keyup
            r.pump(1)
            b = watch(4, tmp + '/b')            # a late subscriber
            b.wait()
            a.terminate(); a.wait()
            got = lines(tmp + '/a')
            nets = [p['network'] for t, p in got if t == 'dmr-gateway/network']
            ups = [p['keyup'] for t, p in got if t == 'dmr-gateway/keyup']
            check('start: retained message names MNet', nets[0], {'locked': True, 'id': 5, 'name': nt.MNET})
            check('network message only when the lock changes', [n['name'] for n in nets], [nt.MNET, nt.TGIF, nt.MNET])
            check('one keyup per call, data call has none', [(u['id'], u['dst_id'], u['net_dst_id']) for u in ups],
                  [(4, 14031665, 31665), (4, 14031665, 31665), (5, 15000091, 91)])
            check('keyup carries name, slot, source, group', ups[0],
                  {'id': 4, 'name': nt.TGIF, 'slot': 2, 'src_id': nt.MY_ID, 'dst_id': 14031665,
                   'net_dst_id': 31665, 'group': True})
            late = lines(tmp + '/b')
            check('late subscriber is handed the current network at once',
                  [(t, p['network']['name']) for t, p in late if t == 'dmr-gateway/network'], [('dmr-gateway/network', nt.MNET)])
            check('keyup is not retained', [t for t, _ in late if t == 'dmr-gateway/keyup'], [])
        finally:
            r.close()
    finally:
        broker.terminate()
    print('%d failure(s)' % nt.failures)
    return 1 if nt.failures else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
