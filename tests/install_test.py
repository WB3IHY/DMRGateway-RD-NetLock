#!/usr/bin/env python3
"""Test the install checks in install/netlock-setup.sh with a pretend gateway.

    python3 tests/install_test.py        (run it where /bin/sh is BusyBox, as on the Pi)
"""
import os, subprocess, sys, tempfile

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'install', 'netlock-setup.sh')
BODY = open(SCRIPT).read().replace('\nmain "$@"\n', '\n')

# pidof answers from a list, one line a call; the last line repeats
STUBS = r'''
HOME_DIR=$T/home; INI=$T/gw.ini; BIN=$T/bin; WORK=$T/work
pidof() {
	line=$(head -n 1 "$T/pids")
	[ "$(wc -l < "$T/pids")" -gt 1 ] && sed -i 1d "$T/pids"
	[ "$line" != - ] && echo "$line"
}
sleep() { :; }
kill() { :; }
mosquitto_sub() { cat "$T/messages"; }
put_file() { echo "put $2" >> "$T/changes"; }
version_of() { echo 20261028; }
backup() { :; }
'''

failures = 0


def check(label, ok, detail=''):
    global failures
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       ' + str(detail)[-1500:]))


def run(pids, messages='', call='install_and_check ""'):
    d = tempfile.mkdtemp()
    os.makedirs(d + '/home')
    os.makedirs(d + '/work')
    for name, text in (('pids', ''.join(p + '\n' for p in pids)), ('messages', messages),
                       ('gw.ini', '[General]\n'), ('bin', ''), ('changes', '')):
        with open(os.path.join(d, name), 'w') as f:
            f.write(text)
    p = subprocess.run(['sh', '-c', BODY + STUBS + call], env=dict(os.environ, T=d),
                       capture_output=True, text=True, timeout=60)
    log = d + '/home/last-failure.log'
    return (p.returncode, p.stderr, open(d + '/changes').read(),
            open(log).read() if os.path.exists(log) else '')


rc, err, changes, log = run(['-'])
check('no gateway: stops, says why, changes nothing',
      rc != 0 and 'is not running, so nothing was changed' in err and not changes, err)

rc, err, changes, log = run(['10', '11'])
check('restarting gateway: stops and changes nothing',
      rc != 0 and 'stopped or restarted while being checked' in err and not changes, err)

# check (10, 10), old pid, no new one for 30 tries, then rollback finds nothing
rc, err, changes, log = run(['10', '10', '10', '-'], 'M: starting\n')
check('no new process: says so, keeps the log, warns it is not running',
      rc != 0 and 'No new gateway process' in err and 'M: starting' in err and 'M: starting' in log
      and 'NOT running' in err and changes.count('put') == 3, err + changes + log)

# check, old, new pid 20, then 21 forty seconds later; rollback gives a steady 30
rc, err, changes, log = run(['10', '10', '10', '20', '20', '21', '21', '30'], 'E: bad thing\n')
check('new gateway dies: says so, keeps the log, old one reported running',
      rc != 0 and 'within 40 seconds' in err and 'E: bad thing' in log
      and 'previous gateway is running again' in err, err + log)

rc, err, changes, log = run(['10', '10', '10', '-'])
check('no messages: says there were none', 'sent no messages' in err, err)

rc, err, changes, log = run(['10', '10', '10', '20'])
check('good install finishes and writes no failure log',
      rc == 0 and 'Done. The gateway is running' in err and not log, err)

# reinstall: when may the last build be used again? Pretend programs answer -v.
SETUP = r"""
HOME_DIR=$T/home; BIN=$T/bin; WORK=$T/work
prog() { printf '#!/bin/sh\necho "DMRGateway version %s git #%s"\n' "$2" "$3" > "$1"; chmod +x "$1"; }
mkdir -p "$WORK/src" "$HOME_DIR/src" "$HOME_DIR/backup"
for d in "$WORK/src" "$HOME_DIR/src"; do echo 'int x;' > "$d/a.cpp"; echo all: > "$d/Makefile"; done
prog "$BIN" 20261028 d75d466
prog "$HOME_DIR/src/DMRGateway" 20261028-RD 0000000
# the build writes this into its own copy
echo 'const char *gitversion;' > "$HOME_DIR/src/GitVersion.h"
remember_build
"""


def reuse(change):
    d = tempfile.mkdtemp()
    p = subprocess.run(['sh', '-c', BODY + SETUP + change + '\nreuse_problem'], env=dict(os.environ, T=d),
                       capture_output=True, text=True, timeout=60)
    return p.stdout.strip() + p.stderr.strip()


for label, change, want in [
        ('nothing changed', '', ''),
        ('only the README changed', 'echo hi > "$WORK/src/README.md"', ''),
        ('ours installed, stock saved', 'cp "$BIN" "$HOME_DIR/backup/DMRGateway.stock"; prog "$BIN" 20261028-RD 0', ''),
        ('no record', 'rm "$HOME_DIR/built.stamp"', 'no recorded earlier build'),
        ('source changed', 'echo "int y;" >> "$WORK/src/a.cpp"', 'source has changed'),
        ('new stock commit', 'prog "$BIN" 20261028 abcdef0', 'stock gateway has changed'),
        ('saved copy altered', 'echo "# x" >> "$HOME_DIR/src/DMRGateway"', 'not the one that was built'),
        ('saved copy cannot start', 'printf "#!/no/such\\n" > "$HOME_DIR/src/DMRGateway"; remember_build',
         'no longer starts')]:
    got = reuse(change)
    check('reinstall: ' + label, (want in got) if want else got == '', got)

# settings: change the file only, never the program
def settings(version, new, answer='y', pids=('10', '10', '10', '20')):
    call = ('version_of() { echo %s; }; configure() { printf "%s" > "$3"; }; need_listener() { :; }; '
            'yesno() { [ %s = y ]; }; HOSTINI=x; : > "$T/work/summary"; change_settings') % (version, new, answer)
    return run(list(pids), call=call)


rc, err, changes, log = settings('20261028', 'x')
check('settings: refuses with the stock gateway installed',
      rc != 0 and 'stock gateway is installed' in err and not changes, err)
rc, err, changes, log = settings('20261028-RD', '[General]\\n')
check('settings: same answers change nothing', rc == 0 and 'nothing to change' in err and not changes, err)
rc, err, changes, log = settings('20261028-RD', 'new', 'n')
check('settings: answering no changes nothing', rc != 0 and not changes, err)
rc, err, changes, log = settings('20261028-RD', 'new')
check('settings: writes the settings, not the program',
      rc == 0 and changes.count('put') == 1 and 'gw.ini' in changes and 'Done.' in err, err + changes)
rc, err, changes, log = settings('20261028-RD', 'new', pids=('10', '10', '10', '20', '20', '21', '21', '30'))
check('settings: failure puts the old ones back and says so',
      rc != 0 and 'settings were not applied' in err and log, err)

print('%d failure(s)' % failures)
sys.exit(1 if failures else 0)
