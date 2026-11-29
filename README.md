# DMRGateway-RD-NetLock

G4KLX's [DMRGateway](https://github.com/g4klx/DMRGateway) with an optional **network lock**, for the new
(Alpine based) Pi-Star OS.

The design comes from **VE3RD**'s modified gateway for Pi-Star,
[DMRGateway-6](https://github.com/ve3rd/DMRGateway-6). This is a new implementation of its network isolation
on current G4KLX code. It does not include that gateway's basic or raw modes.

## What the network lock does

The stock gateway lets any connected network take the radio. With the lock on, one network is selected and only
that network is heard.

* Add `StartNet=<name>` to `[General]`, where `<name>` is the `Name=` of a network, for example `StartNet=TGIF_Network`.
  That network is selected at startup. Without it, or with `StartNet=0`, the gateway behaves like the stock one.
* The number in a `[DMR Network <n>]` heading also works, but Pi-Star's dashboard renumbers the headings when it
  saves the file. Use the name there.
* Transmitting to a talkgroup that matches a network's rewrite or pass-all rules selects that network at once,
  even during a hold. The selection does not expire. XLX counts as a network.
* Data calls (position reports, text messages) are delivered but do not move the lock.
* Everything from other networks is dropped, including replies to a text message sent to them.
* If `StartNet` names no enabled network, nothing is heard until one is keyed, and the log says so.

## Status

Tested with a simulated radio and servers (`tests/netlock_test.py`), and on air on a simplex hotspot
(Pi 4, Pi-Star OS 2026.11.28.1) with BrandMeister, TGIF and MNet. Not tested: duplex, XLX on air, dynamic
talkgroup rules, voice announcements, remote commands, trunking.

There is no installer yet. A Pi-Star OS upgrade replaces a manually installed gateway.

---

# Original DMRGateway README

This is the DMR Gateway which allows for the connection of up to six different DMR networks to one MMDVM system. One of the networks is defined as being an XLX reflector, while the other five may be any combination of DMR+, BrandMeister, TGIF, or local HBLink systems.

This software works by use of powerful rewriting rules which allow for changes in the slot, talk group, the type, and even the destination, of the messages. Without a rewrite rule, even if it does no actual rewriting, traffic will not be passed through from that defined network to the MMDVM and back again.

For example, the default configuration moves the announcements from BrandMeister for linking and unlinking to the same talk group slot as the reflectors themselves, a far more reasonable configuration than the default BrandMeister one.

The rewrite rules don’t apply to the XLX reflector, where only the slot and the talk group used may be changed. The controls i.e. private calls, for altering the reflector are fixed. In the case of the XLX reflectors the gateway will issue voice prompts to indicate the current reflector. These are available in a number of languages.

The MMDVM .ini file should have the IP address and port number of the client in the [DMR Network] settings.

This software builds on 32-bit and 64-bit Linux systems as well as on Windows using Visual Studio 2022 on x86 and x64.

This software is licenced under the GPL v2 and is primarily intended for amateur and educational use.
