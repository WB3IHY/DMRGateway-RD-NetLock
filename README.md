# DMRGateway-RD-NetLock

G4KLX's [DMRGateway](https://github.com/g4klx/DMRGateway) with an optional **network lock**, for the new
(Alpine based) Pi-Star OS.

The design comes from **VE3RD**'s modified gateway for Pi-Star,
[DMRGateway-6](https://github.com/ve3rd/DMRGateway-6). This is a new implementation of its network isolation
and numbering modes on current G4KLX code.

## What the network lock does

The stock gateway lets any connected network take the radio. With the lock on, one network is selected and only
that network is heard.

* Transmitting to a number that belongs to a network selects it at once, even during a hold. The selection does
  not expire. XLX and Pi-Star's cross-mode links count as networks.
* Data calls (position reports, text messages) are delivered but do not move the lock.
* Everything from other networks is dropped, including replies to a text message sent to them.
* A 7 digit talkgroup that several networks accept goes to the **locked** network.
* A private call to a plain number goes to the locked network, so you can answer someone you hear. A prefixed
  number still goes where the prefix says. (Voice only: private data follows the rewrite rules.)
* `9000` to `9006` are never sent to a network while the lock or raw mode is in use.
* With the lock off, the gateway behaves like the stock one.

## Numbering modes

| Mode | Key | Reaches |
|---|---|---|
| 8 digit | `14031665` | TG 31665 on network 4. 7 digit talkgroups are keyed as they are. Network 6 stops at TG 777215. |
| 7 digit | `4031665` | TG 31665 on network 4. No 7 digit talkgroups or 7 digit private IDs. |
| Raw | `9004`, then `31665` | `9001`-`9006` lock a network; plain numbers go to it unchanged. `9000` releases. |

* Networks are numbered 1 to 6.
* In 8 and 7 digit modes, a plain number that no other rule takes goes to the main network (DMR Network 1). A
  mistyped number is not rejected: check on the dashboard what you sent if you hear the wrong network.
* In those modes one network can also be set as a **raw network**, taking plain numbers in place of a prefix.
  Plain private calls then go to it, even when another network is locked.
* In raw mode, after `9000` all networks are heard and plain numbers go to the main network. Cross-mode numbers
  keep working in raw mode.
* A simplex hotspot cannot hear you while it transmits. If a code does not take, wait for a gap.

### Parrot (8 digit mode, 1 = BrandMeister, 4 = TGIF)

| Network | Call type | Key |
|---|---|---|
| TGIF | group | `14009990` or `14031000` |
| TGIF | private | `14009990` |
| BrandMeister | private | `11009990` or `11310997` |

Seen working on air: TGIF `14009990` (group and private), BrandMeister `11310997` and `310997`.

## Blocking TGIF announcements

TGIF's announcements come from caller ID 9998, on the talkgroup the hotspot is on. To stop them at the hotspot:

       sudo sh netlock-update.sh block-9998

`allow-9998` lets them through again, and menu item 8 switches between the two. The setting is
`NetDropID=9998` in `[General]`: calls arriving from any network are discarded if the caller is that number, or if
they are group calls to it. What you key from the radio is not affected. It survives a Reinstall.

## Loading a screen design (Pi-Star 5 and Pi-Star 4)

For a Nextion NX4832K035 on a USB or serial port, not on the modem's display port. Have the `.tft` file on the hotspot,
and keep a copy of the design now in the screen, to go back to.

Log in with SSH and run these one at a time. On Pi-Star 4 run `rpi-rw` first.

    R=https://raw.githubusercontent.com/WB3IHY/DMRGateway-RD-NetLock
    wget -O netlock-setup.sh $R/network-lock/install/netlock-setup.sh
    sudo sh netlock-setup.sh screen-load

It lists the designs it finds; or give the file: `sudo sh netlock-setup.sh screen-load FILE.tft`. It asks before
loading, takes a few minutes and restarts the hotspot. **On Pi-Star 4 the radio is off during the load.** If it fails,
switch the screen off and on and run it again. `sudo sh netlock-setup.sh screen-probe` loads nothing and tests the
screen's speeds. On Pi-Star 4 this is the only part of the script that runs.

## Install on Pi-Star

1. On the dashboard, set up your DMR networks (server, ID, password) and check that you can talk through them.
   Turn automatic updates off if you do not want an upgrade to replace the gateway unannounced.
2. Log in with SSH and run these one at a time (short lines survive copying):

       R=https://raw.githubusercontent.com/WB3IHY/DMRGateway-RD-NetLock
       wget -O netlock-setup.sh $R/network-lock/install/netlock-setup.sh
       sudo sh netlock-setup.sh

A menu opens. It uses the `dialog` program, which is added while the script runs and removed again
(`NL_UI=text` asks the same questions as plain text).

| Menu | Command | What it does |
|---|---|---|
| Install | `sudo sh netlock-setup.sh install` | ask, build, install |
| Change settings | `sudo sh netlock-setup.sh settings` | ask, and change only the settings: no compiling |
| Update | `sudo sh netlock-setup.sh update` | after a Pi-Star update: bring up to date what is installed (gateway, screen or both); adds nothing |
| | `sudo sh netlock-setup.sh reinstall` | install the gateway again, settings kept; builds only if something changed |
| Restore | `sudo sh netlock-setup.sh restore` | put Pi-Star's own gateway back |
| Help | | how the modes and dialing work |
| TGIF Nextion screen | `sudo sh netlock-setup.sh screen` | install or update screen support (below); also `screen-status`, `screen-remove`, `colors-on`, `colors-off` |
| Back up SD card | `sudo sh netlock-setup.sh clone` | copy this card to one in a USB reader (below) |
| TGIF Nextion screen | `sudo sh netlock-setup.sh screen-load` | load a screen design (.tft); also `screen-probe` (below) |
| | `sudo sh netlock-setup.sh rebuild` | like reinstall, but always builds |
| | `sudo sh netlock-setup.sh auto` | what the 15 minute job runs: put the saved gateway back after an update if it still fits, no questions |

You choose the numbering mode, whether the script writes the rewrite rules (the default) or shows you what to
enter on the DMR Policy page, a number for each network and where to start. A summary with your own dialing
examples comes before anything changes. It never asks for passwords and does not add or remove networks.

The gateway must already be running, so DMR has to be set to go through it on the dashboard. If the new gateway
does not stay running, the previous one is put back, and its messages are saved in
`/home/pi-star/netlock/last-failure.log`.

**After a Pi-Star update** the stock gateway is back: choose Update. Once the script has installed anything, one
command opens the menu, fetching the current script first:

       sudo sh netlock-update.sh

Everything is in that menu, including the screen and its page colors. Update reinstalls only what you had: a hotspot
with just the screen support does not get the gateway, and one put back to stock with Restore stays stock. Any
command above also works after `netlock-update.sh`. The script only replaces stock version `20261028`; with any other
it changes nothing.

**The lock is off after an update until the gateway is put back.** A Pi-Star update brings back the stock gateway, which has no lock, and every network you have enabled can then send traffic to your radio. The 15 minute job puts ours back at its next run, so the gap is up to about 15 minutes (about 7 on average) after the update's reboot. Nothing that survives an update can run sooner. Do not rely on the lock to keep a busy network off a radio left on overnight while an update could run; turn automatic updates off, or run the update yourself and check that the last line of `netlock/auto.log` says it is done.
Tried on one Pi 4: after a real update the job put the saved gateway back at its next run, 15 minutes after the reboot.

## TGIF Nextion screen

For hotspots with the TGIF Nextion screen file, set up on the dashboard as a Nextion display with screen layout 3.
Menu item 6 builds `nextion-screen/` on the hotspot and installs it in `/home/nextion-screen`, and puts the
screen loader in `/home/pi-star/nxflash`, where `flash5.sh` looks for it. It can be used
with or without the gateway above; the screen's top line (network name) needs the gateway, and shows `NA|NA|NA` while no `DMRGateway`
process is running (the gateway's last published network is kept by the broker, so a stopped gateway would otherwise
leave it on the screen). The screen asks for the line itself, every few minutes, on returning to its main page.

* A listener answers the screen's requests from MQTT and sends no timed heartbeat. It never runs the
  commands the screen sends.
* Only the name of the script a request asks for is used, so screen files naming another folder, or with a doubled
  `sudo` or a stray space, still work. Each unusual form is logged once, as a list of what to correct in the screen.
* The screen's serial port is open only while the listener writes to it, so Pi-Star's hardware scan can find the
  screen.
* The list of DMR users (callsign, name, city, state, country) is downloaded from `pistar.uk` at install and
  every night between 4 and 5 am. A download that looks wrong is ignored and the old list stays.
* Pi-Star points the display back at its own shorter list at every boot; a small root helper changes that
  setting again and restarts only the display program.
* After a Pi-Star update it comes back within 15 minutes. To do that the installer keeps a copy of
  `/etc/periodic` under `/data/etc`; while it is there, scheduled tasks added by a later update would not run.
* A call arriving just as the idle page loads can leave the screen stuck on the caller page. The listener notices
  after about 3 s and has the screen resume, writing to the screen's serial port. This needs the screen on a
  serial port of its own (not through the modem) and the display program's `[Log] MQTTLevel` at 1 or 2; the log,
  `/var/log/nextion-screen.log`, says if either is missing.
* Moving from one of the screen's own pages to another while a call or its hang time is on can leave the screen on
  the caller page with the display program still holding its updates, so the return to the main page is dropped. The
  display program redraws the call page when the screen releases its hold, and the next page's hold can arrive just
  behind it. When the host has been idle for 4 s and the screen's last request came from a call page, the listener has
  the screen resume, shows the main page and asks for its fields, which brings the screen back about 8 s after the
  hang time. Pages of the screen's own are left alone. Tried on one Pi 4 with Colors 2 and Links.
* The screen's two "Release TG" buttons work: the listener asks TGIF's web service to move the hotspot to talkgroup
  4000, the request the old Pi-Star 4 script sent. It needs an enabled DMR network with `Address=tgif.network` in the
  gateway settings; only that network's ID is read from them. The request, with that ID, goes unencrypted.
* The Last 8 Heard and last-heard detail pages are filled from the calls heard since the listener started (the last
  16 DMR callers), with location from the downloaded list. These pages hold off the display program, as the Colors pages appear to, so the
  listener
  writes their answers to the screen's serial port; they need the same serial port as above.
* A screen command the listener does not support is named in `/var/log/nextion-screen.log` as `ignored:`, without
  its arguments, which can hold passwords.
* Page colors: TGIF's themes are off until you ask for them, and the screen shows its own colors.
  `sudo sh netlock-update.sh colors-on` (or the screen menu) downloads `ColorThemes.ini` from TGIF's
  `NX4832K035-P5` repository into `/home/pi-star/TGIFSpot`; `colors-off` sets it aside. The listener reads it each
  time a page asks, and a file already there is never overwritten, so you can edit it.
* With the colors on, the Colors 2 page's **Save Modes** (each mode's theme and split) and **SAVE** (the four colors
  of the set shown) write to that file; only values on lines already there change. To allow it, the installer lets
  the listener's user (`nobody`) write the file. Other save buttons are not supported. If you replace the file
  and saving stops, run `colors-on` again to restore that permission.
