#!/usr/bin/env python3
"""Test the settings part of install/netlock-setup.sh with made-up files.

    python3 tests/setup_test.py          (run it where /bin/sh is BusyBox, as on the Pi)
"""
import os, subprocess, sys, tempfile
from setup_test_data import DASH, HOST, net

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'install', 'netlock-setup.sh')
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


# mode, who writes, numbers for networks 1-4, name of the unnamed one, raw, start
def answers(mode='', writer='', nums=('', '', '', '6'), name='Club', raw='', start=''):
    return [mode] + ([writer] if mode != 'R' else []) + list(nums) + ([name] if nums[3] != '-' else []) \
        + ([raw] if mode != 'R' else []) + [start]


rc, new, err = run(DASH, answers(start='5'))
check('8 digit run succeeds', rc == 0, err)
old, s = sections(DASH), sections(new)
check('StartNet is written by name', 'StartNet=Mnet' in s['[General]'], s['[General]'])
check('8 digit rules and private catch-all', s['[DMR Network 2]'][-4:] ==
      ['PassAllPC=2', 'TGRewrite0=2,14000001,2,1,999999', 'TGRewrite1=2,1000001,2,1000001,5599999',
       'PCRewrite0=2,14000001,2,1,999999'], s['[DMR Network 2]'])
check('no SrcRewrite is written', 'SrcRewrite' not in new, new)
check('main network: its own prefix and the catch-all private rule',
      'PCRewrite0=2,11000001,2,1,999999' in s['[DMR Network 1]']
      and 'PCRewrite1=2,1,2,1,9999999' in s['[DMR Network 1]'], s['[DMR Network 1]'])
check('main network: PassAll kept once, old rewrite replaced',
      [l for l in s['[DMR Network 1]'] if l.startswith('PassAll')] == ['PassAllTG=1', 'PassAllTG=2', 'PassAllPC=1', 'PassAllPC=2']
      and not any('TGDynRewrite' in l for l in s['[DMR Network 1]']), s['[DMR Network 1]'])
check('unnamed network is named', 'Name=Club' in s['[DMR Network 4]'], s['[DMR Network 4]'])
check('passwords, addresses and IDs untouched',
      all([l for l in old[h] if l.split('=')[0] in ('Password', 'Address', 'Id', 'Port')] ==
          [l for l in s[h] if l.split('=')[0] in ('Password', 'Address', 'Id', 'Port')] for h in old), new)
check('other sections untouched', all(old[h] == s[h] for h in ('[XLX Network]', '[DMR Network 77]', '[GPSD]')), new)
check('no network added or removed', list(old) == list(s), list(s))
check('summary shows how to dial', 'e.g. 14031665 = TG 31665' in err and 'At startup: Mnet' in err, err)

rc, again, err = run(new, [''] * 8)
check('accepting every default a second time changes nothing', rc == 0 and again == new, err + again)

rc, new, err = run(DASH, answers(nums=('', '', '-', '-'), start='0'))
s = sections(new)
check('"-" leaves a network exactly as it was',
      rc == 0 and s['[DMR Network 3]'] == old['[DMR Network 3]'] and s['[DMR Network 4]'] == old['[DMR Network 4]'], err + new)
check('start 0 turns the lock off', 'StartNet=0' in s['[General]'], s['[General]'])

rc, new, err = run(DASH, answers('7', nums=('', '', '', '6'), name='My Club!', start='6'))
s = sections(new)
check('7 digit mode', rc == 0 and rules(s['[DMR Network 4]']) ==
      ['TGRewrite0=2,6000001,2,1,999999', 'PCRewrite0=2,6000001,2,1,999999']
      and 'PassAllPC=2' in s['[DMR Network 4]'], err + new)
check('odd characters in a name are replaced', 'StartNet=My_Club_' in s['[General]'], s['[General]'])

rc, new, err = run(DASH, ['7', '', '1', '1', '7', '4', '5', '-', '', '1'])
check('a taken or too high number is asked again', rc == 0 and 'already taken' in err and 'Only 1-6' in err, err)

no_pass = '[General]\n\n' + net(1, 'A', 'tgif.network')
rc, new, err = run(no_pass, ['', '', '', '', ''])
check('main network without PassAll gets the TS2 ones', rc == 0 and 'PassAllTG=2' in new and 'PassAllPC=2' in new, err + new)

