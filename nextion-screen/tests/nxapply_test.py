#!/usr/bin/env python3
"""Test nxapply.sh against a stand-in dashboard speaking TLS on 127.0.0.1, through openssl as on the hotspot.

    python3 tests/nxapply_test.py [shell]
"""
import http.server, json, os, ssl, subprocess, sys, tempfile, threading, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
SECRET = 'p&ss w=rd+%1"'
failures = 0
state = {}


def check(label, got, want):
    global failures
    ok = got == want
    failures += not ok
    print('%s %s' % ('PASS' if ok else 'FAIL', label) + ('' if ok else '\n       got  %r\n       want %r' % (got, want)))


def reset():
    state.update(values={'dmrEnable': '1', 'dstarEnable': '0', 'ysfEnable': '0'}, logins=0, posts=[], out=0,
                 apply=(200, {'status': 'ok', 'errors': []}), keep=False, limit=False)


class Dashboard(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body=b'', headers=()):
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def session(self):
        return self.headers.get('Cookie') == '__Host-pistar-0a1b2c3d=feed'

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get('Content-Length', 0))).decode()
        if self.path == '/login':
            state['logins'] += 1
            form = urllib.parse.parse_qs(body)
            if state['limit']:
                self.reply(429)
            elif form.get('username') == ['pi-star'] and form.get('password') == [SECRET]:
                self.reply(303, headers=[('Location', '/admin'), ('Set-Cookie', '__Host-pistar-0a1b2c3d=feed; Path=/; Secure')])
            else:
                self.reply(303, headers=[('Location', '/login?error=1')])
        elif not self.session() or self.headers.get('X-Requested-With') != 'XMLHttpRequest':
            self.reply(401)
        elif self.path == '/logout':
            state['out'] += 1
            self.reply(303)
        elif self.path == '/admin/api/apply':
            asked = json.loads(body)
            state['posts'].append(asked)
            code, answer = state['apply']
            if code == 200 and not state['keep']:
                state['values'].update(asked['radio'])
            self.reply(code, json.dumps(answer).encode())
        else:
            self.reply(404)

    def do_GET(self):
        if self.path == '/admin/api/radio/settings' and self.session():
            self.reply(200, json.dumps({'schema': [], 'values': state['values']}, indent=1).encode())
        else:
            self.reply(401)


def main(shell):
    t = tempfile.mkdtemp()
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', t + '/key', '-out', t + '/cert',
                    '-subj', '/CN=localhost', '-days', '1'], check=True, capture_output=True)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Dashboard)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(t + '/cert', t + '/key')
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = dict(os.environ, NX_DIR=t, NX_CONNECT='timeout 30 openssl s_client -quiet -connect 127.0.0.1:%d' % server.server_port)
    env.pop('SUDO_USER', None)
    said = []

    def run(*args, typed='', connect=None):
        p = subprocess.run([shell, HERE + '/../nxapply.sh'] + list(args), input=typed, capture_output=True, text=True,
                           env=dict(env, NX_CONNECT=connect) if connect else env, timeout=90)
        said.append(p.stdout + p.stderr)
        return p.returncode, p.stdout.strip()

    def apply(*values, **kw):
        out = run('apply', *values, **kw)[1]
        return out.split('setallmode: ', 1)[-1]

    reset()
    check('nothing saved yet: says what to run', apply('1', '_', '_', '_', '_').startswith('FAILED: no dashboard password saved'), True)
    code, out = run('password', typed='\nwrong\n')
    check('password: a wrong one is not saved', (code, 'refused that login' in out, os.path.exists(t + '/dashboard.pass')), (1, True, False))
    code, out = run('password', typed='\n%s\n' % SECRET)
    check('password: tried, saved for root only, logged out again',
          (code, 'Saved.' in out, oct(os.stat(t + '/dashboard.pass').st_mode & 0o777), state['out']), (0, True, '0o600', 1))
    reset()
    check('apply: only the touched modes are sent', (apply('0', '1', '_', '_', '_'), state['posts'], state['out']),
          ('applied dmrEnable=0 dstarEnable=1', [{'radio': {'dmrEnable': '0', 'dstarEnable': '1'}}], 1))
    reset()
    check('apply: nothing touched, no login', (apply(*'_____'), state['logins']), ('no mode button was touched: nothing to change', 0))
    check('apply: bad values refused before any login', (apply('2', '_', '_', '_', '_').startswith('FAILED'), apply('1').startswith('FAILED'),
          state['logins']), (True, True, 0))
    reset()
    state['apply'] = (409, {'error': 'a bridge would run with the mode it takes'})
    got = apply('_', '_', '1', '_', '_')
    check('apply: refused by the dashboard, with its reason', (got.startswith('FAILED: the dashboard refused ysfEnable=1 (answer 409)'),
          'a bridge would run' in got, state['out']), (True, True, 1))
    reset()
    state['keep'] = True
    check('apply: not believed unless the value changed', apply('_', '1', '_', '_', '_').startswith('FAILED: dstarEnable did not change to 1'), True)
    reset()
    state['apply'] = (200, {'status': 'ok', 'errors': ['mmdvmhost did not start']})
    got = apply('1', '_', '_', '_', '_')
    check('apply: errors in the reply are reported', ('BUT the dashboard reported' in got, 'did not start' in got), (True, True))
    reset()
    check('apply: no dashboard, and no refusal marked', (apply('1', '_', '_', '_', '_', connect='timeout 5 openssl s_client -quiet -connect 127.0.0.1:1'),
          os.path.exists(t + '/dashboard.refused')), ('FAILED: the dashboard did not answer', False))
    state['limit'] = True
    check('apply: too many tries', apply('1', '_', '_', '_', '_').startswith('FAILED: the dashboard says too many'), True)
    reset()
    with open(t + '/dashboard.pass', 'w') as f:
        f.write('pi-star\nchanged-since\n')
    first, second = apply('1', '_', '_', '_', '_'), apply('1', '_', '_', '_', '_')
    check('apply: a refused password is tried once only', (first.startswith('FAILED: the dashboard refused the saved'),
          second.startswith('FAILED: the saved password was refused earlier'), state['logins']), (True, True, 1))
    run('password', typed='\n%s\n' % SECRET)
    check('password saved again: apply works', apply('1', '_', '_', '_', '_'), 'applied dmrEnable=1')
    os.mkdir(t + '/apply.lock')
    check('apply: one at a time', apply('1', '_', '_', '_', '_').startswith('FAILED: an earlier Apply is still running'), True)
    os.utime(t + '/apply.lock', (1, 1))
    check('apply: an old lock is cleared', apply('1', '_', '_', '_', '_'), 'applied dmrEnable=1')
    check('the password is in no output', any(SECRET in s or 'changed-since' in s for s in said), False)
    run('forget')
    check('forget', os.path.exists(t + '/dashboard.pass'), False)
    server.shutdown()
    print('%d failure(s)' % failures)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'sh'))
