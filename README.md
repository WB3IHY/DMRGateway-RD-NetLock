# DMRGateway-RD-NetLock

G4KLX's [DMRGateway](https://github.com/g4klx/DMRGateway) with an optional **network lock**, for the new
(Alpine based) Pi-Star OS.

The design comes from **VE3RD**'s modified gateway for Pi-Star,
[DMRGateway-6](https://github.com/ve3rd/DMRGateway-6). This is a new implementation of its network isolation
on current G4KLX code. It does not include that gateway's basic mode.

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

A Pi-Star OS upgrade replaces a manually installed gateway: run `rebuild` afterwards.

## Install on Pi-Star

1. On the dashboard, set up your DMR networks (server, ID, password). Turn automatic updates off if you do not
   want an upgrade to replace the gateway unannounced.
2. Log in with SSH and run these one at a time (short lines survive copying):

       R=https://raw.githubusercontent.com/WB3IHY/DMRGateway-RD-NetLock
       wget -O netlock-setup.sh $R/network-lock/install/netlock-setup.sh
       sudo sh netlock-setup.sh

The script asks for a numbering mode, a dialing prefix for each network and the network to start on. It builds the
gateway on the hotspot, replaces the rewrite rules of the networks you give a prefix (catch-all `PassAll` lines are
kept), and installs it. It never asks for passwords and does not add or remove networks. Run it again after adding
a network.

The gateway must already be running, so DMR has to be set to go through it on the dashboard; otherwise the script
stops without changing anything. If the new gateway does not stay running, the previous one is put back, the script
says whether it is running, and the gateway's messages are saved in `/home/pi-star/netlock/last-failure.log`.

| Command | What it does |
|---|---|
| `sudo sh netlock-setup.sh` | ask, build, install |
| `sudo sh netlock-setup.sh settings` | ask, and change only the settings: no compiling (our gateway must be installed) |
| `sudo sh netlock-setup.sh rebuild` | build and install, keeping the settings |
| `sudo sh netlock-setup.sh reinstall` | like `rebuild`, but reuses the last build if nothing changed |
| `sudo sh netlock-setup.sh restore` | put the stock gateway back |

To swap between the stock gateway and this one, use `restore` and then `reinstall`. When `restore` asks about
restoring the settings, answer `n`, or your prefixes and `StartNet` are replaced by the old ones.

## Numbering

| Mode | Key | Reaches | Prefixes |
|---|---|---|---|
| 8 digit | `14031665` | TG 31665 on the network with prefix 4 | 1 to 6 (prefix 6 stops at TG 777215, the radio's limit) |
| 7 digit | `4031665` | TG 31665 on the network with prefix 4 | 1 to 9 |

Unless a network runs raw, a number with no prefix goes to the main network (DMR Network 1). A mistyped number is not rejected: it usually
lands there too, and the lock follows it. If you hear the wrong network, check on the dashboard what you sent.

### Raw mode

One network can take plain talkgroup numbers: no prefix and no translation, in either numbering mode. The setup
asks which one (`0` for none, which is the default). The other networks keep their prefixes. Plain private calls go
to the raw network too; in 7 digit mode only numbers of up to 6 digits, since longer ones overlap the prefixes.
A plain number then selects the raw network for the lock, as any keyed number does.

## Working with the dashboard

* Saving settings there renumbers the `[DMR Network n]` headings. `StartNet` uses names, so this does not matter.
  Changing a network's name, or its server, can change the name: run the script again.
* A network added on the dashboard gets no rules until you run the script or write them in DMR Policy.
* DMR Policy describes the stock gateway: it does not know about the lock.
* Do not delete the rules DMR Policy calls "never reached" (`1000001` and up on networks other than the main one).
  They are what lets you hear those talkgroups.

---

# Original DMRGateway README

This is the DMR Gateway which allows for the connection of up to six different DMR networks to one MMDVM system. One of the networks is defined as being an XLX reflector, while the other five may be any combination of DMR+, BrandMeister, TGIF, or local HBLink systems.

This software works by use of powerful rewriting rules which allow for changes in the slot, talk group, the type, and even the destination, of the messages. Without a rewrite rule, even if it does no actual rewriting, traffic will not be passed through from that defined network to the MMDVM and back again.

For example, the default configuration moves the announcements from BrandMeister for linking and unlinking to the same talk group slot as the reflectors themselves, a far more reasonable configuration than the default BrandMeister one.

The rewrite rules don’t apply to the XLX reflector, where only the slot and the talk group used may be changed. The controls i.e. private calls, for altering the reflector are fixed. In the case of the XLX reflectors the gateway will issue voice prompts to indicate the current reflector. These are available in a number of languages.

The MMDVM .ini file should have the IP address and port number of the client in the [DMR Network] settings.

This software builds on 32-bit and 64-bit Linux systems as well as on Windows using Visual Studio 2022 on x86 and x64.

This software is licenced under the GPL v2 and is primarily intended for amateur and educational use.
