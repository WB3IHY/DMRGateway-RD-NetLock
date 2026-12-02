#!/usr/bin/env python3
"""Test nxlist.sh against a web server on 127.0.0.1.

    python3 tests/nxlist_test.py [shell]
"""
import functools, gzip, http.server, os, subprocess, sys, tempfile, threading

HERE = os.path.dirname(os.path.abspath(__file__))
HEAD = 'RADIO_ID,CALLSIGN,FIRST_NAME,LAST_NAME,CITY,STATE,COUNTRY\r\n'
failures = 0


def check(label, got, want):
    global failures
    ok = got == want
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       got  %r\n       want %r' % (got, want)))


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def main(shell):
    t = tempfile.mkdtemp()
    web, store = t + '/web', t + '/store'
    os.mkdir(web)
    os.mkdir(store)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=web))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    out = store + '/user.csv'
    rows = ['1000001,N0AAA,Sam,,United States Town,PA,United States', '1000002,N0BBB,Pat,,Canada Bay,ON,Canada',
            '1000003,N0CCC,Kim,,Perth,WA,Australia', '1000004,N0DDD,Lee,,Leeds,,United Kingdom']

    def publish(body, raw=False):
        with open(web + '/list.gz', 'wb') as f:
            f.write(body if raw else gzip.compress(body.encode()))

    def run(name='list.gz', least='3'):
        env = dict(os.environ, NX_URL='http://127.0.0.1:%d/%s' % (server.server_port, name), NX_MIN=least)
        p = subprocess.run([shell, HERE + '/../nxlist.sh', out], env=env, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout

    def now():
        with open(out, 'rb') as f:
            return f.read().decode()

    publish(HEAD + ''.join(r + '\r\n' for r in rows))
    code, said = run()
    check('first download succeeds', (code, said), (0, 'list: updated, 4 entries\n'))
    want = HEAD + ('1000001,N0AAA,Sam,,United States Town,PA,USA\r\n1000002,N0BBB,Pat,,Canada Bay,ON,Can\r\n'
                   '1000003,N0CCC,Kim,,Perth,WA,Aus\r\n1000004,N0DDD,Lee,,Leeds,,United Kingdom\r\n')
    check('only the country column shortened, line ends kept', now(), want)
    check('readable by everyone', os.stat(out).st_mode & 0o777, 0o644)
    check('marked as checked', os.path.exists(store + '/list.checked'), True)
    os.remove(store + '/list.checked')
    for label, setup, args, word in (
            ('missing file', None, {'name': 'nothing.gz'}, 'download failed'),
            ('not gzip', lambda: publish(b'<html>error</html>', raw=True), {}, 'damaged'),
            ('cut off', lambda: publish(gzip.compress((HEAD + 'x\n' * 500).encode())[:40], raw=True), {}, 'damaged'),
            ('wrong columns', lambda: publish('1000001\tN0AAA\tSam\n' * 9), {}, 'column names'),
            ('too few entries', lambda: publish(HEAD + rows[0] + '\r\n'), {}, 'only 1 entries'),
            ('far fewer than before', lambda: publish(HEAD + ''.join(r + '\r\n' for r in rows[:2])), {'least': '2'}, 'far fewer')):
        if setup:
            setup()
        code, said = run(**args)
        check(label + ': reported', (code, word in said, 'old list is kept' in said), (1, True, True))
        check(label + ': old list kept, nothing left over', (now(), sorted(os.listdir(store))), (want, ['user.csv']))
    server.shutdown()
    print('%d failure(s)' % failures)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'sh'))