# the user enters the rules: only the lock's lines and names are written
rc, new, err = run(DASH, answers(writer='2', start='4'))
s = sections(new)
check('own rules: no rule or catch-all is written',
      rc == 0 and all(s[h] == old[h] for h in ('[DMR Network 1]', '[DMR Network 2]', '[DMR Network 3]')), err + new)
check('own rules: StartNet and the missing name are written',
      'StartNet=TGIF_Network' in s['[General]'] and 'Name=Club' in s['[DMR Network 4]'], new)
check('own rules: shows the choices to enter',
      'Talkgroups to a network: 14000001 to 14999999, renumbered from 1' in err
      and 'Talkgroups to a network: 1000001 to 6599999, the same numbers' in err
      and 'Catch-all: private calls' in err, err)

# raw mode
rc, new, err = run(DASH, answers('R', start='5'))
s = sections(new)
check('raw mode: settings written', rc == 0 and s['[General]'][:6] ==
      ['RawMode=1', 'StartNet=Mnet', 'Select1=BrandMeister', 'Select4=TGIF_Network', 'Select5=Mnet', 'Select6=Club']
      or sorted(l for l in s['[General]'] if l.startswith(('Raw', 'Sel', 'Start'))) ==
      sorted(['RawMode=1', 'StartNet=Mnet', 'Select1=BrandMeister', 'Select4=TGIF_Network', 'Select5=Mnet',
              'Select6=Club']), s['[General]'])
check('raw mode: no rewrite rules, main catch-all kept', 'Rewrite' not in ''.join(s['[DMR Network 1]'] + s['[DMR Network 2]'])
      and 'PassAllPC=2' in s['[DMR Network 1]'], new)
check('raw mode: summary names the selectors', 'key 9004, then the talkgroup' in err, err)
rc, again, err = run(new, [''] * 6)
check('raw mode: defaults a second time change nothing', rc == 0 and again == new, err + again)
rc, back, err = run(new, ['8', '', '', '', '', '', '', ''])
check('leaving raw mode removes its settings', rc == 0 and 'RawMode' not in back and 'Select' not in back
      and 'TGRewrite0=2,14000001,2,1,999999' in back, err + back)

# a raw network inside a digit mode: TGIF (4) takes plain numbers
rc, new, err = run(DASH, answers(raw='4', start='4'))
s = sections(new)
check('raw network: plain rules in place of its prefix', rc == 0 and rules(s['[DMR Network 2]']) ==
      ['TGRewrite0=2,1,2,1,999999', 'TGRewrite1=2,1000001,2,1000001,5599999', 'PCRewrite0=2,1,2,1,9999999'], err + new)
check('main network gives up the catch-all private rule', 'PCRewrite0=2,11000001,2,1,999999' in s['[DMR Network 1]']
      and not any(l.startswith('PCRewrite1=') for l in s['[DMR Network 1]']), s['[DMR Network 1]'])
rc, again, err = run(new, [''] * 8)
check('raw network is offered again as the default', rc == 0 and again == new, err + again)
rc, back, err = run(new, ['', '', '', '', '', '', '0', ''])
check('raw network can be turned off again', rc == 0 and 'TGRewrite0=2,14000001,2,1,999999' in back
      and 'TGRewrite0=2,1,2,1,' not in back and 'PCRewrite1=2,1,2,1,9999999' in back, err + back)
rc, new, err = run(DASH, answers('7', raw='4', start='4'))
check('raw network in 7 digit mode: private rule stops below the prefixes',
      'PCRewrite0=2,1,2,1,999999' in sections(new)['[DMR Network 2]'] and 'up to 6 digits' in err, err + new)

for label, ini, answers, message in [
        ('no networks', '[General]\n', [], 'set up your networks on the dashboard'),
        ('nothing chosen', DASH, ['', '', '-', '-', '-', '-'], 'no network was given a prefix'),
        ('same name twice', DASH, ['', '', '', '', '', '6', 'mnet'], 'same name'),
        ('answers run out', DASH, ['8'], 'no answer')]:
    rc, new, err = run(ini, answers)
    check('stops with a clear error: ' + label, rc != 0 and message in err and not new, err + new)

print('%d failure(s)' % failures)
sys.exit(1 if failures else 0)
