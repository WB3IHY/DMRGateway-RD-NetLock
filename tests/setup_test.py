#!/usr/bin/env python3
"""Test the settings part of install/netlock-setup.sh with made-up files.

    python3 tests/setup_test.py          (run it where /bin/sh is BusyBox, as on the Pi)
"""
import os, subprocess, sys, tempfile

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'install', 'netlock-setup.sh')
HOST = '[General]\nCallsign=N0CALL\nId=1234567\n'


def net(num, name, address, extra=()):
    lines = ['[DMR Network %d]' % num, 'Enabled=1']
    if name:
        lines.append('Name=%s' % name)
    lines += ['Address=%s' % address, 'Port=62031', 'Id=123456700', 'Password="p%d #x"' % num, *extra]
    return '\n'.join(lines) + '\n\n'


# As the dashboard writes it: numbers in a row, no rules on added networks
DASH = ('[General]\nId=1234567\nRFTimeout=300\n\n[XLX Network]\nEnabled=0\nPassword=x\n\n'
        + net(1, 'BrandMeister', '3103.master.brandmeister.network',
              ['TGDynRewrite=2,90,4000,5000,9,999910', 'PassAllTG=1', 'PassAllTG=2', 'PassAllPC=1', 'PassAllPC=2'])
        + net(2, 'TGIF_Network', 'tgif.network')
        + net(3, 'Mnet', 'mnetdmr.com')
        + net(4, None, '10.0.0.9')
        + '[DMR Network 77]\nEnabled=0\nName=DMR2YSF\nAddress=127.0.0.2\nTGRewrite=2,7700001,2,1,99999\n\n'
        + '[GPSD]\nEnable=0\n')

failures = 0


def check(label, ok, detail=''):
    global failures
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       ' + str(detail)[-1500:]))


def run(ini, answers, host=HOST):
    d = tempfile.mkdtemp()
    for name, text in (('gw.ini', ini), ('host.ini', host)):
        with open(os.path.join(d, name), 'w') as f:
            f.write(text)
    p = subprocess.run(['sh', SCRIPT, 'config', os.path.join(d, 'gw.ini'), os.path.join(d, 'host.ini')],
                       input=''.join(a + '\n' for a in answers), capture_output=True, text=True, timeout=60)
    return p.returncode, p.stdout, p.stderr


def sections(text):
    out, head = {}, None
    for line in text.splitlines():
        if line.startswith('['):
            head = line
            out.setdefault(head, [])
        elif head and line.strip():
            out[head].append(line)
    return out


def rules(lines):
    return [l for l in lines if 'Rewrite' in l]


# mode, prefixes for networks 1-4, name for the unnamed one, start prefix
rc, new, err = run(DASH, ['', '', '', '', '6', 'Club', '', '5'])
check('8 digit run succeeds', rc == 0, err)
old, s = sections(DASH), sections(new)
check('StartNet is written by name', 'StartNet=Mnet' in s['[General]'], s['[General]'])
check('known servers get their usual prefix', 'TGRewrite0=2,14000001,2,1,999999' in s['[DMR Network 2]']
      and 'TGRewrite0=2,15000001,2,1,999999' in s['[DMR Network 3]'], new)
check('main network: catch-all private rule', 'PCRewrite1=2,1,2,1,9999999' in s['[DMR Network 1]'], s['[DMR Network 1]'])
check('main network: PassAll kept, old rewrite replaced',
      [l for l in s['[DMR Network 1]'] if l.startswith('PassAll')] == ['PassAllTG=1', 'PassAllTG=2', 'PassAllPC=1', 'PassAllPC=2']
      and not any('TGDynRewrite' in l for l in s['[DMR Network 1]']), s['[DMR Network 1]'])
check('unnamed network is named', 'Name=Club' in s['[DMR Network 4]'], s['[DMR Network 4]'])
check('passwords, addresses and IDs untouched',
      all([l for l in old[h] if l.split('=')[0] in ('Password', 'Address', 'Id', 'Port')] ==
          [l for l in s[h] if l.split('=')[0] in ('Password', 'Address', 'Id', 'Port')] for h in old), new)
