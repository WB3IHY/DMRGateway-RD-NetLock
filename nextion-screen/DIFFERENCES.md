# How the Pi-Star 5 listener differs from the Pi-Star 4 scripts

The rules this list serves:

1. What a user sees and does on a Pi-4 must be identical on a Pi-5, troubleshooting included.
2. Our replacements only duplicate what the Pi-Star 4 scripts do, unless Pi-Star 5 needs additional or
   different methods. Those are written down here.

`profiles.ini`, `wifiprofiles.ini` and `ColorThemes.ini` must be used, and Pi-Star 4 must keep working whatever
we do for Pi-Star 5.

NextionDriver on Pi-Star 4 sends the screen a heartbeat while it is on the main page. The listener on Pi-Star 5
sends none: it does not know which page is showing, and the heartbeat's click can act on the page it lands on.

## Everywhere

| Pi-Star 4 | Pi-Star 5 |
|---|---|
| The screen's command runs a script | One program, `nxlistener`, reads the command and does the work. No script runs |
| Trace a problem through the script | Read `/var/log/nextion-screen.log`: it names each request by the script's name and shows the answer (passwords as `xxxx`) |
| Scripts in `/home/pi-star/TGIFSpot` | Program in `/home/nextion-screen`. Only the script's name is looked at, not its folder |
| Settings in `/etc/mmdvmhost`, `/etc/dmrgateway` | `/etc/mmdvmhost/` is a folder; the gateway settings are in `/etc/dmrclients/DMRGateway.ini` |
| `mmdvmhost.service restart` | Changes go through the Pi-Star 5 dashboard, which restarts what it needs |

## Differences to fix (rule 1)

The screen shows something else on Pi-Star 5 than the script would give it.

| Script | Pi-Star 4 script answers | Pi-Star 5 listener answers |
|---|---|---|
| `getDMRnetwork.sh` | A line for the current mode: DMR (gateway or direct), P25, YSF, NXDN or D-Star | The DMR gateway's network only; nothing after a call in another mode, as the script |
| `getDMRnetwork.sh`, before any call | `NA\|NA\|NA` until the log holds a call | The network as soon as the gateway connects |
| `getLH8.sh`, `getLH1.sh`, `getlhd.sh`, `getlhtime.sh` | From the log file, so earlier calls are there after a restart | Calls heard since the listener started |
| `getLH8.sh` | Looks up YSF callers who are not in the list on hamdb.org | No lookup |
| `getLH1.sh` | Reads a D-Star, YSF, P25 or NXDN log line as if it were DMR | Date, time, mode, caller, names, talkgroup or reflector, loss, duration |

Seen on the main page (photos of both, 12-12), not from the listener:

* **My Location** can be empty on Pi-Star 5 until the first call, then it fills in and scrolls.
* The date and time are written differently (`12/12/26 8:26:09 PM`, Pi-Star 4: `12/12/2026 08:26:00`): the display
  program's format settings.

## Apply Mode (`setallmode.sh`)

* Goes through the dashboard instead of editing the settings file. It needs the dashboard login, saved once:
  `sudo sh /home/nextion-screen/nxapply.sh password`.
* The script first turns every mode off, including POCSAG, M17 and the cross modes. The listener changes only
  DMR, D-Star, System Fusion, P25 and NXDN.
* The script sets each mode's Network switch as well. The listener leaves that to the dashboard. Not yet checked
  for every mode.
* The screen sends six values, the sixth from its M17 button. The script uses the sixth for POCSAG and a seventh
  for M17, so on Pi-Star 4 the M17 button switches POCSAG. Pi-Star 5 has no M17 mode, so the listener leaves it out.
* The result is one `setallmode:` line in the log.

## The saved Wi-Fi profiles (`wifiprofiles.ini`)

Load and List (`getwifiprofile.sh`, `getallwifi.sh`) read the file, as the scripts do, and only the screen changes it.
Networks added, changed or removed in the Pi-Star 5 dashboard do not reach it (ruled by VE3RD, 2026-12-13).
Pi-Star 5 adds:

* A file that is missing is created, with five empty profiles. A file already there, for example copied from a Pi-4,
  is read as it is. So a new Pi-5 shows nothing in Load and List until a profile is saved on the screen.
* It is owned by `pi-star`, group `nobody` (the listener), mode 660: it holds Wi-Fi passwords.

