#!/usr/bin/env python3
"""PassAllPC=2 on every network instead of SrcRewrite (8 digit rules as the installer writes them).

    python3 -u passallpc_test.py <DMRGateway>      (inside a network namespace; needs mosquitto)
"""
import subprocess, sys, time
import netlock_test as t
from netlock_test import BM, TGIF, MNET, DMRP, MY_ID, VOICE_HEADER, VOICE_TERM, check


class PassRig(t.Rig):
    def config(self, start_net):
        text = super().config(start_net)
        out, section = [], ''
        for line in text.split('\n'):
            if line.startswith('['):
                section = line
            if line.startswith('SrcRewrite') or line.startswith('PassAll'):
                continue
            if section == '[DMR Network 1]' and line.startswith('PCRewrite0='):
                out.append(line)                             # main network, as installed
                line = 'PCRewrite1=2,1,2,1,9999999'
            out.append(line)
            if line.startswith('TGRewrite1='):
                out.append('PassAllPC=2')
                if section == '[DMR Network 1]':
                    out.append('PassAllTG=2')
        return '\n'.join(out)

    def offer(self, name, src, dst, private):
        """A master sends one call; {(caller, destination, private)} at the radio."""
        got, s = [], self.masters[name]
        def send(p):
            s.sendto(p, self.peer[name])
        old = self.pump
        def pump(seconds):
            names = self.radio
            end = time.time() + seconds
            while True:
                r = t.select.select([names], [], [], max(0, min(0.05, end - time.time())))[0]
                for sk in r:
                    pkt = sk.recvfrom(1024)[0]
                    if pkt[:4] == b'DMRD':
                        got.append((int.from_bytes(pkt[5:8], 'big'), int.from_bytes(pkt[8:11], 'big'),
                                    bool(pkt[15] & 0x40)))
                if time.time() >= end:
                    break
            old(0)                                            # keep masters answering
        self.over(lambda p: (send(p), pump(0.02)), src, dst, private, [VOICE_HEADER, 'sync', VOICE_TERM])
        pump(0.5)
        return set(got)


def tests(binary):
    r = PassRig(binary, 4)
    try:
        check('private parrot: 14009990 goes to TGIF as 9990', r.key(14009990, private=True), {TGIF: 9990})
        check('reply arrives private, unchanged', r.offer(TGIF, 9990, MY_ID, True), {(9990, MY_ID, True)})
        check('private reply from another network ignored', r.offer(MNET, 9990, MY_ID, True), set())
        check('group parrot: 14009990 goes to TGIF TG 9990', r.key(14009990), {TGIF: 9990})
        check('group reply shows with the prefix', r.offer(TGIF, 9990, 9990, False), {(9990, 14009990, False)})
        check('group parrot 31000', r.key(14031000), {TGIF: 31000})
        check('and its reply', r.offer(TGIF, 31000, 31000, False), {(31000, 14031000, False)})
        check('BrandMeister 11310997 private', r.key(11310997, private=True), {BM: 310997})
        check('reply arrives private', r.offer(BM, 310997, MY_ID, True), {(310997, MY_ID, True)})
        r.key(14009990)                                       # back to TGIF
        check('locked on TGIF: plain private 310997 goes to TGIF', r.key(310997, private=True), {TGIF: 310997})
        check('MNet private parrot', r.key(15009990, private=True), {MNET: 9990})
        check('reply arrives private', r.offer(MNET, 9990, MY_ID, True), {(9990, MY_ID, True)})
        check('call back to a plain 7 digit ID stays on MNet', r.key(3100012, private=True), {MNET: 3100012})
        check('and to a short ID', r.key(9990, private=True), {MNET: 9990})
        check('and the lock stays', r.offer(MNET, 9990, MY_ID, True), {(9990, MY_ID, True)})
        check('a prefix still picks another network', r.key(14009990, private=True), {TGIF: 9990})
        check('11310997 reaches BrandMeister', r.key(11310997, private=True), {BM: 310997})
        check('on BrandMeister: plain 310997', r.key(310997, private=True), {BM: 310997})
        r.key(15031665)
        check('private data keeps following the rules', r.key(310999, private=True, data=True), {BM: 310999})
        check('plain group call still goes to the main network', r.key(31665), {BM: 31665})
    finally:
        r.close()

    r = PassRig(binary, 0)
    try:
        for name in (BM, DMRP, TGIF, MNET):
            check('lock off: private from %s heard' % name, r.offer(name, 9990, MY_ID, True), {(9990, MY_ID, True)})
            r.pump(22)
        check('lock off: unprefixed private goes to main', r.key(9990, private=True), {BM: 9990})
    finally:
        r.close()


if __name__ == '__main__':
    broker = subprocess.Popen(['mosquitto', '-p', '1883'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    try:
        tests(sys.argv[1])
    finally:
        broker.terminate()
    print('%d failure(s)' % t.failures)
    sys.exit(1 if t.failures else 0)