check('other sections untouched', all(old[h] == s[h] for h in ('[XLX Network]', '[DMR Network 77]', '[GPSD]')), new)
check('no network added or removed', list(old) == list(s), list(s))

rc, again, err = run(new, [''] * 7)
check('accepting every default a second time changes nothing', rc == 0 and again == new, err + again)

rc, new, err = run(DASH, ['', '', '', '-', '-', '', '0'])
s = sections(new)
check('"-" leaves a network exactly as it was',
      rc == 0 and s['[DMR Network 3]'] == old['[DMR Network 3]'] and s['[DMR Network 4]'] == old['[DMR Network 4]'], err + new)
check('start 0 turns the lock off', 'StartNet=0' in s['[General]'], s['[General]'])

rc, new, err = run(DASH, ['7', '', '', '', '9', 'My Club!', '', '9'])
s = sections(new)
check('7 digit mode, prefix 9', rc == 0 and rules(s['[DMR Network 4]']) ==
      ['TGRewrite0=2,9000001,2,1,999999', 'PCRewrite0=2,9000001,2,1,999999', 'SrcRewrite0=2,1,2,N0CALL,999999'], err + new)
check('odd characters in a name are replaced', 'StartNet=My_Club_' in s['[General]'], s['[General]'])

rc, new, err = run(DASH, ['8', '1', '1', '9', '4', '5', '-', '', '1'])
check('a taken or too high prefix is asked again', rc == 0 and 'already taken' in err and 'prefixes 1-6' in err, err)

no_pass = HOST and ('[General]\n\n' + net(1, 'A', 'tgif.network'))
rc, new, err = run(no_pass, ['', '', '', ''])
check('main network without PassAll gets the TS2 ones', rc == 0 and 'PassAllTG=2' in new and 'PassAllPC=2' in new, err + new)

# raw mode: TGIF (prefix 4) takes plain numbers
rc, new, err = run(DASH, ['', '', '', '', '6', 'Club', '4', '4'])
s = sections(new)
check('raw network: plain rules in place of its prefix', rc == 0 and rules(s['[DMR Network 2]']) ==
      ['TGRewrite0=2,1,2,1,999999', 'TGRewrite1=2,1000001,2,1000001,5599999', 'PCRewrite0=2,1,2,1,9999999',
       'SrcRewrite0=2,1,2,N0CALL,9999999'], err + new)
check('main network gives up the catch-all private rule', 'PCRewrite0=2,11000001,2,1,999999' in s['[DMR Network 1]']
      and not any(l.startswith('PCRewrite1=') for l in s['[DMR Network 1]']), s['[DMR Network 1]'])
rc, again, err = run(new, [''] * 8)
check('raw choice is offered again as the default', rc == 0 and again == new, err + again)
rc, back, err = run(new, ['', '', '', '', '', '0', ''])
check('raw can be turned off again', rc == 0 and 'TGRewrite0=2,14000001,2,1,999999' in back
      and 'TGRewrite0=2,1,2,1,' not in back and 'PCRewrite1=2,1,2,1,9999999' in back, err + back)
rc, new, err = run(DASH, ['7', '', '', '', '9', 'Club', '4', '4'])
s = sections(new)
check('raw in mode 7: private rule stops below the prefixes',
      'PCRewrite0=2,1,2,1,999999' in s['[DMR Network 2]'] and 'up to 6 digits' in err, err + new)
rc, new, err = run(DASH, ['', '', '', '', '-', '8', '0', '0'])
check('an unknown raw prefix is asked again', rc == 0 and 'No network has prefix 8' in err, err)

for label, ini, answers, message in [
        ('no networks', '[General]\n', [], 'set up your networks on the dashboard'),
        ('nothing chosen', DASH, ['', '-', '-', '-', '-'], 'no network was given a prefix'),
        ('start on an unused prefix', DASH, ['', '', '', '', '-', '', '3'], 'no network has prefix 3'),
        ('same name twice', DASH, ['', '', '', '', '6', 'mnet'], 'same name'),
        ('answers run out', DASH, ['8'], 'no answer')]:
    rc, new, err = run(ini, answers)
    check('stops with a clear error: ' + label, rc != 0 and message in err and not new, err + new)

print('%d failure(s)' % failures)
sys.exit(1 if failures else 0)
