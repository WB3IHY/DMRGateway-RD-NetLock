# How the Pi-Star 5 listener differs from the Pi-Star 4 scripts

The rules this list serves:

1. What a user sees and does on a Pi-4 must be identical on a Pi-5, troubleshooting included.
2. Our replacements only duplicate what the Pi-Star 4 scripts do, unless Pi-Star 5 needs additional or
   different methods. Those are written down here.

`profiles.ini`, `wifiprofiles.ini` and `ColorThemes.ini` must be used, and Pi-Star 4 must keep working whatever
we do for Pi-Star 5.

## Everywhere

| Pi-Star 4 | Pi-Star 5 |
|---|---|
| The screen's command runs a script | One program, `nxlistener`, reads the command and does the work. No script runs |
| Trace a problem through the script | Read `/var/log/nextion-screen.log`: it names each request by the script's name and shows the answer (passwords as `xxxx`) |
| Scripts in `/home/pi-star/TGIFSpot` | Program in `/home/nextion-screen`. Only the script's name is looked at, not its folder |
| Settings in `/etc/mmdvmhost`, `/etc/dmrgateway` | `/etc/mmdvmhost/` is a folder; the gateway settings are in `/etc/dmrclients/DMRGateway.ini` |
| `mmdvmhost.service restart` | Changes go through the Pi-Star 5 dashboard, which restarts what it needs |

## Apply Mode (`setallmode.sh`)

* Goes through the dashboard instead of editing the settings file. It needs the dashboard login, saved once:
  `sudo sh /home/nextion-screen/nxapply.sh password`.
* The script first turns every mode off, including POCSAG, M17 and the cross modes. The listener changes only
  DMR, D-Star, System Fusion, P25 and NXDN.
* The script sets each mode's Network switch as well. The listener leaves that to the dashboard. Not yet checked
  for every mode.
* M17 is left out: Pi-Star 5 has no M17 mode. (The script uses the screen's sixth value, its M17 button, for
  POCSAG.)
* The result is one `setallmode:` line in the log.

## Other requests that change something

| Script | Pi-Star 5 |
|---|---|
| `releasetg.sh` | Same web request. The TGIF network is found by its address, `tgif.network`, not by its name |
| `restartMMDVM.sh` | Nothing is restarted. The listener takes it to mean it missed the return to idle, and sends the heartbeat again |
| `setmodeset.sh`, `setmodesplit.sh`, `setcolorset.sh` | Write to `ColorThemes.ini`. Only values on lines already in the file change |

## Pages that only show information

| Page | Pi-Star 5 |
|---|---|
| Colors | From `ColorThemes.ini` |
| Modes | From `MMDVM-Host.ini` |
| Last 8 Heard and detail | Calls heard since the listener started, not from the log files |
| Top line (network) | From what the gateway publishes; `NA` when the gateway is not running |
| Wi-Fi Load and List | **From the Pi's own Wi-Fi settings, not `wifiprofiles.ini`. To be changed (rule 1)** |
| Profiles | **The current settings only, not the saved ones in `profiles.ini`. To be changed (rule 1)** |

## Added on Pi-Star 5

* A screen left on "hold" (stuck on a call page) is freed by the listener.
* The user list is downloaded and kept by the screen support, and a small watcher points the display at it again
  after Pi-Star changes that setting.

## Not done yet on Pi-Star 5

The log shows each of these as `ignored:` if the screen asks for it. Names are from the current screen file.

* Wi-Fi: `savewifiprofile`, `savewifipri`, `savewifistr`, `setwifi`, `setwifi2`, `resetpw`
* Profiles: `activateprofile`, `saveprofile`, `getprofile`, `getprofilelist`, `getprofileaddresses`
* Settings: `setsystem`, `setnextion`, `setallhang`, `setrxoffset`, `setGWNets`, `setmasterdmr`, `setmodecolor`,
  `SaveButton_mmdvm`, `updatepiconfig`
* Cross modes: `getdmr2xxx`, `getysf2dmr`, `getysf2nxdn`, `getysf2p25`, `setdmr2nxdn`, `setdmr2ysf`, `setysf2dmr`,
  `setysf2nxdn`, `setysf2p25`
* Other: `checkfortft`, `gitcopy`, `update`, `updatend`, `nxupdate`, `npsdone`, `web`, `netpps`, `getpower`,
  `getber`, `getcur`, `getm17`, `getmodehang`, `getdstarref`, `getTGIFconn`, `getlastcolor`, `getstripped`,
  `getuserinfo`

## Still to check

Apply Mode has been compared with its script line by line. The other entries come from how the listener was built
and have not all been compared again with the current scripts.
