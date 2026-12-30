#!/usr/bin/env python3
"""Test nxgitcopy.sh with stand-ins for Phil's script, git and apk.

    python3 tests/nxgitcopy_test.py [shell]
"""
import os, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
failures = 0


def check(label, got, want):
    global failures
    ok = got == want
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       got  %r\n       want %r' % (got, want)))


def main(shell):
    t = tempfile.mkdtemp()

    def write(name, body):
        with open(t + '/' + name, 'w') as f:
            f.write(body)
        os.chmod(t + '/' + name, 0o755)

    def run(*args, **more):
        env = dict(os.environ, NX_GITCOPY=t + '/gitcopy.sh', NX_GIT=t + '/git', NX_APK=t + '/apk', NX_RC=t + '/rc', **more)
        p = subprocess.run([shell, HERE + '/../nxgitcopy.sh'] + list(args), env=env, capture_output=True, text=True, timeout=30)
        return p.stdout, p.returncode

    def apk_log():
        try:
            with open(t + '/apk.got') as f:
                return f.read()
        except FileNotFoundError:
            return ''

    up = ('NX4832K035', 'Upgrade')
    write('rc', '#!/bin/sh\necho "$*" >>%s/rc.got\n' % t)
    write('git', '#!/bin/sh\n')
    write('apk', '#!/bin/sh\necho "$*" >>%s/apk.got\n' % t)
    check('no script: says so', run(*up), ('ERROR: gitcopy.sh is not installed\n', 1))
    write('gitcopy.sh', '#!/bin/sh\necho "got $*"\n')
    check('Upgrade passed through', run(*up), ('got NX4832K035 Upgrade\n', 0))
    check('Original passed through', run('NX4832K035-Original'), ('got NX4832K035-Original\n', 0))
    for name in (('NX4832K035', 'Beta'), ('NX4832K035-Beta',), ('NX4832K035-PS45',)):
        check('older name passed through: %r' % (name,), run(*name), ('got %s\n' % ' '.join(name), 0))
    for bad in ((), ('NX4832K035',), ('NX4832K035', 'Upgrade', 'FF'), ('x; reboot',)):
        check('refused: %r' % (bad,), run(*bad), ('ERROR: not a download this knows\n', 1))
    check('git there: apk not used', apk_log(), '')
    os.remove(t + '/git')
    check('git cannot be installed', run(*up), ('ERROR: cannot install git. Internet?\n', 1))
    check('apk was asked', apk_log(), 'add --no-cache git\n')
    write('apk', '#!/bin/sh\nprintf "#!/bin/sh\\n" >%s/git; chmod 755 %s/git; echo noise\n' % (t, t))
    check('git installed when missing, quietly', run(*up), ('got NX4832K035 Upgrade\n', 0))
    write('gitcopy.sh', '#!/bin/sh\necho "ERROR: Download failed: x"; exit 1\n')
    check("the script's own error and status", run(*up), ('ERROR: Download failed: x\n', 1))
    check('no time-out: crond left to the script', os.path.exists(t + '/rc.got'), False)
    write('gitcopy.sh', '#!/bin/sh\nsleep 20 &\necho $! >%s/child\nwait\n' % t)
    began = time.time()
    check('a stuck download is stopped', run(*up, NX_LIMIT='1'), ('ERROR: the download took too long\n', 1))
    check('and promptly', time.time() - began < 10, True)
    with open(t + '/child') as f:
        child = f.read().strip()
    state = ''
    if os.path.exists('/proc/%s/stat' % child):
        with open('/proc/%s/stat' % child) as f:
            state = f.read().rsplit(') ', 1)[1][0]
    check('what it started is stopped too', state in ('', 'Z'), True)
    with open(t + '/rc.got') as f:
        check('crond started again', f.read(), 'crond start\n')
    write('wget', '#!/bin/sh\necho "$6" >%s/url\nprintf \'#!/bin/sh\\necho "updated [$*]"\\n\' >"$5"\n' % t)
    os.remove(t + '/gitcopy.sh')
    check('Scripts: update.sh fetched and run without arguments, no gitcopy.sh needed',
          run('Scripts', NX_WGET=t + '/wget'), ('updated []\n', 0))
    with open(t + '/url') as f:
        check('from the main branch', f.read(), 'https://raw.githubusercontent.com/TGIF-Network/Scripts/main/update.sh\n')
    write('wget', '#!/bin/sh\nexit 4\n')
    check('Scripts: download failed', run('Scripts', NX_WGET=t + '/wget'), ('ERROR: download failed\n', 1))
    write('wget', '#!/bin/sh\necho "<html>" >"$5"\n')
    check('Scripts: not a script, not run', run('Scripts', NX_WGET=t + '/wget'), ('ERROR: download failed\n', 1))
    print('%d failure(s)' % failures)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'sh'))
