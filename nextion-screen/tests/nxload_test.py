"""The screen loader against a pretend Nextion on a pseudo-terminal."""
import os
import pty
import subprocess
import tempfile
import termios
import threading
import time
import tty
import unittest

LOADER = os.environ.get('NXLOAD') or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'nxload')
END = b'\xff\xff\xff'


class Screen:
    def __init__(self, speed=115200, model='NX4832K035_011R', skip_to=None, stops_after=None, deaf_at=(), flash='33554432'):
        self.speed, self.model, self.skip_to, self.stops_after, self.deaf_at = speed, model, skip_to, stops_after, deaf_at
        self.flash = flash
        self.master, self.slave = pty.openpty()
        tty.setraw(self.slave)
        self.port = os.ttyname(self.slave)
        self.said, self.data, self.command, self.blocks = [], b'', None, 0
        threading.Thread(target=self.run, daemon=True).start()

    def host_speed(self):
        code = termios.tcgetattr(self.master)[4]
        return {termios.B9600: 9600, termios.B115200: 115200, termios.B230400: 230400, termios.B921600: 921600}.get(code)

    def run(self):
        got, size, place = b'', None, 0
        try:
            while True:
                got += os.read(self.master, 65536)
                while size is None and END in got:
                    line, got = got.split(END, 1)
                    if self.host_speed() != self.speed:
                        continue                                    # noise to a screen at another speed
                    line = line.lstrip(b'\xff')
                    self.said.append(line)
                    if line == b'connect':
                        os.write(self.master, b'comok 1,30601-0,%s,163,61488,ABC,%s' % (self.model.encode(), self.flash.encode()) + END)
                    elif line.startswith(b'baud='):
                        rate = int(line[5:])
                        if rate not in self.deaf_at:
                            self.speed = rate
                    elif line.startswith(b'whmi-wri'):
                        self.command = line.decode()
                        size = int(line.split()[1].split(b',')[0])
                        os.write(self.master, b'\x05')
                while size is not None:
                    want = min(4096, size - place)
                    if want <= 0 or len(got) < want:
                        break
                    block, got = got[:want], got[want:]
                    self.blocks += 1
                    if self.stops_after is not None and self.blocks > self.stops_after:
                        return
                    self.data += block
                    place += want
                    if self.skip_to and self.blocks == 1:
                        os.write(self.master, b'\x08' + self.skip_to.to_bytes(4, 'little'))
                        place = self.skip_to
                    else:
                        os.write(self.master, b'\x05')
        except OSError:
            pass


class Loader(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = self.tmp.name + '/design.tft'
        self.data = os.urandom(5 * 4096 + 100)
        with open(self.file, 'wb') as f:
            f.write(self.data)

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, screen, *args, model='NX4832K035'):
        return subprocess.run([LOADER, self.file, screen.port, model, '--wait', '1', *args], capture_output=True, text=True, timeout=30)

    def test_sends_the_whole_file_without_waiting_about(self):
        screen = Screen()
        start = time.time()
        done = self.load(screen)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(screen.data, self.data)
        self.assertEqual(screen.command, 'whmi-wri %d,921600,0' % len(self.data))     # it answered there
        self.assertLess(time.time() - start, 3)

    def test_moves_the_screen_to_a_higher_speed_first(self):
        screen = Screen()
        done = self.load(screen, '--baud', '921600')
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual((screen.speed, screen.data == self.data), (921600, True))
        self.assertLess(screen.said.index(b'baud=921600'), screen.said.index(b'whmi-wri %d,921600,0' % len(self.data)))

    def test_falls_back_when_the_higher_speed_is_not_answered(self):
        screen = Screen(deaf_at=(921600,))
        done = self.load(screen)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn('sending at 115200 instead', done.stdout)
        self.assertEqual((screen.command, screen.data == self.data), ('whmi-wri %d,115200,0' % len(self.data), True))

    def test_skips_what_the_screen_has(self):
        screen = Screen(skip_to=3 * 4096)
        done = self.load(screen, '--fast')
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertTrue(screen.command.startswith('whmi-wris '))
        self.assertEqual(screen.data, self.data[:4096] + self.data[3 * 4096:])
        self.assertIn('%d skipped' % (2 * 4096), done.stdout)

    def test_finds_a_screen_at_another_speed(self):
        screen = Screen(speed=9600)
        done = self.load(screen)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(screen.data, self.data)

    def test_probe_sends_nothing_and_puts_the_screen_back(self):
        screen = Screen(deaf_at=(921600,))
        done = subprocess.run([LOADER, '--probe', screen.port, '--wait', '1'], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn('230400 bauds: answered 50 times of 50', done.stdout)
        self.assertIn('921600 bauds: answered 0 times of 50', done.stdout)
        self.assertEqual((screen.speed, screen.command), (115200, None))

    def test_says_that_sending_began_even_if_the_first_block_is_not_answered(self):
        done = self.load(Screen(stops_after=0))
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('Sending %d bytes' % len(self.data), done.stdout)
        self.assertNotIn('Downloading', done.stdout)
        done = self.load(Screen(model='NX3224T024'))
        self.assertNotIn('Sending', done.stdout)

    def test_failures_are_said_and_nothing_wrong_is_sent(self):
        for screen, args, words, model in ((Screen(model='NX3224T024'), (), 'not a NX4832K035', 'NX4832K035'),
                                           (Screen(deaf_at=(921600,)), ('--baud', '921600'), 'did not answer at 921600', 'NX4832K035'),
                                           (Screen(stops_after=2), (), 'stopped answering', 'NX4832K035'),
                                           (Screen(), ('--baud', '300'), '--baud', 'NX4832K035')):
            done = self.load(screen, *args, model=model)
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn(words, done.stdout)
            self.assertNotIn('successfully', done.stdout)


if __name__ == '__main__':
    unittest.main()
