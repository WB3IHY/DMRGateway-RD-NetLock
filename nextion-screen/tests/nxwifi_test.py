#!/usr/bin/env python3
# nxwifi.sh: the Wi-Fi files it writes are those of Pi-Star 4's setwifi.sh and setwifi2.sh. NX_SH picks the shell.
import os, socket, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SHELL = os.environ.get('NX_SH', 'sh')
fails = 0

def check(label, got, want):
    global fails
    if got == want:
        print('PASS', label)
    else:
        fails += 1
        print('FAIL %s\n  got  %r\n  want %r' % (label, got, want))

HEAD = 'ctrl_interface=DIR=/var/run/wpa_supplicant GROUP=netdev\nupdate_config=1\nap_scan=1\nfast_reauth=1\ncountry=US\n\n'

def one(ssid, psk):
    return HEAD + 'network={\n        ssid="%s"\n        psk="%s"\n        key_mgmt=WPA-PSK\n        id_str="0"\n        priority=90\n        }\n\n' % (ssid, psk)

def block(ssid, psk, id_str, priority):
    return 'network={\n        ssid="%s"\n        psk="%s"\n        id_str="%s"\n        priority=%s\n        scan_ssid=0\n}\n\n' % (ssid, psk, id_str, priority)

with tempfile.TemporaryDirectory() as t:
    wpa, ini, calls = t + '/wpa.conf', t + '/profiles.ini', t + '/calls'
    with open(t + '/wpa_cli', 'w') as f:
        f.write('#!/bin/sh\necho "$*" >> %s\n[ "$3" != ping ] || { echo PONG; exit; }\ncat %s/answer 2>/dev/null || echo OK\n' % (calls, t))
    os.chmod(t + '/wpa_cli', 0o755)
    env = dict(os.environ, NX_WPA=wpa, NX_PROFILES=ini, NX_WPACLI=t + '/wpa_cli', NX_WAIT='0')

    def read(path):
        with open(path) as f:
            return f.read()

    def run(what, data=''):
        with open(wpa, 'w') as f:
            f.write('old\n')
        with open(calls, 'w'):
            pass
        os.chmod(wpa, 0o600)
        return subprocess.run([SHELL, HERE + '/../nxwifi.sh', what], input=data, env=env, capture_output=True, text=True)

    r = run('single', 'homenet\npass\\word&1\n')
    check('single: the file of setwifi.sh', read(wpa), one('homenet', 'pass\\word&1'))
    check('single: reconnects, mode kept', (read(calls), oct(os.stat(wpa).st_mode & 0o777), r.returncode), ('-i wlan0 reconfigure\n', '0o600', 0))
    check('single: nothing of the password shown', 'word' in r.stdout + r.stderr, False)
    run('single', '\n\n')
    check('single, blank: the Pi\'s name and "raspberry", as setwifi.sh', read(wpa), one(socket.gethostname(), 'raspberry'))

    with open(ini, 'w') as f:
        f.write('[Profile0]\nssid=homenet\npassword=ab=cdefghij\npriority=99\nid_str=none0\n\n'
                '[Profile1]\nssid=Two Words\npassword=password1\npriority=80\nid_str=None\n\n'
                + ''.join('[Profile%d]\nssid=\npassword=\npriority=\nid_str=\n\n' % n for n in (2, 3, 4)))
    r = run('multi')
    check('multi: the file of setwifi2.sh, empty profiles and all', read(wpa),
          HEAD + block('homenet', 'cdefghij', 'none0', '99') + block('Two Words', 'password1', 'None', '80') + 3 * block('', '', '', ''))
    check('multi: no reconnect', (read(calls), r.returncode), ('', 0))
    os.remove(ini)
    r = run('multi')
    check('multi, no profiles file: Wi-Fi left alone', (read(wpa), r.returncode != 0), ('old\n', True))

    r = run('reset')
    check('reset: reconnects only', (read(calls), read(wpa), r.returncode), ('-i wlan0 reconfigure\n', 'old\n', 0))
    def answer(text):
        with open(t + '/answer', 'w') as f:
            f.write(text + '\n')

    answer('FAIL')
    check('reset: a refused file is said', 'FAILED' in run('reset').stdout, True)
    answer("'RECONFIGURE' command timed out.")
    r = run('single', 'homenet\npassword1\n')
    check('single: the answer lost but wpa_supplicant there: no false failure', ('FAILED' in r.stdout, read(calls)),
          (False, '-i wlan0 reconfigure\n-i wlan0 ping\n'))
    check('anything else: refused', run('other').returncode, 2)

print('%d failure(s)' % fails)
sys.exit(1 if fails else 0)