The Save buttons (`savewifiprofile.sh`, `savewifipri.sh`, `savewifistr.sh`) write the file and nothing else, as
the scripts do, including the priority used when none is sent (or one that is not all digits), `id_str` taken from the fifth value (`None` when a screen sends only four), and nothing done
for fewer than three priorities or ID strings. Where Pi-Star 5 differs:

* What is typed is written as it is. The scripts' `sed` mangles a password holding `&`, `/` or `\`.
* A profile Save with more than five words (a name or password with a space, sent without quotes) saves nothing
  and says so in the log. Pi-Star 4 saves the wrong words.
* A missing or wrong profile number saves nothing.
* Every Save is written to the log, the password as `xxxx`.

## Apply and Reset Lan (`setwifi.sh`, `setwifi2.sh`, `wpa_cli reconfigure`)

`nxwifi.sh` writes the same `wpa_supplicant.conf`, byte for byte, as the two scripts, and reconnects when they do.
That includes what may surprise (VE3RD's rule: only duplicate the scripts):

* Single with blank fields replaces all Wi-Fi with a network named after the Pi, password `raspberry`.
* Multi writes all five profiles, empty ones too, and does not reconnect. `wpa_supplicant` refuses the whole file if a
  password is shorter than 8 characters, which an empty profile's is, so Wi-Fi is then lost at its next start.
* Both write `country=US`.
* Single writes priority 90. The dashboard shows it, though its own form only offers 0 to 10.

Where Pi-Star 5 differs:

* The listener is not root, so the file is written by `nxwifi.sh` through a sudo rule for its three actions. The name
  and password go to it down a pipe, never on a command line, and the log shows the password as `xxxx`.
* The script's second try after a failed write, and its remounting of the card, are not copied.

## Flash page: GIT Copy and Update Scripts (`gitcopy.sh`, `update.sh`, `checkfortft.sh`)

The listener runs Phil's `gitcopy.sh` unchanged (from `/home/pi-star/Scripts`), as root through
`nxgitcopy.sh`, and shows its last line. `checkfortft.sh` is answered by the listener as the script in the package does.
**OK to Flash** works as it looks. The screen runs Phil's `flash5.sh` (screen tag `2026-12-22-F` on; before that it sent
the byte `FB`, which NextionDriver flashes on itself). On a Pi-5 the listener takes either and runs `nxbutton.sh`, which
loads the downloaded file with `nxflash.sh` (USB or serial screen) and restarts the hotspot. If a load fails part way the
screen has no buttons left: switch off and on, then use `screen-load` over SSH. `nxflash.sh` asks the screen its model,
refuses a file for another one, and after a failed load prints the whole line to type.
NextionDriver's progress messages ("I will write N blocks") are not shown on a Pi-5.
`getflag.sh` (the flags on the call pages) is answered by the listener from the package's `flags.txt`.

* **Update Scripts** sends a `wget` of Phil's `update.sh`. The listener does not run the screen's line: `nxgitcopy.sh
  Scripts` downloads `update.sh` from the `main` branch and runs it, with the same 5 minute limit. If the download fails
  the screen shows `ERROR: download failed` (on a Pi-4 it shows nothing). The installer runs the same step.
* After the `checkfortft.sh` answer the listener refreshes the page a second time: without it "Display Model" stays
  blank and both GIT Copy buttons refuse.
* The screen shows a `gitcopy.sh` result only briefly, or not at all, when an earlier `checkfortft.sh` text is there.
* Pi-Star 5 has no `git`, and an update removes it: the helper installs it when a button is pressed.
* The script refuses **Original** on Pi-Star 5, and the screen shows its message.
* A download over 5 minutes is stopped with an error, and `crond`, which the script had stopped, is started again. A second press while one runs does nothing.
* If the screen is back on the main page when the download ends, the result is only logged.
* The script gives all of `TGIFSpot` to `pi-star`; the watcher gives the profiles file back to the listener within 10 s.

## Other differences, on purpose or needed by Pi-Star 5

| Script | Pi-Star 5 |
|---|---|
| `releasetg.sh` | Same web request. The ID is the one of the gateway network with address `tgif.network` |
| `restartMMDVM.sh` | Nothing is restarted. The listener takes it to mean it missed the return to idle, and sends nothing back. (The script is not in the package, so it was not compared) |
| `getallmodecolors.sh` | For the Colors 1 page, M17's pair is sent first, because that page fills its boxes from the second pair |
| `getversions.sh` | The display program is MMDVM-Display, not NextionDriver |
| `getnextion.sh` | The last field (the repository tag) is empty |
| `getsystem.sh`, `getpiprofile.sh` | Frequencies may come from the `[Modem]` section |
| `getinfo.sh` | The processor field is the Pi's model name |
| `getwifilist.sh` | Names are kept as they are, strongest first, no repeats |