* The Modes page shows which modes are on: the listener answers its two requests (which modes are enabled, and the
  hang times) from `/etc/mmdvmhost/MMDVM-Host.ini`, read each time. The page holds off the display program, so the
  answers go to the screen's serial port, as above.
* **Apply Mode** (Modes page) changes DMR, D-Star, System Fusion, P25 and NXDN as the page's buttons show them, through
  the dashboard, so screen and dashboard agree. M17 has no mode on Pi-Star 5 and is left out. It needs the dashboard
  login saved once, in a file only root can read: `sudo sh /home/nextion-screen/nxapply.sh password` (`forget`
  deletes it). Run it again after changing the dashboard password. The outcome is one line in
  `/var/log/nextion-screen.log`, beginning `setallmode:`; the screen itself shows no message. If the dashboard refuses
  the saved password it is not tried again until you save it again.
* Auxiliary Menu pages: DMRGateway (which gateway networks are on, their names and the host's address), System
  Parameters (offsets, frequencies, DMR ID, callsign, versions), Nextion Parameters (brightness), Profiles (the current
  settings, with the DMR network password the host file holds, if any) and OS / Pi-Star Info are filled in from the
  settings files, the programs' `-v` output and the OS files. Their save and load buttons are not supported yet. The
  listener's log shows each answer as sent, with any password as `xxxx`.
* Wi-Fi page: Load, the Wi-Fi Profiles List and Scan WiFi are filled in, and the Save buttons work. As on Pi-Star 4,
  they use the five profiles in `/home/pi-star/TGIFSpot/profiles/wifiprofiles.ini`, which only the screen changes:
  Wi-Fi set in the dashboard does not appear there. Save changes nothing else on the Pi. The file holds passwords and
  is not deleted by remove. Scan WiFi starts a scan and lists what it finds. Apply and Reset Lan do what Pi-Star 4's scripts do: Apply replaces
  the Pi's Wi-Fi settings and can cut you off, so read `nextion-screen/DIFFERENCES.md` first. The log shows these answers too, passwords as `xxxx`, so it names your
  saved networks and those in range, your callsign and your DMR ID: look before you send it to anyone.
* How this differs from the Pi-Star 4 scripts, and what is not done yet:
  [`nextion-screen/DIFFERENCES.md`](nextion-screen/DIFFERENCES.md).
* Remove puts the display setting back and deletes what was added; the color file stays.

Tried on a Pi-5: the main and caller pages with real DMR, D-Star, System Fusion, NXDN and P25 calls, and the Last 8
Heard page. D-Star, System Fusion, NXDN and P25 were network calls only; none has been tried received over the radio.

## Back up the SD card

Menu item 7 (`sudo sh netlock-setup.sh clone`) copies the running hotspot's SD card to a card in a USB reader,
using `sd-clone/pi-clone.sh`. It does not need the gateway or the screen support. For Pi-Star OS (the Alpine based
release) only.

1. Put a spare card in a USB reader and plug it into the hotspot. **Everything on that card is erased.**
2. Choose item 7, pick the card by its size and name, then type what it asks (for example `erase sda`).
3. Leave the radio and settings alone until it says `Done.` It takes several minutes.
4. To use the copy, shut the hotspot down and put the new card in the SD slot. It will not boot from USB.

It refuses the hotspot's own card, disks that are not USB or are mounted, cards that are too small, and a
Pi-Star update waiting to be confirmed. The boot and system partitions are copied as they are, `/data` (your
settings and files) is made afresh to fill the new card, and the copy is checked. **The copy holds your passwords
and settings:** look after it like the original.

Tried once on a Pi 4, to a card slightly smaller than the original (31.3 GB from 31.9 GB), which then booted and
worked. Much smaller cards such as 16 GB should do but have not been tried, nor have other Pi models.
Test: `python3 sd-clone/tests/pi_clone_test.py` (made-up disks; needs no root).

## What it writes

* `[General]`: `StartNet=<network name>` (`0` = lock off); in raw mode `RawMode=1` and `Select1` to `Select6`
  naming the network each of `9001`-`9006` locks. Names are used because the dashboard renumbers
  `[DMR Network <n>]` headings.
* For each network you number: its rewrite rules (8 and 7 digit modes), and `PassAllPC=2` so private replies
  reach the radio as private calls. The main network also gets `PassAllTG=2`.

## What it publishes (MQTT)

On Pi-Star Beta the gateway has no log file: other programs, such as a screen, read MQTT from the Pi's own broker.
Besides the usual `dmr-gateway/log` text (including `Network lock: now on <name>`), the lock adds two topics.

* `dmr-gateway/network` (**retained**, so a program that starts later is handed the answer at once): the active
  network, sent at startup, when the lock changes and when it is released.
  * `{"network":{"locked":true,"id":2,"name":"TGIF_Network"}}`
  * `{"network":{"locked":true,"name":"XLX"}}` (XLX has no number)
  * `{"network":{"locked":true}}`: the lock is on but no network has been chosen yet
  * `{"network":{"locked":false}}`: the lock is off
* `dmr-gateway/keyup` (not retained): one message for every key-up from the radio, even when the lock does not
  change. Data calls such as position reports do not send one.
  * `{"keyup":{"id":4,"name":"TGIF_Network","slot":2,"src_id":3111644,"dst_id":14031665,"net_dst_id":31665,"group":true}}`
  * `id` is the `[DMR Network <n>]` number, `dst_id` what the radio dialled, `net_dst_id` what went to the network.

## Working with the dashboard

* Saving on the dashboard keeps the lock's settings. Checked on Pi-Star OS 2026.12.07.1 by saving a network
  change, a DMR Policy rule and a general setting. Raw mode's `RawMode` and `Select` lines were not part of that check.
* Changing a network's name or server can change the name: run Change settings again.
* A network added on the dashboard gets no rules until you run Change settings or write them in DMR Policy.
* DMR Policy describes the stock gateway: it does not know about the lock.
* Do not delete rules DMR Policy calls "never reached" (`1000001` and up on networks other than the main one).
  They are what lets you hear those talkgroups.

## Status

The behaviour above is covered by simulated tests (`tests/`), apart from the points under "not tried". On air on
a simplex hotspot (Pi 4, Pi-Star OS 2026.11.29.1) with BrandMeister, TGIF and MNet: 8 digit and raw modes,
private calls and parrot, a 7 digit call staying on the locked network, and Install and Change settings from the
menu.

**Not tried on a Pi:** Restore with this menu, entering the rules yourself, 7 digit mode,
cross-mode, XLX. **Not tested at all:** duplex, dynamic talkgroup rules, voice announcements, remote commands,
trunking.

## Changes

### 2027-01-02
* Screen support: the Local Weather page now fills in when a call comes in while the forecast is being fetched.
  Before, it stayed empty until Reload was pressed.

### 2026-12-31
* Screen loader: `nxflash.sh` asks the screen its model and refuses a file made for another one. Before, run by hand it
  took every screen for a 3.5" and refused a 2.4" (NX3224K024).
* Screen loader: after a failed load it prints the whole line to type, with full paths, for the loader that failed and
  for the slower one. Tried with a simulated screen, not yet on a real one.

### 2026-12-30

* Screen support: the Flash page's **Update Scripts** button works (screen tag `2026-12-30-C`).
* Screen support: installing it now brings `/home/pi-star/Scripts` to the newest tagged release. Before, a hotspot
  without the one-line installer could keep an old `gitcopy.sh` that downloaded untagged work.

### 2026-12-23
* New `install/install-screen.sh`: a short script that fetches the current `netlock-setup.sh` and installs screen
  support on Pi-Star 5 (`sudo sh install-screen.sh`). It is meant to be handed out from another repository, so there
  is nothing there to keep up to date. Its checks and download were tried on a PC, not on a Pi.

### 2026-12-21
* `netlock-setup.sh` has `screen-load` and `screen-probe` (also items 5 and 6 of the screen menu), on Pi-Star 5 and
  Pi-Star 4. They fetch the screen loader into `/home/pi-star/nxflash` and run it.
* Screen loading: `nextion-screen/nxflash.sh` now uses `nxload` (new, `nxload.cpp`, committed built as one static ARMv6
  program), so nothing is installed for a load. Measured by hand on a Pi 4B (NX4832K035, CP2102 adapter, 12.6 MB design):
  190 s in all, against about 45 minutes with `nextion.py`. The script with `nxload` has since loaded a design on a Pi-Star 5
  and a Pi-Star 4 hotspot (178 to 192 s of sending at 921600). The 115200 retry and `--nextion-py` are not yet tried there.
* `nxflash.sh --nextion-py FILE.tft` uses the old loader; it is never chosen by itself. `nxflash.sh --probe` loads
  nothing and tests which speeds the screen takes. After a load that failed once sending had begun, the next one is sent
  at 115200. The newer upload command (`nxload --fast`) is not used: it is tested only against a pretend screen.
* `nxflash.sh` also runs on Pi-Star 4. There it takes the screen's port from `[NextionDriver]`, and stops NextionDriver,
  MMDVMHost, the MMDVMHost timer, the watchdog and cron for the load: **the radio is off until the load ends.** A good
  load restarts the hotspot; after a failed one everything stopped is started again. A read-only card is made writable
  only to write or remove the failed-load marker, then set back. Nothing is installed, for either loader. Tested with
  stand-ins, and the card's remount on a real read-only filesystem on a PC.
* Pi-Star 4: if calls don't show on the screen after the restart, run `sudo systemctl restart mmdvmhost`. MMDVMHost can
  start before NextionDriver is ready for it (seen on both restarts of one hotspot; once it recovered by itself).

### 2026-12-22
* Screen support: the Flash page's **OK to Flash** button now loads the screen file on Pi-Star 5.
* Screen support: **OK to Flash** also works with screen tag 2026-12-22-F, where the button runs `flash5.sh`.
* Screen support: the flags on the call pages of screen tag 2026-12-22-B work (`getflag.sh`, answered from the
  package's `flags.txt`), and the Flash page shows the screen file's date.

### 2026-12-20
* Screen support: the **Local Weather** page of screen tag 2026-12-20-E works. Weather data by
  [Open-Meteo.com](https://open-meteo.com/) ([CC BY 4.0](https://open-meteo.com/en/licence)). The hotspot's location,
  rounded to about 1 km, is sent to Open-Meteo only when that page asks.
* Screen support: caller lookup now matches the whole DMR ID or callsign, and the network line is left alone after a
  call in another mode, as the Pi-Star 4 scripts now do.
* Screen support: the DMR network line comes back after a D-Star call and then a DMR one.

### 2026-12-19
* Screen support: the Flash page's **GIT Copy** buttons now work, running Phil's `gitcopy.sh`, and the page shows
  whether a screen file is ready. `git` is installed when needed. Flashing itself is not part of this.

### 2026-12-18
* Screen support: the Last Heard and Last 8 pages now include D-Star, System Fusion, P25 and NXDN calls, and the
  single-caller page shows first and last name. The list still starts empty after a restart.
* Screen support: the screen could go dead after a mode change, when the watcher restarted the display program while
  Pi-Star was restarting it. A new display program is now left alone for 20 seconds. Run the installer's **Update**.
* Screen support: the temperature is now sent as Phil's `gettemp.sh` writes it, Celsius then Fahrenheit
  (`43.3C|110.0F`). Run the installer's **Update** to get it.

### 2026-12-17
* Screen support: the listener no longer sends the screen a heartbeat every 3 seconds. Its click could act on
  whatever page was showing. With an older screen file the restart timer may come back; nothing is restarted.
* Screen support: `getlhtime` now includes D-Star calls, so the idle page's last-heard time and duration are updated
  after a D-Star call (they stayed at `--:--/0.0`). Run the installer's **Update** to get it.

### 2026-12-16
* Gateway: merged upstream `g4klx/DMRGateway` to `4513514`. Voice and data a server sends as the original 53 byte
  packets are accepted (they were dropped), and a call to XLX with no XLX connection no longer crashes the gateway.
  Run the installer's **Update** to get it.
* Screen support: `getuserinfo` is answered from the user list, as Pi-Star 4's script answers it. The screen design
  tagged `Looks-Good-on-Pi-Star-Ver-4` asks for it on YSF calls but does not yet show the answer.

### 2026-12-13
* Screen support: Wi-Fi Load and List show the profiles in `wifiprofiles.ini`, and the Save buttons write to it. The
  screen support no longer reads the Pi's own Wi-Fi settings, and its sudo rule for that file is removed.
* Screen support: the Wi-Fi page's Apply (Single and Multi) and Reset Lan buttons work.

### 2026-12-12
* Screen support: the Modes page's **Apply Mode** button works (see above).
* Screen support: fixed the Wi-Fi page's Load, List and Scan stopping after a Pi-Star update, which removed the sudo
  rule they need. The rule is now put back whenever the screen service starts.
* Screen support: fixed the main page reloading over and over. The stuck-screen recovery now waits 3 s, and does
  not load the page a second time unless a call has come in between.
* Screen support: the Colors pages are now sent the page's or color set's name, as the Pi-Star 4 script sends it.

### 2026-12-11
* Screen support: `/var/log/nextion-screen.log` now shows the Wi-Fi, Profiles and System Parameters answers too, with
  passwords as `xxxx` (an empty password stays empty). These show network names, your callsign and your DMR ID.

### 2026-12-09
* New `nextion-screen/nxflash.sh FILE.tft`: loads a screen design into a Nextion on a USB adapter, with Pi-Star 4's `nextion.py` (copied unchanged). Python is installed for the load and removed; MMDVM-Display is frozen and the listener stopped meanwhile; the radio side stays on. Pi-Star's own Load Design serves only a screen on the modem's display port. Tested with stand-ins only: The hotspot restarts after a load that worked, as on Pi-Star 4. Run once on a Pi 4 (12.6 MB design): the load worked; before the restart was added the screen refreshed over and over until the Pi was rebooted.
* A screen command the listener cannot read, such as `setcolorset.sh6 ...` with no space after the script name, is still dropped (Pi-Star 4 would fail it too), but is now named once in `/var/log/nextion-screen.log`: `not understood, ignored: "<first word>"`. Only the first word is logged, never the arguments. Found when a Colors 2 Save did nothing and left no trace. Nothing is accepted that was not accepted before.
* Screen support: a screen left on the caller page after a call is freed by itself. Seen on the Colors 2 and Links pages:
  the release when one of the screen's own pages is left during a call or its hang time makes MMDVM-Display redraw the call
  page, and the next page's hold can follow within a millisecond, so the "back to idle" is dropped for good. Four seconds after
  the host goes idle, with the screen's last request from a call page, the listener now asks it to resume, shows the main
  page and asks for its fields. Tried on one Pi 4: frozen at 11:33:17, back at 11:33:31 with no tap. A page of the screen's
  own, a new call, or the main page loading by itself leave it alone.
* Screen support: the top line (`getDMRnetwork`) now shows `NA|NA|NA` when no `DMRGateway` process is running, instead of
  the network the gateway last published (the broker keeps that after the gateway stops or crashes). New listener option
  `-g` names the process, for tests. If the listener cannot see the process list it does not blame the gateway. Tried
  on one Pi 4: with the gateway running, in the second it was stopped (Pi-Star restarts it within about a second), and
  after it returned, the answers were `GW:2`, `NA|NA|NA`, `GW:2`.
* Rebased onto upstream `dba831c` (g4klx PR #164: the remote commands `enable netN` / `disable netN` now take any
  network number, not only 1 to 5). Builds fine over either stock gateway commit; the version is still `20261028`.
* New `sudo sh netlock-setup.sh auto`, run by a 15 minute job (`/data/etc/periodic/15min/netlock-auto`, added by
  Install, Rebuild, Reinstall, Update and Screen when the screen support's folder exists). After a Pi-Star update has
  put the stock gateway back, it installs the saved build again, offline and without questions, but only when the stock
  gateway is the same commit the saved build was made against. Otherwise it waits and writes why to
  `netlock/auto.log`; run Update then. It tries once per stock gateway and saved build, and puts the previous gateway
  back if the new one does not stay up. Tried on one Pi 4: a real Pi-Star update brought a new stock commit, and it
  waited as intended. A later real update, with the stock commit unchanged (`dba831c`), was put right by the job at its next run, 15 minutes after the reboot; during that time the stock gateway, with no lock, was running. Not checked: that each network logged in (the Pi had no `mosquitto_sub`).

### 2026-12-08
* Screen support: fixed the Wi-Fi page showing nothing after Wi-Fi was saved on the dashboard, which leaves the
  Wi-Fi file readable by root only. The installer adds a sudo rule letting the listener read that one file, and
  the log now says so if it cannot be read.
* Screen support: network names the dashboard writes in hex are shown as names.
* Installer: `colors-on` and `colors-off` now refuse to run on anything but Pi-Star OS (Pi-Star 5), like the other
  installs, so a Pi-Star 4's own color file is never renamed.
* Listener tests: `NXTEST_ONLY=wifi` (or another section) runs one section.
* Screen support: the stuck-screen recovery now also watches a main page loaded by hand while a call is on (for
  example going back from the Modes page). Before, that freeze was not noticed.
* Installer: removed the warning against applying changes on the dashboard. Dashboard saves were checked and keep
  the lock's settings (see Working with the dashboard).

### 2026-12-06
* Screen support: the Modes page is filled in (which modes are enabled, and the hang times), read from
  `MMDVM-Host.ini`. Checked on the Pi-Star 5 Beta test Pi: DMR on, the rest off, as in the file. Apply Mode is not
  supported yet. The listener tests can run on another broker port (`NXTEST_PORT`) when a broker is already on 1883.
* Screen support: the Auxiliary Menu pages DMRGateway, System Parameters, Nextion Parameters, Profiles and OS / Pi-Star
  Info are filled in (`getgate`, `getsystem`, `getversions`, `getnextion`, `getpiprofile`, `getinfo`). On the Pi-Star 5
  Beta the RX and TX frequencies are read from `[Modem]`, where that host file keeps them. Checked on the test Pi.
* Screen support: the Wi-Fi page's Load, List and Scan buttons are answered (`getwifiprofile`, `getallwifi`,
  `getwifilist`) from `wpa_supplicant.conf` and the Pi's last scan. The new options `-W` and `-S` name the two for tests.

### 2026-12-05
* Screen support: a button that expects no answer and is not supported is now named in the log, and so is a request
  whose arguments are not understood. Arguments are not logged.
* Screen support: the request for all pages' theme and split settings (`getallmodecolors`) is answered, so the
  Colors pages show each mode's theme and split. Colors 1 reads the list shifted by one and is allowed for; its six
  boxes matched the color file on one Pi 4.
* Screen support: Colors 2's request for one color set is written to the screen's serial port.
* Screen support: Colors 2's Save Modes and SAVE buttons now write the color file. Checked on one Pi 4: a Split
  setting and one color were saved and read back by the page.

### 2026-12-04
* `netlock-update.sh` now opens the menu; menu item 3 (Update) brings up to date only what is installed. Before,
  running it with no word installed the gateway even on a hotspot that only had the screen support.
* Screen support: the screen's request for page colors is answered, and `colors-on` / `colors-off` switch TGIF's
  themes. Tested with a simulated screen.
* New gateway setting `NetDropID`, and `block-9998` / `allow-9998` (menu item 8) to stop TGIF's announcements. Tried on one Pi 4: a real
  announcement was blocked.
* Screen support: the listener no longer keeps the screen's serial port open. While it did, the hardware scan that
  Pi-Star ran after an update (2026.12.04.2) skipped the port and switched the display program off.
* Screen support: requests are accepted whatever folder they name, including misspelled ones, with a leading space or
  a doubled `sudo`.
* The installer leaves `netlock-update.sh` in the home folder: one command to reinstall after an update.

### 2026-12-03
* TGIF Nextion screen: the Last 8 Heard page's answers now reach the screen (they are written to its serial port),
  with state and country. The detail page for one caller is now answered, and the last-call answer includes the
  location. Tried on one Pi 4: both pages filled in, and the detail page opened from a Last 8 Heard entry and from
  the main page.
* TGIF Nextion screen: the "Release TG" buttons now work. Tried on one Pi 4: both buttons, each seen to take effect
  on the TGIF self-care page.
* TGIF Nextion screen: the screen's request to restart MMDVM was being ignored; it now restarts the heartbeat, as
  intended. Tested in simulation.
* TGIF Nextion screen: a screen stuck on the caller page is now freed by itself. Cause: a page change from the
  display program reaching the screen while its idle page is still loading. Tried on one Pi 4, hang time 3 s: four
  lockups during back-to-back calls were each cleared in about 1.5 s. The case where the hotspot is already idle
  again is covered by simulated tests and was tried by hand, not yet by the listener on a Pi.

### 2026-12-02
* Back up SD card (`sd-clone/`, menu item 7, `clone`): copy the running card to a card in a USB reader.
* TGIF Nextion screen support (`nextion-screen/`, menu item 6). Tried on one Pi 4: install and remove from the
  menu, main screen on DMR calls, reboot, list download, and a real Pi-Star update (2026.12.01.1 to .2), after
  which it came back by itself and gateway Reinstall reused the earlier build. **Not yet seen:** the nightly
  list download.
* New MQTT topics `dmr-gateway/network` (retained, the active network) and `dmr-gateway/keyup` (every key-up);
  see "What it publishes". Asked for by VE3RD for the Nextion screen. Tested with `tests/mqtt_publish_test.py`.

### 2026-11-30
* Raw mode with `9001`-`9006` and `9000`; the codes are no longer sent to networks.
* The locked network gets first claim on 7 digit talkgroups and on plain private voice calls.
* Setup is a guided menu with help; you may enter the rewrite rules yourself.
* `SrcRewrite` lines are replaced by `PassAllPC=2`: private replies now arrive as private calls.
* The main network accepts its own prefix for private calls. 7 digit mode numbers are limited to 1-6.
* Restore keeps your current settings unless you ask for the old ones.

**Upgrading from the earlier version:** download the script again, choose **Update** (it builds the new
gateway), then **Change settings** to write the new rules.

---

# Original DMRGateway README

This is the DMR Gateway which allows for the connection of up to six different DMR networks to one MMDVM system. One of the networks is defined as being an XLX reflector, while the other five may be any combination of DMR+, BrandMeister, TGIF, or local HBLink systems.

This software works by use of powerful rewriting rules which allow for changes in the slot, talk group, the type, and even the destination, of the messages. Without a rewrite rule, even if it does no actual rewriting, traffic will not be passed through from that defined network to the MMDVM and back again.

For example, the default configuration moves the announcements from BrandMeister for linking and unlinking to the same talk group slot as the reflectors themselves, a far more reasonable configuration than the default BrandMeister one.

The rewrite rules don’t apply to the XLX reflector, where only the slot and the talk group used may be changed. The controls i.e. private calls, for altering the reflector are fixed. In the case of the XLX reflectors the gateway will issue voice prompts to indicate the current reflector. These are available in a number of languages.

The MMDVM .ini file should have the IP address and port number of the client in the [DMR Network] settings.

This software builds on 32-bit and 64-bit Linux systems as well as on Windows using Visual Studio 2022 on x86 and x64.

This software is licenced under the GPL v2 and is primarily intended for amateur and educational use.