## Same result

`getcolorset.sh`, `getallmodes.sh`, `getallmodehang.sh`, `getgate.sh`, `setmodeset.sh`, `setmodesplit.sh`, `setcolorset.sh`, `setmodecolor.sh` (the Colors 1 mode boxes: sets `Theme=` and `Split=` of one page; a value not sent is written blank, as the script does; a mode that is not one of the seven pages, a value that is not a number, or more than three words saves nothing and says so in the log, where the script's `sed` would match any section containing the text), and the
fields of `getsystem.sh` and `getpiprofile.sh`.

## Noticed in the scripts (for Pi-Star 4)

* `releasetg.sh`: the test `[ Net1 = "TGIF_Network" ]` compares the word `Net1`, not its value, so it never matches.
  Through the gateway the ID is then always that of network 4.
* `getwifilist.sh`: `tr -d "x00"` removes every `x` and `0` from network names. The second page reads line 12 and
  then line 13 into the same field, and repeats line 16.
* `setallmode.sh`: see Apply Mode above.

## Network line

With the network answer, the listener also writes `MMDVM.t105` (the top line) directly. On tag 2026-12-20-E the line a
D-Star page wrote stayed there although the answer was sent. Whether Pi-Star 4 does the same has not been checked.

## `getuserinfo.sh`

As the script of tag 2026-12-20-E: only the DMR ID or callsign column, whole, in any case. One difference: the listener
takes off the commas that one page of the screen puts around a callsign. The script does not, so on Pi-Star 4 that page
answers `Not Found`. Unlike the script, letters that are not plain ASCII become `?`, and quotes and `|` are left out of
a value, so they cannot break the screen's field.

## `getweather.sh`

Done in the listener, as the script of tag 2026-12-20-E: same answer and units, location rounded to 2 decimals, each
answer kept 30 minutes (in memory rather than `/tmp`, so a listener restart fetches again). It reads the location from
`/etc/pistar-mcp/pistar-mcp.ini`. An answer that arrives after the screen has asked for another page is not written.

## Added on Pi-Star 5

* A screen left on "hold" (stuck on a call page) is freed by the listener.
* The user list is downloaded and kept by the screen support, and a small watcher points the display at it again
  after Pi-Star changes that setting.

## Not done yet on Pi-Star 5

The log shows each of these as `ignored:` if the screen asks for it. Names are from the current screen file.

* Wi-Fi: `resetpw`
* Profiles: `activateprofile`, `saveprofile`, `getprofile`, `getprofilelist`, `getprofileaddresses`
* Settings: `setsystem`, `setnextion`, `setallhang`, `setrxoffset`, `setGWNets`, `setmasterdmr`,
  `SaveButton_mmdvm`, `updatepiconfig`
* Cross modes: `getdmr2xxx`, `getysf2dmr`, `getysf2nxdn`, `getysf2p25`, `setdmr2nxdn`, `setdmr2ysf`, `setysf2dmr`,
  `setysf2nxdn`, `setysf2p25`
* Other: `update`, `updatend`, `nxupdate`, `npsdone`, `netpps`, `getpower`,
  `getber`, `getcur`, `getm17`, `getmodehang`, `getdstarref`, `getTGIFconn`, `getlastcolor`, `getstripped`

`getdstarref` is not answered. The screen asks for it on every D-Star call (tag 248b4b0). Its Pi-Star 4 script reads the
newest `/var/log/pi-star/MMDVM*` file, which Pi-Star 5 does not have, and from the code it prints nothing either way.
On Pi-Star 5 the reflector box fills from the display program's own data (seen 2026-12-17: `via REF038 C`), as long
as the host reports a reflector. Not checked on a Pi-4: what the D-Star line of `getlhtime.sh` prints there. The script
reads the duration from field 18 of the last log line, and a D-Star line may be laid out differently.

## How this was checked

The listener's code was read against the scripts in the package of 2026-12-12 (`fa9da44`). The two were not run
side by side on the same data.

The 2026-12-15 screen (tag cde495f) has no `setallmodecolor` in it, so that script is not needed. Against the 12-10 screen, no script name is new; `getuserparams`, `setuserparams` and `web` are gone. Tapping the Colors 1 page title sends `getlastcolor` (ignored) and opens the Color Set page.
