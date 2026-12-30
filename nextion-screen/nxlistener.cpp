/*
 * nxlistener: answers the TGIF Nextion screen's requests on Pi-Star OS (Beta) from MQTT.
 *
 * The screen's button presses and page changes arrive on display/nextion-out as the old Pi-Star 4
 * script commands. This program never runs them. It looks the command up in a short table and answers
 * from what the gateway and MMDVM-Host publish (dmr-gateway/network, dmr-gateway/keyup, host/json),
 * by writing to display/nextion-in. Anything not in the table is ignored, and its script name logged, never its
 * arguments: they can hold passwords.
 *
 * Only the script's name is looked up. Screen files differ in the folder they name and carry slips such as a doubled
 * "sudo" or a leading space, so those are accepted, and each unusual form is logged once.
 *
 * The two last-heard pages (getLH8, getLH1), the Colors pages (getallmodecolors, getcolorset with a set number) and the Modes page (getallmodes, getallmodehang; hold seen 2026-12-06) keep the screen on "hold" for as long as they are up, so MMDVM-Display drops
 * every answer sent through it. Those answers are written to the screen's serial port instead.
 *
 * The serial port is open only while something is being written to it. Pi-Star's hardware scan, which also runs on the
 * first start after an update, skips a port another program holds, and then switches the display program off.
 *
 * It sends the screen nothing unprompted on a timer: a click on S0 lands on whatever page is showing. An older screen
 * file may then send restartMMDVM.sh from its main page, which restarts nothing here.
 *
 * It also frees a stuck screen. While the idle page loads, the screen asks MMDVM-Display to hold its updates and
 * resumes them within 2 s. If a new call changes the page in between, the screen never resumes and MMDVM-Display
 * drops everything from then on. When that is seen (MMDVM-Display logs the hold on display/log), this program writes to the
 * screen's serial port an instruction that makes the screen send the resume itself. Nothing sent over MQTT can do it:
 * MMDVM-Display drops that too while held. After a resume with the host idle it loads the main page again, but not a
 * second time within 30 s unless a call has come in between: a reload judged stuck would otherwise reload for ever.
 *
 * The screen's "Release TG" buttons: it asks TGIF's web service to move the hotspot to talkgroup 4000, the request the
 * Pi-Star 4 script sent. Only the timeslot is taken from the screen, and only if it is 0 or 1.
 *
 * Page colors: getcolorset and getallmodecolors are answered from TGIF's ColorThemes.ini, read at each request.
 * The Colors 2 save buttons (setmodeset, setmodesplit, setcolorset) change values on existing lines of that file.
 * Without the file the answers are empty and the screen keeps its own colors.
 *
 * The Modes page: getallmodes (Enable of 7 modes) and getallmodehang (ModeHang of 12 sections) are answered from MMDVM-Host.ini
 * (-H), read at each request. Apply Mode (setallmode) sends six values (DMR, D-Star, YSF, P25, NXDN, M17: 1, 0, or
 * blank for a button with no value; once the page has been filled in, all of them are
 * sent). The first five are handed to nxapply.sh (-X), which changes them through the
 * dashboard and logs the outcome; this Pi-Star has no M17 mode.
 *
 * The Auxiliary Menu pages (2026-12-06): getgate (DMRGateway page), getsystem and getversions (System Parameters),
 * getnextion (Nextion Parameters), getpiprofile (Profiles) and getinfo (OS / Pi-Star Info) are answered from the host,
 * gateway and display settings (-H, -G, -D), the programs' own -v output (-B) and the OS files (-O, -P, -C, -M). They hold
 * the display program off too, so they are written to the screen's port. Answers are logged with any password as xxxx.
 *
 * The Flash page: gitcopy.sh is run through nxgitcopy.sh (-Z), in the background, and its last line shown when it ends.
 * checkfortft.sh is answered from the screen package's folder (-I), after a download that is still running.
 * Its Update Scripts button sends a wget of Phil's update.sh, not a script name: nxgitcopy.sh does the same as root.
 *
 * The Flash page's "OK to Flash" button sends the request NextionDriver flashes on (the byte FB, or FB 06): the screen
 * file GIT Copy downloaded is loaded through nxbutton.sh (-J). Its error, now or later (-j), is shown on the page.
 *
 * getflag.sh (the flag on the call pages) is answered from flags.txt in the same folder.
 *
 * The top line (getDMRnetwork) is the network the gateway last published, but only while a process of that name (-g,
 * default DMRGateway) is running: a gateway that has stopped or crashed leaves its retained message behind, so without
 * this the line would keep showing a network. No gateway process gives NA|NA|NA, as a stock gateway does.
 *
 * Usage: nxlistener [-a broker address] [-p broker port] [-t thermal file] [-d DMR ID file] [-H MMDVM-Host.ini] [-c user list with locations] [-w getlhtime delay ms]
 *                   [-s screen serial port] [-u user to run as; it keeps the port's group]
 *                   [-r the hotspot's ID on TGIF] [-A TGIF web service, host:port] [-T color themes file]
 *                   [-g the gateway's process name]
 *
 * GPL v2 or later, like the gateway.
 */
#include <mosquitto.h>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cmath>
#include <cctype>
#include <chrono>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <cstdarg>
#include <fstream>
#include <cstring>
#include <ctime>
#include <dirent.h>
#include <fcntl.h>
#include <grp.h>
#include <mutex>
#include <netdb.h>
#include <pwd.h>
#include <set>
#include <sstream>
#include <signal.h>
#include <string>
#include <strings.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <sys/time.h>
#include <sys/un.h>
#include <vector>
#include <thread>
#include <unistd.h>

using json = nlohmann::json;

static const char* TOPIC_OUT = "display/nextion-out";
static const char* TOPIC_IN  = "display/nextion-in";
// How the screen files known to us name a script. Any other form is accepted too, and logged.
static const char* USUAL[]   = {"sudo /usr/local/etc/Nextion_Support/", "sudo /home/pi-star/TGIFSpot/", " /home/pi-star/Scripts/"};

static std::mutex  g_lock;
static std::string g_network = "NA|NA|NA";   // answer to getDMRnetwork
static std::string g_lastMode;              // of the last transmission, empty until one is seen
static std::string g_lastHeard = "";        // answer to getlhtime, empty until a call ends
static std::string g_lastCall = "na|na|na|Heard|Data|Available|No Last";   // answer to getlhd
// A caller as the last-heard pages show one
struct Heard {
	std::string day, clock, call, name, city, state, country, tg, loss, duration;
	std::string mode = "DMR", last;           // last name: only getLH1 shows it
};
static std::vector<Heard> g_heard;           // last 16 callers, newest first, one entry per callsign
static std::string g_userFile;               // RADIO_ID,CALLSIGN,FIRST_NAME,LAST_NAME,CITY,STATE,COUNTRY
static std::string g_idFile = "/etc/mmdvmhost/DMRIds.dat";
static std::string g_thermal = "/sys/class/thermal/thermal_zone0/temp";
// The weather page: the location as getweather.sh finds it (this file is Pi-Star 5's), and what fetches the forecast
static std::string g_mcpIni = "/etc/pistar-mcp/pistar-mcp.ini";
static std::string g_fetchCmd = "wget -q -T 10 -O-";
// ColorThemes.ini, the first that opens. /home survives Pi-Star updates; /etc is where Pi-Star 4 kept it.
static std::string g_hostIni = "/etc/mmdvmhost/MMDVM-Host.ini";   // where the Pi-Star 5 Beta keeps the mode settings (Pi-Star 4: /etc/mmdvmhost)
static std::string g_gatewayIni = "/etc/dmrclients/DMRGateway.ini";
static std::string g_gatewayName = "DMRGateway";   // -g: the process whose absence turns the top line to NA|NA|NA
static std::string g_displayIni = "/etc/mmdvmhost/MMDVM-Display.ini";
static std::string g_binDir = "/usr/bin";                       // MMDVM-Host, DMRGateway and MMDVM-Display, asked for their versions
static std::string g_osRelease = "/etc/os-release";
static std::string g_piRelease = "/etc/pistar-os-release";
static std::string g_cpuInfo = "/proc/cpuinfo";
static std::string g_memInfo = "/proc/meminfo";
// Starting a scan needs root: the installer lets this program's user run the first command (sudoers); without that rule the
// second, which only reads the scan the Pi already made, lists the connected network.
// The saved Wi-Fi profiles the screen shows and saves, TGIF's file at its Pi-Star 4 place
static std::string g_profiles = "/home/pi-star/TGIFSpot/profiles/wifiprofiles.ini";
static std::string g_scanCmd = "sudo -n /usr/sbin/iwlist wlan0 scanning";
static std::string g_applyCmd = "sudo -n /home/nextion-screen/nxapply.sh";
static std::string g_wifiCmd = "sudo -n /home/nextion-screen/nxwifi.sh";
// The Flash page: GIT Copy runs Phil's gitcopy.sh through a root helper, and checkfortft looks in the folder it fills
static std::string g_gitCmd = "sudo -n /home/nextion-screen/nxgitcopy.sh";
static std::string g_spotDir = "/home/pi-star/TGIFSpot";
static std::string g_flashCmd = "sudo -n /home/nextion-screen/nxbutton.sh";
static std::string g_flashResult = "/run/nxflash.result";     // where a load that failed leaves its reason
static std::string g_scanFallback = "/usr/sbin/iwlist wlan0 scanning";
static int g_scanRetryMs = 4000;     // a scan takes a few seconds: the first read after it starts may hold only the connected network
static std::vector<std::string> g_themes = {"/home/pi-star/TGIFSpot/ColorThemes.ini", "/etc/ColorThemes.ini"};
static mosquitto*  g_mosq = nullptr;
static std::string g_tgifId;                       // the hotspot's ID on TGIF, empty: no TGIF network
static std::string g_tgifServer = "tgif.network:5040";
static std::atomic<bool> g_run(true);
// True while the host is in a mode with a page of its own (a call, a POCSAG message).
static std::atomic<bool> g_callPage(false);

// Just before getlhtime the screen holds its updates (0x2A 0xFC 0x01) and releases them about 0.5 s later;
// MMDVM-Display silently drops what arrives in between. That answer waits here until the main loop sends it.
struct Later {
	std::chrono::steady_clock::time_point due;
	std::string                           field;    // resultNN.txt="..."
};
static std::mutex         g_laterLock;
static std::vector<Later> g_later;
static int                g_holdMs = 1000;

// Watching for a screen stuck on "hold" (see the top of this file). All of it under g_recLock.
typedef std::chrono::steady_clock Clock;
static const std::chrono::milliseconds HOLD_WITHIN(3000);     // the idle page holds about 1.1 s after it appears
static const std::chrono::milliseconds ASK_WITHIN(1000);      // and asks for getlhtime straight after
static const std::chrono::milliseconds STUCK_AFTER(3000);     // recorded resumes: 0.5 to 1.7 s after the hold
static const std::chrono::milliseconds ANSWER_WITHIN(2000);
static const std::chrono::milliseconds PAGE_AFTER(1000);
static const std::chrono::milliseconds REFILL_AFTER(3000);    // the page's own hold and resume are over by then
static const std::chrono::seconds      RELOAD_ONCE(30);       // no second page load by us within this, without a call
static const std::chrono::milliseconds IDLE_GRACE(4000);      // the main page asks for its fields within about a second of the host going idle

enum class Step { NONE, ANSWER, PAGE, REFILL };               // the next thing a recovery waits for

static std::mutex        g_recLock;
static std::string       g_screen;                            // the screen's serial port, empty: nothing is written to it
static Clock::time_point g_armed;                             // a hold before this belongs to a page that has just loaded
static Clock::time_point g_held;                              // when that hold came
static Clock::time_point g_lastHold;                          // the latest hold or resume, watched or not
static bool              g_holding = false, g_asked = false;
static Step              g_step = Step::NONE;
static Clock::time_point g_stepDue;
static Clock::time_point g_reloaded;                          // when a recovery last loaded the main page,
static unsigned int      g_reloadMode = ~0U;                  // and the mode count then: ~0 before the first
// The page the screen loaded last, as its own requests show: a call page asks getcolorset <set> <PAGE>, the main page does the
// same with MMDVM and asks for the last-heard time and the network, anything else comes from a page of the screen's own.
// "" while unknown, then "MMDVM", "OWN" or the call page's name (DMR, YSF, ...).
static std::string       g_page;
static Clock::time_point g_idleSince;                         // the host went idle then and the screen has not been checked; none otherwise
static unsigned int      g_modeCount = 0, g_stepMode = 0;     // changes between idle and not, to notice a new call

static void say(const char* fmt, ...) __attribute__((format(printf, 1, 2)));
static void say(const char* fmt, ...)
{
	char when[16], body[400], line[440];
	time_t t = ::time(nullptr);
	::strftime(when, sizeof(when), "%H:%M:%S", ::localtime(&t));
	va_list ap;
	va_start(ap, fmt);
	::vsnprintf(body, sizeof(body), fmt, ap);
	va_end(ap);
	int n = ::snprintf(line, sizeof(line), "%s %s\n", when, body);
	if (n > 0)
		::fwrite(line, 1, (size_t)n, stdout);    // one write, so lines from two threads do not mix
	::fflush(stdout);
}

static void toScreen(const std::string& text)
{
	::mosquitto_publish(g_mosq, nullptr, TOPIC_IN, (int)text.size(), text.c_str(), 0, false);
}

// Opened for each use and closed again, so that a hardware scan finds the port free. One write per instruction:
// the kernel does not mix it into one of MMDVM-Display's. The speed MMDVM-Display set is left alone.
static void toPort(const char* instruction)
{
	std::string bytes = std::string(instruction) + "\xFF\xFF\xFF";
	int fd = ::open(g_screen.c_str(), O_WRONLY | O_APPEND | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
	if (fd < 0 || ::write(fd, bytes.data(), bytes.size()) != (ssize_t)bytes.size())
		say("cannot write to the screen's port (%s)", ::strerror(errno));
	if (fd >= 0)
		::close(fd);
}

// MMDVM-Display's log says that the screen sent a hold or a resume, not which: they come in pairs
static void screenHoldSeen()
{
	std::lock_guard<std::mutex> lock(g_recLock);
	auto now = Clock::now();
	if (g_step == Step::ANSWER) {                             // the resume we asked for
		say("screen resumed");
		g_step = Step::PAGE;
		g_stepDue = now + PAGE_AFTER;
		g_stepMode = g_modeCount;
		return;                                               // a resume: not one to watch
	}
	g_lastHold = now;
	if (g_holding) {                                          // the page's own resume: all is well
		g_holding = false;
	} else if (now < g_armed) {
		g_holding = true;
		g_asked = false;
		g_held = now;
		g_armed = Clock::time_point();                        // one hold per page load
	}
}

// Only the idle page asks for this right after its hold. Other pages of the screen hold for as long as they are up.
static void screenAskedLastHeardTime()
{
	std::lock_guard<std::mutex> lock(g_recLock);
	auto now = Clock::now();
	// Loaded by hand while a call is on (back from a menu page), no change to idle announced it: the hold just before
	// this request is the one to watch. The page asks between its hold and its resume.
	if (!g_holding && g_step != Step::ANSWER && now - g_lastHold < ASK_WITHIN) {
		g_holding = true;
		g_held = g_lastHold;
		g_armed = Clock::time_point();
	}
	if (g_holding && now - g_held < ASK_WITHIN)
		g_asked = true;
}

static void modeChanged(bool away)
{
	std::lock_guard<std::mutex> lock(g_recLock);
	g_modeCount++;
	if (!away) {
		g_armed = Clock::now() + HOLD_WITHIN;
		g_idleSince = Clock::now();
	} else {
		g_idleSince = Clock::time_point();
	}
}

// Called for every request the screen makes, with the script's name and its arguments.
static void screenPageSeen(const std::string& script, const std::string& args)
{
	if (script == "gettemp" || script == "getuserinfo" || script == "getflag")       // asked from more than one page: says nothing about which
		return;
	std::lock_guard<std::mutex> lock(g_recLock);
	if (script == "getcolorset") {
		size_t a = args.find_first_not_of(' ');
		size_t b = a == std::string::npos ? a : args.find(' ', a);
		size_t c = b == std::string::npos ? b : args.find_first_not_of(' ', b);
		if (c == std::string::npos) {
			g_page = "OWN";                                   // Colors 2 asks with the set alone
			return;
		}
		g_page = args.substr(c, args.find(' ', c) == std::string::npos ? std::string::npos : args.find(' ', c) - c);
	} else if (script == "getlhtime" || script == "getDMRnetwork" || script == "getlhd") {
		g_page = "MMDVM";
	} else {
		g_page = "OWN";
	}
}

static void recover()
{
	std::lock_guard<std::mutex> lock(g_recLock);
	if (g_screen.empty())
		return;
	auto now = Clock::now();
	// The host is idle again but the screen is still on a call page and has not asked for the main page: MMDVM-Display's
	// "back to idle" was dropped because it was held (a page of the screen's own was left during a call, and the next
	// page's hold arrived just after the release, which had drawn the call page). Seen 2026-12-09. One try for each
	// return to idle. The screen's own pages are never touched: they ask for something else, so g_page is "OWN".
	if (g_idleSince != Clock::time_point() && now - g_idleSince >= IDLE_GRACE) {
		g_idleSince = Clock::time_point();
		if (!g_callPage && !g_holding && g_step == Step::NONE && !g_page.empty() && g_page != "MMDVM" && g_page != "OWN") {
			say("screen still on the %s page after the call: asking it to resume", g_page.c_str());
			toPort("printh 2A FC 00 FF FF FF");
			g_step = Step::ANSWER;
			g_stepDue = now + ANSWER_WITHIN;
		}
	}
	if (g_holding && now - g_held >= STUCK_AFTER) {
		g_holding = false;
		if (g_asked) {
			say("screen stuck on hold: asking it to resume");
			toPort("printh 2A FC 00 FF FF FF");
			g_step = Step::ANSWER;
			g_stepDue = now + ANSWER_WITHIN;
		}
	}
	if (g_step == Step::NONE || now < g_stepDue)
		return;
	bool quiet = !g_callPage && g_modeCount == g_stepMode;    // idle, and no call since the last step
	if (g_step == Step::ANSWER) {
		say("screen did not answer");
		g_step = Step::NONE;
	} else if (!quiet) {
		say("a call came: MMDVM-Display draws its page");
		g_step = Step::NONE;
	} else if (g_step == Step::PAGE && g_modeCount == g_reloadMode && now - g_reloaded < RELOAD_ONCE) {
		say("the idle page was loaded a moment ago: not loading it again");
		g_step = Step::NONE;
	} else if (g_step == Step::PAGE) {
		// Resumed with the host idle, MMDVM-Display believes the idle page is already up. Straight to the port: sent through
		// MMDVM-Display, "page" would make it forget the page's fields.
		say("showing the idle page");
		toPort("page MMDVM");
		g_reloaded = now;
		g_reloadMode = g_modeCount;
		g_armed = now + HOLD_WITHIN;                          // this load can be caught by a call as well
		g_step = Step::REFILL;
		g_stepDue = now + REFILL_AFTER;
	} else if (!g_holding) {
		toPort("printh 2A FE FE FF FF FF");                   // the screen asks MMDVM-Display for the page's fields
		say("asked for the idle page's fields");
		g_step = Step::NONE;
	}
}

// "TGIF_Network" -> "TGIF": what the Pi-Star 4 script showed (name up to the first "_", capitals)
static std::string shortName(const std::string& name)
{
	std::string out = name.substr(0, name.find('_'));
	for (char& c : out)
		c = (char)::toupper((unsigned char)c);
	return out;
}

static std::string stateNetwork(const json& j)
{
	const json& n = j.at("network");
	if (!n.value("locked", false) || !n.contains("name"))
		return "NA|NA|NA";
	std::string name = n.at("name").get<std::string>();
	if (n.contains("id"))
		return "DMR " + shortName(name) + " GW:" + std::to_string(n.at("id").get<int>());
	return "DMR " + shortName(name);
}

// Whether a process with this name is running, by the name the kernel shows (15 characters at most). When /proc cannot
// be read as a whole (process 1 is not visible to us), the answer is yes: not being able to look is not the gateway's fault.
static bool processRunning(const std::string& name)
{
	std::ifstream init("/proc/1/comm");
	if (!init.good())
		return true;
	DIR* dir = ::opendir("/proc");
	if (dir == nullptr)
		return true;
	const std::string want = name.substr(0, 15);
	bool found = false;
	while (!found) {
		dirent* e = ::readdir(dir);
		if (e == nullptr)
			break;
		if (e->d_name[0] < '1' || e->d_name[0] > '9')
			continue;
		std::ifstream comm(std::string("/proc/") + e->d_name + "/comm");
		std::string line;
		found = std::getline(comm, line) && line == want;
	}
	::closedir(dir);
	return found;
}

// The top line: what the gateway published, while the gateway is there. Called with g_lock held.
static std::string answerNetwork()
{
	static int alive = -1;                  // what the last answer said, so a change is logged once
	bool now = processRunning(g_gatewayName);
	if ((int)now != alive) {
		say(now ? "gateway: running" : "gateway: not running, the top line shows NA");
		alive = now;
	}
	return now ? g_network : "NA|NA|NA";
}

static std::string answerTemp()
{
	FILE* f = ::fopen(g_thermal.c_str(), "r");
	if (f == nullptr)
		return "";      // gettemp.sh prints an empty line when it cannot read the sensor
	long milli = 0;
	int n = ::fscanf(f, "%ld", &milli);
	::fclose(f);
	if (n != 1)
		return "";
	double c = milli / 1000.0;
	char buf[40];
	::snprintf(buf, sizeof(buf), "%.1fC|%.1fF", c, c * 9.0 / 5.0 + 32.0);   // as gettemp.sh writes it
	return buf;
}

// A DMR call as host/json reports its start, kept until its end arrives
struct Start {
	bool         seen = false;
	unsigned int srcId = 0, dstId = 0;
	std::string  srcInfo, source;
};
static Start g_start[3];

// A D-Star, YSF, P25 or NXDN call as its start reports it, by mode name
struct OtherStart {
	std::string  call, tg;
	unsigned int srcId = 0;
};
static std::map<std::string, OtherStart> g_other;

// DMRIds.dat is "id<TAB>callsign<TAB>first name". Looked up by reading the file when a call ends:
// one call at a time is cheap, and it needs no memory between calls.
static bool lookupId(unsigned int id, std::string& call, std::string& name)
{
	FILE* f = ::fopen(g_idFile.c_str(), "r");
	if (f == nullptr)
		return false;
	char line[256];
	char want[16];
	::snprintf(want, sizeof(want), "%u\t", id);
	size_t n = ::strlen(want);
	bool found = false;
	while (::fgets(line, sizeof(line), f) != nullptr) {
		if (::strncmp(line, want, n) != 0)
			continue;
		std::string rest(line + n);
		while (!rest.empty() && (rest.back() == '\n' || rest.back() == '\r'))
			rest.pop_back();
		size_t tab = rest.find('\t');
		call = rest.substr(0, tab);
		name = tab == std::string::npos ? "" : rest.substr(tab + 1);
		found = true;
		break;
	}
	::fclose(f);
	return found;
}

// The value of "key=" in [section], empty if there is none
static std::string iniValue(FILE* f, const std::string& section, const char* key)
{
	std::string header = "[" + section + "]";
	size_t n = ::strlen(key);
	bool inside = false;
	char line[256];
	::rewind(f);
	while (::fgets(line, sizeof(line), f) != nullptr) {
		const char* p = line + ::strspn(line, " \t");
		if (*p == '[') {
			inside = ::strncmp(p, header.c_str(), header.size()) == 0;
			continue;
		}
		if (!inside || ::strncmp(p, key, n) != 0)
			continue;
		p += n;
		p += ::strspn(p, " \t");
		if (*p != '=')
			continue;
		p++;
		p += ::strspn(p, " \t");
		std::string value(p, ::strcspn(p, "\r\n"));
		while (!value.empty() && (value.back() == ' ' || value.back() == '\t'))
			value.pop_back();
		return value;
	}
	return "";
}

// The pages ColorThemes.ini has a section for, in the order getallmodecolors lists them
static const char* COLOR_PAGES[] = {"MMDVM", "DMR", "YSF", "NXDN", "P25", "D-Star", "M17"};

static FILE* openThemes()
{
	for (const std::string& path : g_themes) {
		FILE* f = ::fopen(path.c_str(), "r");
		if (f != nullptr)
			return f;
	}
	return nullptr;
}

// A theme number, split flag or RGB565 color: anything else is left out of the answer
static std::string number(const std::string& value)
{
	if (value.empty() || value.size() > 5U || value.find_first_not_of("0123456789") != std::string::npos || ::atol(value.c_str()) > 65535L)
		return "";
	return value;
}

// getcolorset.sh <theme> [<page>]: theme|split|NA|CB1|CT1|CB2|CT2, as the Pi-Star 4 script printed it. With a page name
// the theme is the one that page's section names, and the first argument does not count.
static std::string field(const std::string& in);
static std::string tftAnswer();

static std::string colorSet(const std::string& args)
{
	std::vector<std::string> word(1);
	for (char c : args) {
		if (c != ' ')
			word.back() += c;
		else if (!word.back().empty())
			word.emplace_back();
	}
	if (word.front().empty())
		word.erase(word.begin());
	word.resize(2);

	FILE* f = openThemes();
	if (f == nullptr) {                              // the screen keeps its own colors
		for (const char* page : COLOR_PAGES)
			if (word[1] == page)
				return std::string("||") + page + "||||";
		return "||NA||||";
	}

	std::string theme, split;
	std::string name;                                // the page asked about, or the color set's name
	if (word[1].empty()) {
		theme = number(word[0]);
		if (!theme.empty())
			name = field(iniValue(f, "Theme" + theme, "Color"));
	} else
		for (const char* page : COLOR_PAGES)
			if (word[1] == page) {
				theme = number(iniValue(f, page, "Theme"));
				split = number(iniValue(f, page, "Split"));
				name = page;
			}
	std::string out = theme + "|" + split + "|" + (name.empty() ? "NA" : name);
	for (const char* key : {"CB1", "CT1", "CB2", "CT2"})
		out += "|" + (theme.empty() ? "" : number(iniValue(f, "Theme" + theme, key)));
	::fclose(f);
	return out;
}

// getallmodecolors: theme|split for each page. Without the file every field is empty.
static std::string allModeColors()
{
	FILE* f = openThemes();
	std::string out;
	bool first = true;
	for (const char* page : COLOR_PAGES) {
		std::string theme, split;
		if (f != nullptr) {
			theme = number(iniValue(f, page, "Theme"));
			split = number(iniValue(f, page, "Split"));
		}
		out += (first ? "" : "|") + theme + "|" + split;
		first = false;
	}
	if (f != nullptr)
		::fclose(f);
	return out;
}

// getallmodes: Enable of DMR, D-Star, System Fusion, P25, NXDN, POCSAG and M17 from MMDVM-Host.ini, 0 or 1 each, empty for a mode
// the file has no section for (as the Pi-Star 4 script printed it)
static std::string allModes()
{
	FILE* f = ::fopen(g_hostIni.c_str(), "r");
	std::string out;
	bool first = true;
	for (const char* mode : {"DMR", "D-Star", "System Fusion", "P25", "NXDN", "POCSAG", "M17"}) {
		std::string value = f == nullptr ? "" : iniValue(f, mode, "Enable");
		out += (first ? "" : "|") + (value == "0" || value == "1" ? value : "");
		first = false;
	}
	if (f != nullptr)
		::fclose(f);
	return out;
}

// getallmodehang: ModeHang of each mode and its network section, in the order of the Pi-Star 4 script, empty where the file has none
static std::string allModeHang()
{
	FILE* f = ::fopen(g_hostIni.c_str(), "r");
	std::string out;
	bool first = true;
	for (const char* mode : {"D-Star", "D-Star Network", "DMR", "DMR Network", "System Fusion", "System Fusion Network", "P25", "P25 Network",
				 "NXDN", "NXDN Network", "M17", "M17 Network"}) {
		out += (first ? "" : "|") + (f == nullptr ? "" : number(iniValue(f, mode, "ModeHang")));
		first = false;
	}
	if (f != nullptr)
		::fclose(f);
	return out;
}

// The pages of the Auxiliary Menu (2026-12-06): each reads settings and answers one line of fields joined with "|".
// A field the Pi-Star 5 Beta has no setting for is left empty, as the Pi-Star 4 scripts did.

// What may go inside a quoted field: printable ASCII without the quote, backslash or our "|" separator
static std::string field(const std::string& in)
{
	std::string out;
	for (unsigned char c : in)
		if (c >= 0x20U && c < 0x7FU && c != '"' && c != '\\' && c != '|')
			out += (char)c;
	while (!out.empty() && out.back() == ' ')
		out.pop_back();
	return out;
}

// Digits with an optional sign and decimal point: offsets, frequencies, brightness
static std::string numeric(const std::string& in)
{
	if (in.empty() || in.size() > 12U || in.find_first_not_of("0123456789.-") != std::string::npos)
		return "";
	return in;
}

static std::string iniAt(const std::string& path, const std::string& section, const char* key)
{
	FILE* f = ::fopen(path.c_str(), "r");
	if (f == nullptr)
		return "";
	std::string value = iniValue(f, section, key);
	::fclose(f);
	return value;
}

// The text after the separator in line n (1 is the first) of a file, without surrounding spaces and quotes
static std::string fileLine(const std::string& path, unsigned n)
{
	FILE* f = ::fopen(path.c_str(), "r");
	if (f == nullptr)
		return "";
	char line[256];
	std::string out;
	for (unsigned i = 1U; ::fgets(line, sizeof(line), f) != nullptr; i++)
		if (i == n) {
			out.assign(line, ::strcspn(line, "\r\n"));
			break;
		}
	::fclose(f);
	return out;
}

// The first line of a file that starts with prefix, whole
static std::string lineStarting(const std::string& path, const char* prefix)
{
	FILE* f = ::fopen(path.c_str(), "r");
	if (f == nullptr)
		return "";
	char line[256];
	std::string out;
	while (::fgets(line, sizeof(line), f) != nullptr)
		if (::strncmp(line, prefix, ::strlen(prefix)) == 0) {
			out.assign(line, ::strcspn(line, "\r\n"));
			break;
		}
	::fclose(f);
	return out;
}

static std::string afterSeparator(const std::string& line)
{
	size_t at = line.find_first_of(":=");
	std::string v = at == std::string::npos ? "" : line.substr(at + 1);
	size_t first = v.find_first_not_of(" \t\"");
	size_t last = v.find_last_not_of(" \t\"");
	return first == std::string::npos ? "" : v.substr(first, last - first + 1);
}

static std::string withoutSpaces(const std::string& in)
{
	std::string out;
	for (char c : in)
		if (c != ' ' && c != '\t')
			out += c;
	return out;
}

// getgate.sh <0|1|2|3> (DMRGateway page): 0 the host's address and whitelist, 1 which gateway networks are enabled, 2 their
// addresses, 3 their names; each led by 1 if the host talks to a gateway at 127.0.0.1.
static std::string gateAnswer(const std::string& args)
{
	size_t start = args.find_first_not_of(' ');
	if (start == std::string::npos || args.size() < start + 1U || args.find_first_not_of(' ', start + 1U) != std::string::npos)
		return "";
	char which = args[start];
	std::string address = iniAt(g_hostIni, "DMR Network", "Address");
	if (address.empty())
		address = iniAt(g_hostIni, "DMR Network", "GatewayAddress");
	std::string out = address == "127.0.0.1" ? "1" : "0";
	if (which == '0')
		return out + "|" + field(address) + "|" + field(iniAt(g_hostIni, "DMR", "WhiteList"));
	const char* key = which == '1' ? "Enabled" : which == '2' ? "Address" : which == '3' ? "Name" : nullptr;
	if (key == nullptr)
		return "";
	for (int n = 1; n <= 6; n++) {
		std::string value = iniAt(g_gatewayIni, "DMR Network " + std::to_string(n), key);
		out += "|" + (which == '1' ? (value == "0" || value == "1" ? value : "") : field(value));
	}
	return out;
}

// The RX or TX frequency: [Info] in the Pi-Star 4 host file, [Modem] in the Beta's
static std::string frequency(const char* key)
{
	std::string value = numeric(iniAt(g_hostIni, "Info", key));
	return value.empty() ? numeric(iniAt(g_hostIni, "Modem", key)) : value;
}

// getsystem.sh (System Parameters): RX offset, TX offset, RX and TX frequency, DMR ID, callsign, duplex
static std::string systemAnswer()
{
	return numeric(iniAt(g_hostIni, "Modem", "RXOffset")) + "|" + numeric(iniAt(g_hostIni, "Modem", "TXOffset")) + "|" +
	       frequency("RXFrequency") + "|" + frequency("TXFrequency") + "|" +
	       numeric(iniAt(g_hostIni, "General", "Id")) + "|" + field(iniAt(g_hostIni, "General", "Callsign")) + "|" +
	       numeric(iniAt(g_hostIni, "General", "Duplex"));
}

// getpiprofile.sh (Profiles): the current settings as the first profile. The DMR network password is part of it, as on
// Pi-Star 4, so the page can show and correct it (the Beta host file has none: the gateway holds the passwords).
static std::string profileAnswer()
{
	return "0|Current|" + numeric(iniAt(g_hostIni, "Modem", "RXOffset")) + "|" + numeric(iniAt(g_hostIni, "Modem", "TXOffset")) + "|" +
	       frequency("RXFrequency") + "|" + frequency("TXFrequency") + "|" +
	       field(iniAt(g_hostIni, "DMR Network", "Address")) + "|" + field(iniAt(g_hostIni, "DMR", "WhiteList")) + "|" +
	       field(iniAt(g_hostIni, "DMR Network", "Password"));
}

// getnextion.sh (Nextion Parameters): driver log level, wait for LAN, sleep, remove dim, brightness, idle brightness, tag.
// The Beta has no NextionDriver; its brightness settings are in MMDVM-Display.ini.
static std::string nextionAnswer()
{
	std::string out;
	for (const char* key : {"LogLevel", "WaitForLan", "SleepWhenInactive", "RemoveDim"})
		out += numeric(iniAt(g_displayIni, "NextionDriver", key)) + "|";
	return out + numeric(iniAt(g_displayIni, "Nextion", "Brightness")) + "|" + numeric(iniAt(g_displayIni, "Nextion", "IdleBrightness")) + "|";
}

// The first line "<program> -v" prints, such as "MMDVM-Host version 20261028 git #456ecdf"
static std::string versionLine(const std::string& program)
{
	std::string command = g_binDir + "/" + program + " -v 2>/dev/null </dev/null";
	FILE* p = ::popen(command.c_str(), "r");
	if (p == nullptr)
		return "";
	char line[200];
	std::string out;
	if (::fgets(line, sizeof(line), p) != nullptr)
		out.assign(line, ::strcspn(line, "\r\n"));
	::pclose(p);
	return out;
}

static std::string wordOf(const std::string& line, unsigned n)
{
	size_t at = 0;
	for (unsigned i = 1U;; i++) {
		size_t from = line.find_first_not_of(' ', at);
		if (from == std::string::npos)
			return "";
		size_t to = line.find(' ', from);
		if (i == n)
			return line.substr(from, to == std::string::npos ? std::string::npos : to - from);
		if (to == std::string::npos)
			return "";
		at = to;
	}
}

// getversions.sh (System Parameters): host, gateway and display versions; "\r" is the screen's line break. The Beta shows
// MMDVM-Display where Pi-Star 4 showed NextionDriver. They only change with an update, which restarts this program.
static std::string versionsAnswer()
{
	static std::string known;
	if (known.empty()) {
		std::string host = versionLine("MMDVM-Host"), gateway = versionLine("DMRGateway"), display = versionLine("MMDVM-Display");
		known = field(wordOf(host, 3)) + "\\r" + field(wordOf(host, 5)) + "|" + field(wordOf(gateway, 3)) + "\\r" +
			field(wordOf(gateway, 5)) + "|" + field(wordOf(display, 3));
	}
	return known;
}

// getinfo.sh (OS / Pi-Star Info): operating system, Pi-Star version, the Pi's model (else the second line of cpuinfo, as the
// Pi-Star 4 script printed), memory total and available, the Alpine release
static std::string infoAnswer()
{
	std::string cpu = afterSeparator(lineStarting(g_cpuInfo, "Model"));
	if (cpu.empty())
		cpu = afterSeparator(fileLine(g_cpuInfo, 2));
	return field(afterSeparator(fileLine(g_osRelease, 1))) + "|" + field(afterSeparator(lineStarting(g_piRelease, "Version"))) + "|" +
	       field(cpu) + "|" + field(withoutSpaces(fileLine(g_memInfo, 1))) + "|" + field(withoutSpaces(fileLine(g_memInfo, 3))) + "|" +
	       field(withoutSpaces(lineStarting(g_piRelease, "Alpine Version")));
}

// The Wi-Fi page. As on Pi-Star 4, the five profiles saved in wifiprofiles.ini are what Load and List show and Save
// writes. Nothing else changes the file: what is done in the dashboard does not reach it.
struct WifiProfile {
	std::string ssid, password, priority, id;
};

// Without control characters, so that a value stays on its own line
static std::string oneLine(const std::string& in)
{
	std::string out;
	for (unsigned char c : in)
		if (c >= 0x20U && c != 0x7FU)
			out += (char)c;
	return out;
}

static bool readWhole(const std::string& path, std::string& text)
{
	FILE* f = ::fopen(path.c_str(), "r");
	if (f == nullptr)
		return false;
	text.clear();
	char buf[1024];
	size_t n;
	while ((n = ::fread(buf, 1, sizeof(buf), f)) > 0U && text.size() < 65536U)
		text.append(buf, n);
	bool good = ::ferror(f) == 0 && ::feof(f) != 0;
	::fclose(f);
	return good;
}

// Over the old contents and then cut to length: the file keeps its owner and mode, and we need no right to its folder
static bool writeWhole(const std::string& path, const std::string& text)
{
	int fd = ::open(path.c_str(), O_WRONLY | O_CLOEXEC);
	if (fd < 0)
		return false;
	bool good = ::write(fd, text.data(), text.size()) == (ssize_t)text.size() && ::ftruncate(fd, (off_t)text.size()) == 0 && ::fsync(fd) == 0;
	::close(fd);
	return good;
}

typedef std::vector<std::string> Lines;

static Lines splitLines(const std::string& text)
{
	Lines out;
	for (size_t from = 0U; from < text.size();) {
		size_t end = text.find('\n', from);
		if (end == std::string::npos)
			end = text.size();
		out.push_back(text.substr(from, end - from));
		from = end + 1U;
	}
	return out;
}

// The line of [Profile<slot>]'s key, or the number of lines if it has none. header gets the section's line.
static size_t profileLine(const Lines& lines, unsigned slot, const char* key, size_t& header)
{
	std::string section = "[Profile" + std::to_string(slot) + "]";
	header = lines.size();
	bool inside = false;
	for (size_t i = 0U; i < lines.size(); i++) {
		const std::string& l = lines[i];
		if (!l.empty() && l[0] == '[') {
			inside = l.compare(0, section.size(), section) == 0;
			if (inside)
				header = i;
		} else if (inside && l.compare(0, ::strlen(key), key) == 0) {
			size_t at = l.find_first_not_of(' ', ::strlen(key));
			if (at != std::string::npos && l[at] == '=')
				return i;
		}
	}
	return lines.size();
}

static std::string profileValue(const Lines& lines, unsigned slot, const char* key)
{
	size_t header, at = profileLine(lines, slot, key, header);
	if (at == lines.size())
		return "";
	std::string value = lines[at].substr(lines[at].find('=') + 1U);
	size_t from = value.find_first_not_of(' ');
	return from == std::string::npos ? "" : oneLine(value.substr(from));
}

static void setProfileValue(Lines& lines, unsigned slot, const char* key, const std::string& value)
{
	size_t header, at = profileLine(lines, slot, key, header);
	std::string line = std::string(key) + "=" + value;
	if (at < lines.size())
		lines[at] = line;
	else if (header < lines.size())
		lines.insert(lines.begin() + (long)header + 1, line);
	else {
		lines.push_back("[Profile" + std::to_string(slot) + "]");
		lines.push_back(line);
	}
}

static std::mutex g_profilesLock;                      // one reader or writer of the file at a time

static bool writeProfiles(const Lines& lines)
{
	std::string out;
	for (const std::string& l : lines)
		out += l + "\n";
	if (writeWhole(g_profiles, out))
		return true;
	say("cannot write %s (%s): run the screen install again", g_profiles.c_str(), ::strerror(errno));
	return false;
}

// Makes the five empty profiles in a file with nothing in it
static void prepareProfiles()
{
	std::lock_guard<std::mutex> lock(g_profilesLock);
	std::string text;
	if (!readWhole(g_profiles, text) || text.find_first_not_of(" \t\r\n") != std::string::npos)
		return;
	Lines lines;
	for (unsigned n = 0U; n < 5U; n++)
		for (const std::string& l : {"[Profile" + std::to_string(n) + "]", std::string("ssid="), std::string("password="),
					     std::string("priority="), std::string("id_str="), std::string()})
			lines.push_back(l);
	writeProfiles(lines);
}

static std::vector<WifiProfile> savedProfiles()
{
	prepareProfiles();
	std::vector<WifiProfile> out(5U);
	std::string text;
	if (!readWhole(g_profiles, text)) {
		say("cannot read %s (%s), so Load and List show nothing: run the screen install again", g_profiles.c_str(), ::strerror(errno));
		return out;
	}
	Lines lines = splitLines(text);
	for (unsigned n = 0U; n < 5U; n++)
		out[n] = WifiProfile{field(profileValue(lines, n, "ssid")), field(profileValue(lines, n, "password")),
				     field(profileValue(lines, n, "priority")), field(profileValue(lines, n, "id_str"))};
	return out;
}

// A command's arguments as Pi-Star 4's shell splits them: at spaces, with double quotes holding words together. The
// scripts strip any quote left over.
static std::vector<std::string> shellWords(const std::string& args)
{
	std::vector<std::string> words;
	std::string word;
	bool quoted = false, any = false;
	for (char c : args) {
		if (c == '"') {
			quoted = !quoted;
			any = true;
		} else if (c == ' ' && !quoted) {
			if (any)
				words.push_back(word);
			word.clear();
			any = false;
		} else if ((unsigned char)c >= 0x20U && c != 0x7F) {
			word += c;
			any = true;
		}
	}
	if (any)
		words.push_back(word);
	return words;
}

// The Save buttons, as savewifiprofile.sh, savewifipri.sh and savewifistr.sh: they write wifiprofiles.ini and nothing
// else.
static void saveWifi(const std::string& script, const std::string& args)
{
	std::vector<std::string> words = shellWords(args);
	bool one = script == "savewifiprofile";
	if (one) {
		if (words.empty() || words[0].size() != 1U || words[0][0] < '0' || words[0][0] > '4') {
			say("savewifiprofile: nothing saved: no profile number 0 to 4");
			return;
		}
		if (words.size() > 5U) {
			say("savewifiprofile: nothing saved: too many words. A network name or password with a space cannot be sent");
			return;
		}
	} else if (words.size() < 3U) {
		say("%s: nothing saved: fewer than three values", script.c_str());
		return;
	}

	prepareProfiles();
	std::lock_guard<std::mutex> lock(g_profilesLock);
	std::string text;
	if (!readWhole(g_profiles, text)) {
		say("%s: nothing saved: cannot read %s (%s): run the screen install again", script.c_str(), g_profiles.c_str(), ::strerror(errno));
		return;
	}
	Lines lines = splitLines(text);
	words.resize(5U);
	if (one) {
		unsigned n = (unsigned)(words[0][0] - '0');
		// no priority sent, or not digits only (as the script): profile 0 gets 100, then 91, 82, 73, 64
		bool digits = !words[3].empty() && words[3].find_first_not_of("0123456789") == std::string::npos;
		std::string priority = digits ? std::to_string(::atoi(words[3].c_str())) : std::to_string((10U - n) * 10U + n);
		// the fifth value is id_str as sent; a screen that sends four (before the 12-15 tag) leaves it None
		std::string idstr = words[4].empty() ? "None" : words[4];
		setProfileValue(lines, n, "ssid", words[1]);
		setProfileValue(lines, n, "password", words[2]);
		setProfileValue(lines, n, "priority", priority);
		setProfileValue(lines, n, "id_str", idstr);
		if (writeProfiles(lines))
			say("savewifiprofile: saved profile %u = %s|%s|%s|%s", n, field(words[1]).c_str(),
			    words[2].empty() ? "" : "xxxx", priority.c_str(), field(idstr).c_str());
		return;
	}
	const char* key = script == "savewifipri" ? "priority" : "id_str";
	std::string shown;
	for (unsigned n = 0U; n < 5U; n++) {
		setProfileValue(lines, n, key, words[n]);
		shown += (n > 0U ? "|" : "") + field(words[n]);
	}
	if (writeProfiles(lines))
		say("%s: saved %s = %s", script.c_str(), key, shown.c_str());
}

// The one character the screen sends after the script name, else empty
static char oneArgument(const std::string& args)
{
	size_t from = args.find_first_not_of(' ');
	if (from == std::string::npos || args.find_first_not_of(' ', from + 1U) != std::string::npos)
		return 0;
	return args[from];
}

// getwifiprofile.sh n (Load): n|ssid|password|priority|id_str
static std::string wifiProfileAnswer(const std::string& args)
{
	char n = oneArgument(args);
	if (n < '0' || n > '4')
		return "";
	WifiProfile w = savedProfiles()[n - '0'];
	return std::string(1, n) + "|" + w.ssid + "|" + w.password + "|" + w.priority + "|" + w.id;
}

// getallwifi.sh (List): five SSIDs, five priorities, five ID strings
static std::string allWifiAnswer()
{
	std::vector<WifiProfile> all = savedProfiles();
	std::string ssids, priorities, ids;
	for (unsigned n = 0U; n < 5U; n++) {
		const WifiProfile& w = all[n];
		ssids += w.ssid + "|";
		priorities += w.priority + "|";
		ids += w.id + (n < 4U ? "|" : "");
	}
	return ssids + priorities + ids;
}

// The network names a scan lists, strongest signal first, no repeats, none hidden
static std::vector<std::string> scannedNames(const std::string& scan)
{
	std::vector<std::pair<std::string, int>> found;
	std::string command = scan + " 2>/dev/null </dev/null";
	FILE* p = ::popen(command.c_str(), "r");
	if (p != nullptr) {
		char line[300];
		int signal = -1000;
		while (::fgets(line, sizeof(line), p) != nullptr) {
			std::string text(line, ::strcspn(line, "\r\n"));
			size_t level = text.find("Signal level=");
			if (level != std::string::npos)
				signal = ::atoi(text.c_str() + level + 13U);
			size_t at = text.find("ESSID:\"");
			if (at == std::string::npos || text.back() != '"' || text.size() < at + 8U)
				continue;
			std::string raw = text.substr(at + 7U, text.size() - at - 8U), name = field(raw);
			if (name.empty() || raw.find("\\x00") != std::string::npos)
				continue;                      // hidden networks show as \x00 characters
			bool seen = false;
			for (std::pair<std::string, int>& f : found)
				if (f.first == name) {
					seen = true;
					f.second = f.second > signal ? f.second : signal;
				}
			if (!seen)
				found.push_back(std::make_pair(name, signal));
			signal = -1000;
		}
		::pclose(p);
	}
	std::stable_sort(found.begin(), found.end(), [](const std::pair<std::string, int>& x, const std::pair<std::string, int>& y) { return x.second > y.second; });
	std::vector<std::string> names;
	for (const std::pair<std::string, int>& f : found)
		names.push_back(f.first);
	return names;
}

// getwifilist.sh 1|2 (Scan WiFi, Page): nine network names a page, no repeats, none hidden. Page 1 scans; page 2 shows the rest of
// that scan if it is under a minute old. Without the sudoers rule the scan is only the one the Pi already made (see g_scanCmd).
static std::string wifiListAnswer(const std::string& args)
{
	char page = oneArgument(args);
	if (page != '1' && page != '2')
		return "";
	static std::vector<std::string> names;
	static std::chrono::steady_clock::time_point scanned;
	if (page == '1' || std::chrono::steady_clock::now() - scanned > std::chrono::seconds(60)) {
		names = scannedNames(g_scanCmd);
		if (names.empty() && !g_scanFallback.empty())
			names = scannedNames(g_scanFallback);
		if (names.size() < 2U && g_scanRetryMs > 0) {      // the scan the first read started is not finished
			std::this_thread::sleep_for(std::chrono::milliseconds(g_scanRetryMs));
			std::vector<std::string> again = scannedNames(g_scanCmd);
			if (again.size() > names.size())
				names = again;
		}
		scanned = std::chrono::steady_clock::now();
	}
	std::string out;
	unsigned base = page == '1' ? 0U : 9U;
	for (unsigned n = 0U; n < 9U; n++)
		out += (base + n < names.size() ? names[base + n] : "") + (n < 8U ? "|" : "");
	return out;
}

// An answer as the log shows it: all of it but a password, which reads xxxx (an empty one stays empty, so that a
// missing password can be seen). field() takes any "|" out of a value, so the separators can be counted.
static std::string forLog(const std::string& script, std::string value)
{
	size_t from = std::string::npos, to = value.size();
	if (script == "getpiprofile") {                          // the last field
		from = value.rfind('|') + 1U;
	} else if (script == "getwifiprofile") {                 // n|ssid|password|priority|id_str
		from = value.find('|', value.find('|') + 1U) + 1U;
		to = value.find('|', from);
	}
	if (from != std::string::npos && to > from)
		value.replace(from, to - from, "xxxx");
	return value;
}

// The Colors 1 page, which asks in result01, fills its six boxes, MMDVM to D-Star, from the second to the seventh pair
// (seen 2026-12-05), so for it the last pair, M17, which has no box there, goes first. Colors 2 reads the list as it is.
static std::string lastPairFirst(const std::string& list)
{
	size_t at = list.rfind('|');
	at = list.rfind('|', at - 1);
	return list.substr(at + 1) + "|" + list.substr(0, at);
}

// One value to put on an existing "key=" line of [section]
struct Setting {
	std::string section, key, value;
};

// Replaces that line's value and leaves everything else as it is. False if the section has no such line.
static bool setValue(std::string& text, const Setting& s)
{
	std::string header = "[" + s.section + "]";
	bool inside = false;
	for (size_t start = 0; start < text.size();) {
		size_t end = text.find('\n', start);
		if (end == std::string::npos)
			end = text.size();
		std::string line = text.substr(start, end - start);
		size_t p = line.find_first_not_of(" \t");
		if (p != std::string::npos && line[p] == '[')
			inside = line.compare(p, header.size(), header) == 0;
		else if (p != std::string::npos && inside && line.compare(p, s.key.size(), s.key) == 0) {
			size_t eq = line.find_first_not_of(" \t", p + s.key.size());
			if (eq != std::string::npos && line[eq] == '=') {
				size_t from = line.find_first_not_of(" \t", eq + 1);
				if (from == std::string::npos || line[from] == '\r')
					from = eq + 1;
				size_t to = line.find_last_not_of(" \t\r");
				to = to == std::string::npos || to < from ? from : to + 1;
				text.replace(start + from, to - from, s.value);
				return true;
			}
		}
		start = end + 1;
	}
	return false;
}

// Writes the settings into the color file that is there; one is never made. The file is rewritten in place because the
// folder is not ours to write in. The installer gives our group write access to the file.
static void saveColors(const std::string& script, const std::vector<Setting>& settings)
{
	std::lock_guard<std::mutex> lock(g_lock);
	std::string path;
	for (const std::string& p : g_themes)
		if (::access(p.c_str(), F_OK) == 0) {
			path = p;
			break;
		}
	if (path.empty()) {
		say("%s: not saved, there is no color file", script.c_str());
		return;
	}
	int fd = ::open(path.c_str(), O_RDWR | O_CLOEXEC);
	if (fd < 0) {
		say("%s: not saved, cannot write %s (%s)", script.c_str(), path.c_str(), ::strerror(errno));
		return;
	}
	std::string text;
	char buf[4096];
	ssize_t n;
	while ((n = ::read(fd, buf, sizeof(buf))) > 0 && text.size() <= 65536U)
		text.append(buf, (size_t)n);
	if (n != 0) {
		say("%s: not saved, %s could not be read or is too large", script.c_str(), path.c_str());
		::close(fd);
		return;
	}
	std::string changed = text;
	unsigned int missing = 0;
	for (const Setting& s : settings)
		if (!setValue(changed, s))
			missing++;
	bool ok = true;
	if (changed != text)
		ok = ::pwrite(fd, changed.data(), changed.size(), 0) == (ssize_t)changed.size() &&
			::ftruncate(fd, (off_t)changed.size()) == 0 && ::fsync(fd) == 0;
	int error = errno;
	if (::close(fd) != 0 && ok) {
		ok = false;
		error = errno;
	}
	if (!ok)
		say("%s: writing %s failed (%s)", script.c_str(), path.c_str(), ::strerror(error));
	else if (missing > 0U)
		say("%s: %u of %u values have no line in %s and were not saved", script.c_str(), missing, (unsigned int)settings.size(), path.c_str());
	else
		say("%s: %s", script.c_str(), changed != text ? "saved" : "nothing to change");
}

// The Colors 1 mode boxes (setmodecolor <mode> <theme> <split>, recorded 2026-12-15) and the Colors 2 page's save
// buttons, as recorded 2026-12-05:
//   setmodeset <theme> x7, setmodesplit <0|1> x7   (Save Modes; the pages in COLOR_PAGES order)
//   setcolorset <set> <CB1> <CT1> <CB2> <CT2>      (SAVE)
static void saveRequest(const std::string& script, const std::string& args)
{
	std::vector<std::string> word;
	for (size_t at = args.find_first_not_of(' '); at != std::string::npos; at = args.find_first_not_of(' ', at)) {
		size_t end = args.find(' ', at);
		word.push_back(args.substr(at, end == std::string::npos ? end : end - at));
		at = end;
		if (at == std::string::npos)
			break;
	}
	if (script == "setmodecolor") {
		// A mode box on the Colors 1 page, as setmodecolor.sh: <mode> <theme> <split>. A value not sent is written blank,
		// as the script does (two spaces after the mode make the split go missing). The section must be one of the seven.
		bool known = false;
		for (const char* page : COLOR_PAGES)
			known = known || (!word.empty() && word[0] == page);
		bool ok = known && word.size() <= 3U;
		for (size_t i = 1; i < word.size(); i++)
			ok = ok && !number(word[i]).empty();
		if (!ok) {
			say("ignored: setmodecolor (arguments not understood)");
			return;
		}
		word.resize(3U);
		saveColors(script, {Setting{word[0], "Theme", word[1]}, Setting{word[0], "Split", word[2]}});
		return;
	}
	bool set = script == "setcolorset";
	bool ok = word.size() == (set ? 5U : 7U);
	for (const std::string& w : word)
		ok = ok && !number(w).empty() && (script != "setmodesplit" || w == "0" || w == "1");
	if (!ok) {
		say("ignored: %s (arguments not understood)", script.c_str());
		return;
	}
	std::vector<Setting> settings;
	if (set) {
		static const char* KEYS[] = {"CB1", "CT1", "CB2", "CT2"};
		for (size_t i = 0; i < 4U; i++)
			settings.push_back(Setting{"Theme" + word[0], KEYS[i], word[i + 1U]});
	} else {
		for (size_t i = 0; i < 7U; i++)
			settings.push_back(Setting{COLOR_PAGES[i], script == "setmodeset" ? "Theme" : "Split", word[i]});
	}
	saveColors(script, settings);
}

static std::string heardPage(unsigned int page);
static std::string heardDetail(const std::string& call);

// Which answer a command gets; false for anything not in the table
static std::string clean(const std::string& in, size_t most);

// getuserinfo.sh WHO [FIELDS]: the first line of the user list with WHO anywhere in it, as the script's sed does (the
// screen puts commas around a callsign). Anything from "/" or "-" on is cut off. Fields: 1 id, 2 callsign, 3 first
// name, 4 last name, 5 city, 6 state, 7 country, or 34, 567 (the default), 3567.
static std::string userInfo(const std::string& args)
{
	std::istringstream words(args);
	std::string who, fields = "567";
	if (!(words >> who))
		return "";
	words >> fields;
	// the commas the screen puts around a callsign on one page come off first: the script would not find those
	who.erase(0, who.find_first_not_of(','));
	who.erase(who.find_last_not_of(',') + 1U);
	who = who.substr(0, who.find('/'));
	who = who.substr(0, who.find('-'));
	for (char& ch : who)
		ch = (char)::toupper((unsigned char)ch);

	FILE* f = who.empty() || g_userFile.empty() ? nullptr : ::fopen(g_userFile.c_str(), "r");
	if (f == nullptr)
		return "Not Found";
	char line[512];
	bool found = false;
	while (!found && ::fgets(line, sizeof(line), f) != nullptr) {      // only the ID or the callsign column, whole
		const char* comma = ::strchr(line, ',');
		if (comma == nullptr)
			continue;
		found = who.compare(0, std::string::npos, line, (size_t)(comma - line)) == 0;
		const char* call = comma + 1;
		size_t length = ::strcspn(call, ",\r\n");
		if (!found && length == who.size()) {
			found = true;
			for (size_t i = 0; i < length && found; i++)
				found = (char)::toupper((unsigned char)call[i]) == who[i];
		}
	}
	::fclose(f);
	if (!found)
		return "Not Found";

	std::vector<std::string> col(1);
	for (const char* p = line; *p != '\0' && *p != '\r' && *p != '\n'; p++) {
		if (*p == ',')
			col.emplace_back();
		else
			col.back() += *p;
	}
	col.resize(7);
	if (fields != "1" && fields != "2" && fields != "3" && fields != "4" && fields != "5" && fields != "6" &&
			fields != "7" && fields != "34" && fields != "567" && fields != "3567")
		return "";
	std::string out;
	for (size_t i = 0; i < fields.size(); i++) {             // each digit is a column
		if (i > 0)
			out += '|';
		out += clean(col[(size_t)(fields[i] - '1')], 64);
	}
	return out;
}

// getflag.sh CALL: the screen's picture numbers for a callsign, "flag|user picture", from flags.txt in the screen
// package (lines: prefix flag [user picture]). The longest prefix that matches wins, and of two equal lines the later.
static std::string flagFor(const std::string& args)
{
	std::string who;
	for (char ch : args)
		if (ch != ',' && ch != ' ')
			who += (char)::toupper((unsigned char)ch);
	who = who.substr(0, who.find('/'));
	who = who.substr(0, who.find('-'));

	FILE* f = who.empty() ? nullptr : ::fopen((g_spotDir + "/flags.txt").c_str(), "r");
	if (f == nullptr)
		return "Not Found";
	char line[256];
	std::string out = "Not Found";
	size_t longest = 0U;
	while (::fgets(line, sizeof(line), f) != nullptr) {
		if (line[0] == '#')
			continue;
		std::istringstream words(line);
		std::string prefix, flag, picture;
		if (!(words >> prefix >> flag))
			continue;
		words >> picture;
		for (char& ch : prefix)
			ch = (char)::toupper((unsigned char)ch);
		if (prefix.size() >= longest && who.compare(0, prefix.size(), prefix) == 0) {
			longest = prefix.size();
			out = clean(flag, 8) + "|" + clean(picture, 8);
		}
	}
	::fclose(f);
	return out;
}

static bool answerFor(const std::string& script, const std::string& args, std::string& out)
{
	std::lock_guard<std::mutex> lock(g_lock);
	if (script == "gettemp")
		out = answerTemp();
	else if (script == "getDMRnetwork")
		out = answerNetwork();
	else if (script == "getcolorset")
		out = colorSet(args);
	else if (script == "getallmodecolors")
		out = allModeColors();
	else if (script == "getallmodes")
		out = allModes();
	else if (script == "getallmodehang")
		out = allModeHang();
	else if (script == "getgate") {
		out = gateAnswer(args);
		if (out.empty())
			return false;
	} else if (script == "getsystem")
		out = systemAnswer();
	else if (script == "getpiprofile")
		out = profileAnswer();
	else if (script == "getnextion")
		out = nextionAnswer();
	else if (script == "getversions")
		out = versionsAnswer();
	else if (script == "getinfo")
		out = infoAnswer();
	else if (script == "getallwifi")
		out = allWifiAnswer();
	else if (script == "getwifiprofile" || script == "getwifilist") {
		out = script == "getwifilist" ? wifiListAnswer(args) : wifiProfileAnswer(args);
		if (out.empty())
			return false;
	}
	else if (script == "getLH8") {
		unsigned int page = 0;
		if (!args.empty() && args.find_first_not_of(' ') != std::string::npos)
			page = (unsigned int)::atoi(args.c_str());
		if (page > 3U)
			return false;
		out = heardPage(page);
	} else if (script == "getLH1")
		out = heardDetail(args);
	else if (script == "getuserinfo")
		out = userInfo(args);
	else if (script == "getflag")
		out = flagFor(args);
	else if (script == "getlhd")
		out = g_lastCall;
	else if (script == "getlhtime")
		out = g_lastHeard.empty() ? "--:--/0.0|NA" : g_lastHeard;
	else if (script == "checkfortft")
		out = tftAnswer();
	else
		return false;
	return true;
}

// The status line TGIF's web service answers a request with, or why there was none
static std::string httpGet(const std::string& server, const std::string& path)
{
	size_t colon = server.rfind(':');
	std::string host = server.substr(0, colon);
	std::string port = colon == std::string::npos ? "80" : server.substr(colon + 1);

	struct addrinfo hints, *found = nullptr;
	::memset(&hints, 0, sizeof(hints));
	hints.ai_socktype = SOCK_STREAM;
	int rc = ::getaddrinfo(host.c_str(), port.c_str(), &hints, &found);
	if (rc != 0)
		return std::string("cannot look up ") + host + " (" + ::gai_strerror(rc) + ")";

	std::string result = "cannot connect to " + server;
	for (struct addrinfo* a = found; a != nullptr; a = a->ai_next) {
		int fd = ::socket(a->ai_family, a->ai_socktype | SOCK_CLOEXEC, a->ai_protocol);
		if (fd < 0)
			continue;
		struct timeval limit = {5, 0};                 // the send limit covers connect too
		::setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &limit, sizeof(limit));
		::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof(limit));
		if (::connect(fd, a->ai_addr, a->ai_addrlen) != 0) {
			::close(fd);
			continue;
		}
		std::string request = "GET " + path + " HTTP/1.1\r\nHost: " + server +
			"\r\nUser-Agent: nxlistener\r\nAccept: */*\r\nConnection: close\r\n\r\n";
		std::string answer;
		if (::send(fd, request.data(), request.size(), MSG_NOSIGNAL) == (ssize_t)request.size()) {
			char buf[256];
			ssize_t n;
			while (answer.find('\n') == std::string::npos && answer.size() < 200U && (n = ::recv(fd, buf, sizeof(buf), 0)) > 0)
				answer.append(buf, (size_t)n);
		}
		::close(fd);
		result = "no answer from " + server;
		if (answer.compare(0, 5, "HTTP/") == 0) {
			std::string line = answer.substr(0, answer.find_first_of("\r\n"));
			for (char& c : line)
				if (!::isprint((unsigned char)c))
					c = '?';
			result = "TGIF answered " + line.substr(0, 60);
		}
		break;
	}
	::freeaddrinfo(found);
	return result;
}

// "Release TG": args is what followed releasetg.sh, " <timeslot, from 0> 4000" from this screen
static void releaseTalkgroup(const std::string& args)
{
	int slot = -1;
	if (args.empty() || args == " 1" || args == " 1 4000")
		slot = 1;                                      // timeslot 2, what the old script used if none was given
	else if (args == " 0" || args == " 0 4000")
		slot = 0;
	if (slot < 0) {
		say("TG release: arguments not understood, nothing sent");
		return;
	}
	if (g_tgifId.empty()) {
		say("TG release: no TGIF network in the gateway settings, nothing sent");
		return;
	}
	static Clock::time_point last;                         // only the MQTT thread comes here
	auto now = Clock::now();
	if (last != Clock::time_point() && now - last < std::chrono::seconds(3))
		return;                                        // a double press
	last = now;
	say("TG release: asking TGIF to drop the talkgroup on timeslot %d", slot + 1);
	std::string path = "/api/sessions/update/" + g_tgifId + "/" + std::to_string(slot) + "/4000";
	std::string server = g_tgifServer;
	// in its own thread: a slow web service must not hold up the screen
	std::thread([server, path] { say("TG release: %s", httpGet(server, path).c_str()); }).detach();
}

// A screen command taken apart: "sudo /some/folder/<script>.sh [arguments]". The folder is only a label, since no
// script is ever run: any is accepted, as are leading spaces and "sudo" given twice or not at all.
struct Command {
	std::string prefix, script, args;
};

static bool parseCommand(const std::string& command, Command& c)
{
	size_t at = command.find_first_not_of(' ');
	while (at != std::string::npos && command.compare(at, 5, "sudo ") == 0)
		at = command.find_first_not_of(' ', at + 5);
	if (at == std::string::npos || command[at] != '/')
		return false;
	size_t dot = command.find(".sh", at);
	if (dot == std::string::npos || (dot + 3 < command.size() && command[dot + 3] != ' '))
		return false;
	for (size_t i = at; i < dot; i++) {
		char ch = command[i];
		if (!::isalnum((unsigned char)ch) && ch != '/' && ch != '_' && ch != '-' && ch != '.')
			return false;
	}
	size_t slash = command.rfind('/', dot);
	c.prefix = command.substr(0, slash + 1);
	c.script = command.substr(slash + 1, dot - slash - 1);
	c.args = command.substr(dot + 3);
	while (!c.args.empty() && c.args.back() == ' ')
		c.args.pop_back();
	return !c.script.empty();
}

// Logs a command written in a form no known screen file should use, once each: a list of what to correct in the screen
static void noteForm(const Command& c)
{
	for (const char* usual : USUAL) {
		if (c.prefix == usual)
			return;
	}
	static std::set<std::string> seen;                     // only the MQTT thread comes here
	if (seen.size() < 100U && seen.insert(c.prefix + c.script).second)
		say("unusual form accepted: \"%s%s.sh\"", c.prefix.c_str(), c.script.c_str());
}

// A request that looks like a script command but cannot be read (for example "setcolorset.sh6 ..." with no space
// after the name) is dropped, as Pi-Star 4 would fail it too, but said so once in the log, so a typo in the screen
// file shows up. Only the first word is shown, never the arguments, which can hold passwords.
static void noteNotUnderstood(const std::string& text)
{
	size_t at = text.find_first_not_of(' ');
	while (at != std::string::npos && text.compare(at, 5, "sudo ") == 0)
		at = text.find_first_not_of(' ', at + 5);
	if (at == std::string::npos || (text.find(".sh") == std::string::npos && text.compare(0, 5, "sudo ") != 0))
		return;
	size_t end = text.find(' ', at);
	std::string word = text.substr(at, end == std::string::npos ? end : end - at);
	if (word.size() > 80U)
		word.resize(80U);
	for (char& ch : word) {
		if (!::isalnum((unsigned char)ch) && ch != '/' && ch != '_' && ch != '-' && ch != '.')
			ch = '?';
	}
	static std::set<std::string> seen;                     // only the MQTT thread comes here
	if (seen.size() < 100U && seen.insert(word).second)
		say("not understood, ignored: \"%s\" (arguments not shown): correct it in the screen file", word.c_str());
}

// Runs a root helper without waiting: it takes several seconds, and may restart programs or the network. What it
// reads (never a password on a command line) is put in a pipe first. Its one line of outcome goes to our log.
static void startHelper(const std::string& command, const std::string& input, const char* failed)
{
	int fds[2] = {-1, -1};
	if (!input.empty()) {
		if (::pipe(fds) != 0 || ::write(fds[1], input.data(), input.size()) != (ssize_t)input.size()) {
			say("%s", failed);
			return;
		}
		::close(fds[1]);
	}
	::fflush(nullptr);
	pid_t child = ::fork();
	if (child == 0) {
		if (::fork() == 0) {                        // a grandchild: nothing is left to wait for
			::dup2(fds[0] >= 0 ? fds[0] : ::open("/dev/null", O_RDONLY), 0);
			for (int fd = 3; fd < 1024; fd++)
				::close(fd);                        // not the run-once guard or the broker's connection
			::execl("/bin/sh", "sh", "-c", command.c_str(), (char*)nullptr);
		}
		::_exit(0);
	}
	if (fds[0] >= 0)
		::close(fds[0]);
	if (child < 0)
		say("%s", failed);
	else
		::waitpid(child, nullptr, 0);
}

// The values are only "0", "1" and "_", so they are safe in a shell command
static void startApply(const std::string& values)
{
	startHelper(g_applyCmd + " apply" + values +
			" || echo 'setallmode: FAILED: the helper could not be run: run the screen install again'",
		    "", "setallmode: FAILED: cannot start the helper");
}

// The Wi-Fi page's Apply (setwifi.sh, setwifi2.sh) and Reset Lan: see nxwifi.sh
static void startWifi(const std::string& what, const std::string& input)
{
	startHelper(g_wifiCmd + " " + what +
			" || echo 'Wi-Fi " + what + ": FAILED, see above; if there is nothing above, run the screen install again'",
		    input, "Wi-Fi: FAILED: cannot start the helper");
}

static void sendAnswer(const std::string& field);

// The Flash page. As on Pi-Star 4, gitcopy.sh's result line shows when it ends, and the checkfortft.sh that the screen
// sends right behind it is answered after it, not before.
static std::mutex        g_gitLock;
static bool              g_gitRunning = false;
static bool              g_gitLeft = false;        // the main page asked for its fields: the Flash page is gone
static unsigned int      g_tftWaiting = 0;         // checkfortft's reply number, held until the download ends

// As checkfortft.sh: the screen file in TGIFSpot with its date, and the tag gitcopy.sh wrote beside it. "\r" is the screen's new line.
static std::string tftAnswer()
{
	struct stat st;
	if (::stat((g_spotDir + "/NX4832K035.tft").c_str(), &st) != 0 || !S_ISREG(st.st_mode))
		return "No TFT File Available to Flash - Try Again";
	std::string tag = field(fileLine(g_spotDir + "/tag.txt", 1U));
	// the screen's page checks the first 10 characters, the model
	char when[32];
	struct tm local;
	if (::localtime_r(&st.st_mtime, &local) == nullptr || ::strftime(when, sizeof(when), "%Y-%m-%d %H:%M", &local) == 0U)
		::snprintf(when, sizeof(when), "Found!");
	return std::string("NX4832K035.tft ") + when + "\\r Repo Tag: " + (tag.empty() ? std::string("none") : tag);
}

// The Flash page fills "Display Model" only on the refresh after the one that brought checkfortft's answer (tried on the
// screen, 2026-12-19, tag YSF-Screen-Updated). Without the model its GIT Copy buttons refuse, so it is refreshed again.
static void refreshAgain()
{
	std::thread([] {
		std::this_thread::sleep_for(std::chrono::milliseconds(500));
		if (g_screen.empty())
			toScreen("click S0,1");
		else
			toPort("click S0,1");
	}).detach();
}

// The result of a script as the screen shows it: straight to the port when there is one, as for the menu pages
static void showResult(unsigned int number, const std::string& value)
{
	char name[24];
	::snprintf(name, sizeof(name), "result%02u.txt", number);
	std::string reply = std::string(name) + "=\"" + value + "\"";
	if (g_screen.empty()) {
		sendAnswer(reply);
		return;
	}
	toPort(reply.c_str());
	toPort("click S0,1");
}

// The last line a command prints, as a value for a field: its carriage returns become the screen's "\r". Its errors go
// to our log.
static std::string lastLine(const std::string& command)
{
	int fds[2];
	if (::pipe(fds) != 0)
		return "";
	::fflush(nullptr);
	pid_t child = ::fork();
	if (child == 0) {
		::dup2(::open("/dev/null", O_RDONLY), 0);
		::dup2(fds[1], 1);
		for (int fd = 3; fd < 1024; fd++)
			::close(fd);                            // not the run-once guard or the broker's connection
		::execl("/bin/sh", "sh", "-c", command.c_str(), (char*)nullptr);
		::_exit(127);
	}
	::close(fds[1]);
	std::string all;
	char buf[512];
	ssize_t n;
	while (child > 0 && (n = ::read(fds[0], buf, sizeof(buf))) != 0) {
		if (n < 0 && errno != EINTR)
			break;
		if (n > 0)
			all.append(buf, (size_t)n);
		if (all.size() > 8192U)
			all.erase(0, all.size() - 4096U);
	}
	::close(fds[0]);
	if (child > 0)
		::waitpid(child, nullptr, 0);

	while (!all.empty() && (all.back() == '\n' || all.back() == '\r' || all.back() == ' '))
		all.pop_back();
	size_t start = all.rfind('\n');
	std::string out;
	for (size_t i = start == std::string::npos ? 0 : start + 1; i < all.size() && out.size() < 150U; i++) {
		unsigned char c = (unsigned char)all[i];
		if (c == '\r')
			out += "\\r";
		else if (c >= 0x20U && c < 0x7FU && c != '"' && c != '\\')
			out += (char)c;
	}
	return out;
}

static void copyThread(std::string which, unsigned int number)
{
	std::string value = lastLine(g_gitCmd + " " + which);
	if (value.empty())
		value = "ERROR: download did not run. Reinstall screen support";
	bool left;
	unsigned int tft;
	{
		std::lock_guard<std::mutex> lock(g_gitLock);
		left = g_gitLeft;
		tft = g_tftWaiting;
		g_tftWaiting = 0;
		g_gitRunning = false;
	}
	say("gitcopy %s: %s%s", which.c_str(), value.c_str(), left ? " (not shown: the screen left the page)" : "");
	if (left)
		return;
	showResult(number, value);
	if (tft != 0U) {
		std::this_thread::sleep_for(std::chrono::milliseconds(300));    // the page takes the first result first
		std::string found = tftAnswer();
		say("checkfortft -> result%02u.txt = %s", tft, found.c_str());
		showResult(tft, found);
		refreshAgain();
	}
}

// The weather page: getweather.sh of tag 2026-12-20-E done here. Same answer, same choice of units, the location rounded
// to 2 decimals before it is sent to Open-Meteo, and each answer kept 30 minutes (here in memory, not in /tmp).
struct Weather {
	std::string line;
	Clock::time_point at;
};
static std::mutex        g_wxLock;
static Weather           g_wxKept[2];               // C, F
static bool              g_wxRunning = false;
static unsigned int      g_wxNumber = 0;            // where the answer being fetched goes
static std::atomic<unsigned int> g_pageAsks(0);     // requests that mean the screen is on another page

// The value of the first line that starts "key=", any case, without quotes
static std::string keyLine(const std::string& path, const char* key, bool anyCase)
{
	std::ifstream f(path.c_str());
	std::string line;
	size_t length = ::strlen(key);
	while (std::getline(f, line)) {
		if (line.size() <= length || line[length] != '=')
			continue;
		if (anyCase ? ::strncasecmp(line.c_str(), key, length) != 0 : line.compare(0, length, key) != 0)
			continue;
		std::string value;
		for (size_t i = length + 1U; i < line.size(); i++)
			if (line[i] != '"' && line[i] != '\r')
				value += line[i];
		if (!value.empty())
			return value;
	}
	return "";
}

static const char* weatherText(int code)
{
	switch (code) {
		case 0: return "Clear";
		case 1: return "Mainly clear";
		case 2: return "Partly cloudy";
		case 3: return "Overcast";
		case 45: case 48: return "Fog";
		case 56: case 57: return "Freezing drizzle";
		case 61: return "Light rain";
		case 63: return "Rain";
		case 65: return "Heavy rain";
		case 66: case 67: return "Freezing rain";
		case 71: return "Light snow";
		case 73: return "Snow";
		case 75: return "Heavy snow";
		case 77: return "Snow grains";
		case 80: case 81: case 82: return "Showers";
		case 85: case 86: return "Snow showers";
		case 95: return "Thunderstorm";
		case 96: case 99: return "T-storm, hail";
		default: return code >= 51 && code <= 55 ? "Drizzle" : "Unknown";
	}
}

// Open-Meteo's answer as the screen's line, empty if it is not one
static std::string weatherLine(const std::string& text, bool fahrenheit, const std::string& place)
{
	json j = json::parse(text, nullptr, false);
	if (j.is_discarded() || !j.is_object() || !j.contains("current") || !j["current"].is_object())
		return "";
	try {
		const json& c = j["current"];
		auto whole = [&c](const char* key) { return std::to_string(std::lround(c.at(key).get<double>())); };
		static const char* const DIRECTIONS[] = {"N", "NE", "E", "SE", "S", "SW", "W", "NW"};
		int code = c.at("weather_code").get<int>();
		std::string time = c.at("time").get<std::string>();
		time.erase(0, time.find('T') + 1U);
		return whole("temperature_2m") + "|" + (fahrenheit ? "F" : "C") + "|" + weatherText(code) + "|" +
				whole("relative_humidity_2m") + "|" + whole("wind_speed_10m") + "|" + (fahrenheit ? "mph" : "km/h") + "|" +
				DIRECTIONS[(int)((c.at("wind_direction_10m").get<double>() + 22.5) / 45.0) % 8] + "|" +
				whole("apparent_temperature") + "|" + std::to_string(code) + "|" + std::to_string(c.at("is_day").get<int>()) +
				"|" + clean(place, 32) + "|" + clean(time, 8);
	} catch (const std::exception&) {
		return "";
	}
}

static std::string fetch(const std::string& url)
{
	// the URL holds only our own text and two numbers written by us
	std::string command = g_fetchCmd + " '" + url + "' 2>/dev/null </dev/null";
	FILE* p = ::popen(command.c_str(), "r");
	if (p == nullptr)
		return "";
	std::string out;
	char part[512];
	size_t n;
	while ((n = ::fread(part, 1, sizeof(part), p)) > 0U && out.size() < 16384U)
		out.append(part, n);
	::pclose(p);
	return out;
}

static void weatherThread(std::string url, bool fahrenheit, std::string place, unsigned int asks)
{
	std::string line = weatherLine(fetch(url), fahrenheit, place);
	unsigned int number;
	{
		std::lock_guard<std::mutex> lock(g_wxLock);
		Weather& kept = g_wxKept[fahrenheit ? 1 : 0];
		if (!line.empty()) {
			kept.line = line;
			kept.at = Clock::now();
		} else {
			say("getweather: no answer from Open-Meteo");
			line = kept.line.empty() ? "NA|NA|Weather not available" : kept.line;    // offline: the last good one
		}
		number = g_wxNumber;
		g_wxRunning = false;
	}
	if (g_pageAsks != asks || g_callPage) {          // the page was left: its field numbers mean something else now
		say("getweather: the page was left, answer kept for next time");
		return;
	}
	say("getweather -> result%02u.txt = %s", number, line.c_str());
	showResult(number, line);
}

static void startWeather(const std::string& args, unsigned int number)
{
	std::string lat, lon, place;
	for (const std::string& path : {std::string("/etc/mmdvmhost"), g_mcpIni}) {
		if (lat.empty())
			lat = keyLine(path, "latitude", true);
		if (lon.empty())
			lon = keyLine(path, "longitude", true);
		if (place.empty())
			place = keyLine(path, "location", true);
	}
	std::string both = lat + lon;
	if (both.empty() || both.find_first_not_of("0123456789.+-") != std::string::npos ||
			(::atof(lat.c_str()) == 0.0 && ::atof(lon.c_str()) == 0.0)) {
		showResult(number, "NA|NA|No location set");
		say("getweather: no location set");
		return;
	}

	size_t at = args.find_first_not_of(' ');
	std::string unit = at == std::string::npos ? "" : args.substr(at);
	if (unit != "C" && unit != "c" && unit != "F" && unit != "f") {     // by the callsign: US ones get Fahrenheit
		std::string call = keyLine("/etc/mmdvmhost", "Callsign", false);
		if (call.empty())
			call = keyLine(g_hostIni, "Callsign", false);
		char a = call.empty() ? ' ' : (char)::toupper((unsigned char)call[0]);
		char b = call.size() < 2U ? ' ' : (char)::toupper((unsigned char)call[1]);
		unit = a == 'K' || a == 'N' || a == 'W' || (a == 'A' && b >= 'A' && b <= 'L') ? "F" : "C";
	}
	bool fahrenheit = unit == "F" || unit == "f";

	std::string kept;
	{
		std::lock_guard<std::mutex> lock(g_wxLock);
		const Weather& w = g_wxKept[fahrenheit ? 1 : 0];
		if (!w.line.empty() && Clock::now() - w.at < std::chrono::minutes(30))
			kept = w.line;
		else {
			g_wxNumber = number;
			if (g_wxRunning)
				return;                          // one fetch at a time: it answers this request too
			g_wxRunning = true;
		}
	}
	if (!kept.empty()) {
		say("getweather -> result%02u.txt = %s", number, kept.c_str());
		showResult(number, kept);
		return;
	}
	char position[80];
	::snprintf(position, sizeof(position), "latitude=%.2f&longitude=%.2f", ::atof(lat.c_str()), ::atof(lon.c_str()));
	std::string url = std::string("https://api.open-meteo.com/v1/forecast?") + position +
			"&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m,"
			"wind_direction_10m,is_day&timezone=auto" +
			(fahrenheit ? "&temperature_unit=fahrenheit&wind_speed_unit=mph" : "&wind_speed_unit=kmh");
	std::thread(weatherThread, url, fahrenheit, place, g_pageAsks.load()).detach();
}

static void runCopy(const std::string& which, unsigned int number);

static void startCopy(const std::string& args, unsigned int number)
{
	size_t at = args.find_first_not_of(' ');
	std::string which = at == std::string::npos ? "" : args.substr(at);
	// Phil's note of 2026-12-19: Upgrade, its older names, and Original
	static const char* const KNOWN[] = {"NX4832K035 Upgrade", "NX4832K035 Beta", "NX4832K035-Beta", "NX4832K035-PS45",
			"NX4832K035-Original"};
	if (std::find(std::begin(KNOWN), std::end(KNOWN), which) == std::end(KNOWN)) {
		say("ignored: gitcopy (arguments not understood)");
		showResult(number, "ERROR: not a download this knows");
		return;
	}
	runCopy(which, number);
}

// One download at a time: GIT Copy and Update Scripts both change what is in /home/pi-star
static void runCopy(const std::string& which, unsigned int number)
{
	{
		std::lock_guard<std::mutex> lock(g_gitLock);
		g_gitLeft = false;
		if (g_gitRunning) {
			say("gitcopy %s: a download is already running", which.c_str());
			return;
		}
		g_gitRunning = true;
		g_tftWaiting = 0;
	}
	say("gitcopy %s: started", which.c_str());
	std::thread(copyThread, which, number).detach();
}

// True if the answer has to wait for a download that is running
static bool checkWaits(unsigned int number)
{
	std::lock_guard<std::mutex> lock(g_gitLock);
	if (!g_gitRunning)
		return false;
	g_gitLeft = false;
	g_tftWaiting = number;
	return true;
}

static void mainPageSeen()
{
	std::lock_guard<std::mutex> lock(g_gitLock);
	g_gitLeft = g_gitRunning;
}

// setallmode, then six values with one space before each, blank for a button not touched; trailing blanks are gone
static void applyModes(const std::string& args)
{
	std::vector<std::string> value;
	for (size_t at = 0; at < args.size() && args[at] == ' ';) {
		size_t next = args.find(' ', at + 1U);
		value.push_back(args.substr(at + 1U, next == std::string::npos ? next : next - at - 1U));
		at = next;
	}
	bool fine = value.size() <= 6U;
	for (const std::string& v : value)
		fine = fine && (v.empty() || v == "0" || v == "1");
	if (!fine) {
		say("ignored: setallmode (arguments not understood)");
		return;
	}
	value.resize(6U);
	if (!value[5].empty())
		say("setallmode: M17 is not a mode on this Pi-Star, left out");
	std::string values;
	bool any = false;
	for (size_t i = 0; i < 5U; i++) {
		values += " " + (value[i].empty() ? std::string("_") : value[i]);
		any = any || !value[i].empty();
	}
	if (!any) {
		say("setallmode: no mode button was touched: nothing to change");
		return;
	}
	say("setallmode:%s (DMR D-Star YSF P25 NXDN, _ = untouched): applying", values.c_str());
	startApply(values);
}

static void flashButton();

// Buttons that want no reply: 0xF1 or 0xF0 and then the command, with no reply number. True if it was one of ours.
static bool onButton(const std::string& command)
{
	// Reset Lan is not a script: "sudo sudo wpa_cli -i wlan0 reconfigure"
	std::string plain = command;
	while (plain.compare(0, 5, "sudo ") == 0)
		plain.erase(0, 5);
	while (!plain.empty() && plain.back() == ' ')
		plain.pop_back();
	if (plain == "wpa_cli -i wlan0 reconfigure") {
		say("Reset Lan");
		startWifi("reset", "");
		return true;
	}
	Command c;
	if (!parseCommand(command, c))
		return false;
	if (c.script == "setwifi") {                              // one network: the name and password on the page
		noteForm(c);
		std::vector<std::string> words = shellWords(c.args);
		words.resize(2U);
		say("setwifi: one network, %s, password %s", words[0].empty() ? "(blank: the Pi's name)" : field(words[0]).c_str(),
		    words[1].empty() ? "(blank: raspberry)" : "xxxx");
		startWifi("single", words[0] + "\n" + words[1] + "\n");
		return true;
	}
	if (c.script == "setwifi2") {
		noteForm(c);
		startWifi("multi", "");
		return true;
	}
	if (c.script == "releasetg") {
		noteForm(c);
		releaseTalkgroup(c.args);
		return true;
	}
	// the screen only raises this from the idle page: we missed the return to idle
	if (c.script == "restartMMDVM" && c.args.empty()) {
		noteForm(c);
		g_callPage = false;
		return true;
	}
	if (c.script == "savewifiprofile" || c.script == "savewifipri" || c.script == "savewifistr") {
		noteForm(c);
		saveWifi(c.script, c.args);
		return true;
	}
	// OK to Flash from screen tag 2026-12-22-F on; older screen files send the byte FB instead (onRequest)
	if (c.script == "flash5" && c.args.empty()) {
		flashButton();
		return true;
	}
	if (c.script == "setallmode") {
		noteForm(c);
		applyModes(c.args);
		return true;
	}
	if (c.script == "setcolorset" || c.script == "setmodeset" || c.script == "setmodesplit" || c.script == "setmodecolor") {
		noteForm(c);
		saveRequest(c.script, c.args);
		return true;
	}
	return false;
}

// payload: 0xF1, the reply number, then the command
static void sendAnswer(const std::string& field)
{
	toScreen(field);
	toScreen("status.val=25");
	toScreen("click S0,1");
}

static void sendDue()
{
	std::vector<std::string> due;
	{
		std::lock_guard<std::mutex> lock(g_laterLock);
		auto now = std::chrono::steady_clock::now();
		for (size_t i = 0; i < g_later.size();) {
			if (g_later[i].due > now) {
				i++;
				continue;
			}
			due.push_back(g_later[i].field);
			g_later.erase(g_later.begin() + (long)i);
		}
	}
	for (const std::string& field : due)
		sendAnswer(field);
}

static std::atomic<bool> g_flashStarting(false);

static void flashThread()
{
	std::string value = lastLine(g_flashCmd);
	if (value.empty())
		value = "ERROR: load did not start. Run Update";
	say("flash button: %s", value.c_str());
	if (value != "started")
		showResult(2U, value);                 // the field checkfortft's answer is in
	g_flashStarting = false;
}

static void flashButton()
{
	{
		std::lock_guard<std::mutex> lock(g_gitLock);
		if (g_gitRunning) {
			say("flash button: a download is still running");
			showResult(2U, "ERROR: download still running. Try again");
			return;
		}
	}
	if (g_flashStarting.exchange(true))
		return;
	std::thread(flashThread).detach();
}

// The reason a load started from the button failed, shown once: a file written within the last 2 minutes
static void flashResultSeen()
{
	static time_t shown = 0;
	static unsigned int ticks = 0;
	if (ticks++ % 20U != 0U)                       // every 2 s
		return;
	struct stat st;
	if (::stat(g_flashResult.c_str(), &st) != 0 || st.st_mtime == shown || ::time(nullptr) - st.st_mtime > 120)
		return;
	std::string why = field(fileLine(g_flashResult, 1U));
	if (why.empty())
		return;
	shown = st.st_mtime;
	say("flash button: %s", why.c_str());
	showResult(2U, why);
}

static void onRequest(const unsigned char* data, int len)
{
	if ((len == 1 && data[0] == 0xFB) || (len == 2 && data[0] == 0xFB && data[1] == 0x06)) {
		flashButton();
		return;
	}
	if (len < 3 || (data[0] != 0xF1 && data[0] != 0xF0))
		return;
	std::string button((const char*)data + 1, (size_t)len - 1);
	if (onButton(button))
		return;
	Command unwanted;                   // a script that wants no reply and that we do nothing for: say so
	if (parseCommand(button, unwanted)) {
		say("ignored: %s (no answer expected)", unwanted.script.c_str());
		return;
	}
	if (data[0] != 0xF1)
		return;

	unsigned int number = data[1];
	Command parsed;
	if (number < 1 || number > 31)
		return;
	std::string text((const char*)data + 2, (size_t)len - 2);
	// Update Scripts: matched on what it fetches, as the wording differs between screen file and notes. Nothing from
	// the screen is run.
	if (text.find("wget ") != std::string::npos && text.find("TGIF-Network/Scripts/") != std::string::npos &&
			text.find("/update.sh") != std::string::npos) {
		g_pageAsks++;
		runCopy("Scripts", number);
		return;
	}
	if (!parseCommand(text, parsed)) {
		noteNotUnderstood(text);
		return;
	}
	const std::string& script = parsed.script;
	const std::string& args = parsed.args;
	for (char c : args) {               // nothing but plain words may follow the script name
		// a callsign asked about may carry a suffix: "N0CALL/P". It is only compared, never used as a path
		if (!::isalnum((unsigned char)c) && c != ' ' && c != '_' && c != '-' && !(c == '/' && script == "getLH1") &&
				!((c == '/' || c == ',') && (script == "getuserinfo" || script == "getflag"))) {
			say("ignored: %s (arguments not understood)", script.c_str());
			return;
		}
	}

	screenPageSeen(script, args);
	noteForm(parsed);
	if (script == "getlhtime" || script == "getDMRnetwork" || script == "getlhd")
		mainPageSeen();
	if (script != "gettemp" && script != "getuserinfo" && script != "getflag" && script != "getweather")
		g_pageAsks++;
	if (script == "getweather") {
		startWeather(args, number);
		return;
	}
	if (script == "getDMRnetwork") {
		std::string mode;
		{
			std::lock_guard<std::mutex> lock(g_lock);
			mode = g_lastMode;
		}
		if (!mode.empty() && mode != "DMR") {        // the script prints nothing: the mode's page has set the line
			say("getDMRnetwork: the last call was %s, nothing sent", mode.c_str());
			return;
		}
	}
	if (script == "gitcopy") {
		startCopy(args, number);
		return;
	}
	if (script == "checkfortft" && checkWaits(number))
		return;
	std::string value;
	if (!answerFor(script, args, value)) {
		say("ignored: %s", script.c_str());
		return;
	}

	// getcolorset with a set number alone is the Colors 2 page asking; with a page name, that page
	size_t word = args.find_first_not_of(' ');
	bool oneColorSet = script == "getcolorset" && word != std::string::npos && args.find(' ', word) == std::string::npos;

	if (script == "getallmodecolors" && number == 1U)
		value = lastPairFirst(value);

	char field[24];
	::snprintf(field, sizeof(field), "result%02u.txt", number);
	if (script == "getlhtime")
		screenAskedLastHeardTime();
	bool menuPage = script == "getgate" || script == "getsystem" || script == "getpiprofile" || script == "getnextion" ||
			script == "getversions" || script == "getinfo" || script == "getallwifi" || script == "getwifiprofile" || script == "getwifilist" || script == "checkfortft";
	say("%s%s -> %s = %s", script.c_str(), args.c_str(), field, forLog(script, value).c_str());
	std::string reply = std::string(field) + "=\"" + value + "\"";
	if (script == "getlhtime" && g_holdMs > 0) {
		std::lock_guard<std::mutex> lock(g_laterLock);
		g_later.push_back(Later{std::chrono::steady_clock::now() + std::chrono::milliseconds(g_holdMs), reply});
		return;
	}
	if ((script == "getLH8" || script == "getLH1" || script == "getallmodecolors" || script == "getallmodes" || script == "getallmodehang" || menuPage || oneColorSet) && !g_screen.empty()) {
		toPort(reply.c_str());                  // the page holds MMDVM-Display off: see the top of this file
		toPort("click S0,1");
		if (script == "checkfortft")
			refreshAgain();
		return;
	}
	sendAnswer(reply);
	// The screen does not copy the answer up over a line another mode's page wrote (seen after a D-Star call, tag
	// 2026-12-20-E), so the network is written to the top line as well. Not NA: that is left to the screen.
	if (script == "getDMRnetwork" && value != "NA|NA|NA")
		toScreen("MMDVM.t105.txt=\"" + value + "\"");
	if (script == "checkfortft")
		refreshAgain();
}

// What may go inside a quoted field written to the screen: printable ASCII without the quote or our "|" separator.
// Names and places come from a downloaded list and from the network.
static std::string clean(const std::string& in, size_t most)
{
	std::string out;
	for (unsigned char c : in) {
		if (c == '"' || c == '|' || c == '\\' || c < 0x20U || c == 0x7FU || (c & 0xC0U) == 0x80U)
			continue;                              // the later bytes of a UTF-8 character too
		out += c < 0x80U ? (char)c : '?';
		if (out.size() >= most)
			break;
	}
	while (!out.empty() && out.back() == ' ')
		out.pop_back();
	size_t first = out.find_first_not_of(' ');
	return first == std::string::npos ? "" : out.substr(first);
}

struct User {
	std::string call, name, city, state, country, last;
};

// Finds a caller in the user list by ID, or by callsign if the ID is 0. Read from the file each time, as lookupId does.
static bool lookupUser(unsigned int id, const std::string& call, User& u)
{
	if (g_userFile.empty())
		return false;
	FILE* f = ::fopen(g_userFile.c_str(), "r");
	if (f == nullptr)
		return false;
	std::string want = id != 0U ? std::to_string(id) + "," : "," + call + ",";
	char line[512];
	bool found = false;
	while (!found && ::fgets(line, sizeof(line), f) != nullptr) {
		if (id != 0U) {
			if (::strncmp(line, want.c_str(), want.size()) != 0)
				continue;
		} else {
			const char* comma = ::strchr(line, ',');
			if (comma == nullptr || ::strncmp(comma, want.c_str(), want.size()) != 0)
				continue;
		}
		std::vector<std::string> col(1);
		for (const char* p = line; *p != '\0' && *p != '\r' && *p != '\n'; p++) {
			if (*p == ',')
				col.emplace_back();
			else
				col.back() += *p;
		}
		col.resize(7);
		u.call    = clean(col[1], 12);
		u.name    = clean(col[2], 16);
		u.last    = clean(col[3], 20);
		u.city    = clean(col[4], 24);
		u.state   = clean(col[5], 20);
		u.country = clean(col[6], 16);
		found = true;
	}
	::fclose(f);
	return found;
}

static std::string place(const std::string& city, const std::string& state, const std::string& country)
{
	std::string out;
	for (const std::string* part : {&city, &state, &country}) {
		if (part->empty())
			continue;
		if (!out.empty())
			out += ", ";
		out += *part;
	}
	return out.empty() ? "N/A" : out;
}

static Heard resolveCall(const Start& st)
{
	Heard h;
	std::string dbCall, dbName;
	bool known = lookupId(st.srcId, dbCall, dbName);
	User u;
	bool listed = st.srcId != 0U && lookupUser(st.srcId, "", u);
	h.call = clean(st.srcInfo, 12);
	bool plain = !h.call.empty() && h.call.find_first_not_of("0123456789") == std::string::npos;
	if (h.call.empty() || plain) {
		if (known)
			h.call = clean(dbCall, 12);
		else if (listed && !u.call.empty())
			h.call = u.call;
		else
			h.call = std::to_string(st.srcId);
	}
	h.name = known ? clean(dbName, 16) : "";
	if (listed) {
		if (h.name.empty())
			h.name = u.name;
		h.last = u.last;
		h.city = u.city;
		h.state = u.state;
		h.country = u.country;
	}
	return h;
}

// The same for the other modes, which name the caller by callsign. P25 users have DMR IDs; NXDN IDs are their own.
static Heard resolveOther(const std::string& mode, const OtherStart& st)
{
	Heard h;
	h.mode = mode;
	h.call = st.call;
	h.tg = st.tg;
	User u;
	bool listed = !h.call.empty() && lookupUser(0U, h.call.substr(0, h.call.find('/')), u);
	if (!listed && mode == "P25" && st.srcId != 0U) {
		listed = lookupUser(st.srcId, "", u);
		if (listed && !u.call.empty())
			h.call = u.call;
	}
	if (h.call.empty())
		h.call = std::to_string(st.srcId);
	if (listed) {
		h.name = u.name;
		h.last = u.last;
		h.city = u.city;
		h.state = u.state;
		h.country = u.country;
	}
	return h;
}

// Fills in when and how the call ended. Local time for both the date and the time.
static void endCall(Heard& h, const json& end)
{
	char day[16], clock[16];
	time_t t = ::time(nullptr);
	::strftime(day, sizeof(day), "%Y-%m-%d", ::localtime(&t));
	::strftime(clock, sizeof(clock), "%H:%M:%S", ::localtime(&t));
	h.day = day;
	h.clock = clock;

	char text[16] = "N/A";
	if (end.contains("loss") && end["loss"].is_number())
		::snprintf(text, sizeof(text), "%.0f%%", end["loss"].get<double>());
	h.loss = text;
	::snprintf(text, sizeof(text), "%.1f", end.value("duration", 0.0));
	h.duration = text;
}

// date|time|mode|call|name|city, state, country|talkgroup|packet loss, the start of both the Pi-Star 4 layouts
static std::string callText(const Heard& h)
{
	return h.day + "|" + h.clock.substr(0, 5) + "|" + h.mode + "|" + h.call + "|" + h.name + "|" + place(h.city, h.state, h.country) +
		"|" + h.tg + "|" + h.loss;
}

// getlhd.sh ends with the bit error rate
static std::string lastCallText(const Heard& h, const json& end)
{
	char ber[16] = "N/A";
	if (end.contains("ber") && end["ber"].is_number())
		::snprintf(ber, sizeof(ber), "%.1f%%", end["ber"].get<double>());
	return callText(h) + "|" + ber;
}

// getLH1.sh <callsign>: one caller in detail, ending with the duration. Without a callsign, the latest caller.
static std::string heardDetail(const std::string& args)
{
	std::string call = clean(args, 24);
	for (const Heard& h : g_heard)
		if (call.empty() || h.call == call) {
			Heard full = h;                          // getLH1.sh shows both names
			if (!full.last.empty())
				full.name += (full.name.empty() ? "" : " ") + full.last;
			return callText(full) + "|" + full.duration;
		}
	if (call.empty())
		return "na|na|na|na|No call heard yet|na|na|na|na";
	User u;                                        // not heard here since the start: say who it is, if listed
	if (!lookupUser(0U, call.substr(0, call.find('/')), u))
		u = User();
	if (!u.last.empty())
		u.name += (u.name.empty() ? "" : " ") + u.last;
	return "na|na|na|" + call + "|" + u.name + "|" + place(u.city, u.state, u.country) + "|na|na|na";
}

// getLH8.sh <page>: four of the last 16 callers, "HH:MM:SS MODE CALL NAME STATE COUNTRY|" each, as the
// Pi-Star 4 script printed them. A call with no name is "NoName"; an unknown state or country is left out.
static std::string heardPage(unsigned int page)
{
	std::string out;
	size_t start = (size_t)page * 4U;
	for (size_t i = start; i < start + 4U && i < g_heard.size(); i++) {
		const Heard& h = g_heard[i];
		out += h.clock + " " + h.mode + " " + h.call + " " + (h.name.empty() ? "NoName" : h.name) + " ";
		for (const std::string* part : {&h.state, &h.country})
			if (!part->empty())
				out += *part + " ";
		out += "|";
	}
	return out.empty() ? "|" : out;
}

static void addHeard(const Heard& h)
{
	for (size_t i = 0; i < g_heard.size(); i++) {       // one entry per callsign, newest kept
		if (g_heard[i].call == h.call) {
			g_heard.erase(g_heard.begin() + (long)i);
			break;
		}
	}
	g_heard.insert(g_heard.begin(), h);
	if (g_heard.size() > 16U)
		g_heard.resize(16U);
}

static void onHost(const std::string& payload)
{
	json j = json::parse(payload, nullptr, false);
	if (j.is_discarded() || !j.is_object())
		return;
	if (j.contains("MMDVM") && j["MMDVM"].is_object()) {
		std::string now = j["MMDVM"].value("mode", "");
		if (now.empty())
			return;
		// these three leave the main page up; every other mode (D-Star, DMR, YSF, P25, NXDN, FM, POCSAG, and any
		// added later) shows a page of its own
		bool away = now != "idle" && now != "lockout" && now != "error";
		if (away != g_callPage.exchange(away)) {
			say("%s page (mode %s)", away ? "mode" : "main", now.c_str());
			modeChanged(away);
		}
		return;
	}
	// getDMRnetwork.sh takes the mode from the log's last "transmission" line
	for (const char* mode : {"DMR", "YSF", "P25", "NXDN", "D-Star", "M17"}) {
		if (!j.contains(mode) || !j[mode].is_object())
			continue;
		std::string action = j[mode].value("action", "");
		if (action == "start" || action == "late_entry" || action == "end" || action == "lost") {
			std::lock_guard<std::mutex> lock(g_lock);
			g_lastMode = mode;
		}
	}
	for (const char* mode : {"DMR", "YSF", "P25", "NXDN", "D-Star"}) {
		if (!j.contains(mode) || !j[mode].is_object())
			continue;
		const json& c = j[mode];
		std::string action = c.value("action", "");
		int slot = c.value("slot", 0);

		// "late_entry" is a call the hotspot joined part-way (every call heard while scanning), still a call to record
		if ((action == "start" || action == "late_entry") && ::strcmp(mode, "DMR") != 0) {
			std::lock_guard<std::mutex> lock(g_lock);
			OtherStart& st = g_other[mode];
			// D-Star adds a module letter or a suffix ("KD9Z   B"): the scripts take the first word only
			st.call = clean(c.value("src_callsign", c.value("src_info", "")), 12);
			st.call = st.call.substr(0, st.call.find_first_of(" /"));
			st.srcId = c.value("src_id", 0U);
			if (::strcmp(mode, "D-Star") == 0)
				st.tg = clean(c.value("reflector", ""), 16);
			else if (::strcmp(mode, "YSF") == 0)
				st.tg = "DG-ID " + std::to_string(c.value("dg-id", 0));
			else if (::strcmp(mode, "P25") == 0)
				st.tg = std::to_string(c.value("dst_id", 0U));
			else
				st.tg = "";             // getlhd.sh leaves it empty for NXDN
			continue;
		}
		if ((action == "start" || action == "late_entry") && ::strcmp(mode, "DMR") == 0 && slot >= 1 && slot <= 2) {
			std::lock_guard<std::mutex> lock(g_lock);
			Start& st = g_start[slot];
			st.seen = true;
			st.srcId = c.value("src_id", 0U);
			st.dstId = c.value("dst_id", 0U);
			st.srcInfo = c.value("src_info", "");
			st.source = c.value("source", "");
			continue;
		}
		// "lost" ends a call whose signal dropped out; it carries a duration like "end"
		if ((action != "end" && action != "lost") || !c.contains("duration"))
			continue;

		char when[16], text[64];
		time_t t = ::time(nullptr);
		::strftime(when, sizeof(when), "%H:%M", ::localtime(&t));
		::snprintf(text, sizeof(text), "%s/%.1f|%s", when, c["duration"].get<double>(), mode);
		std::lock_guard<std::mutex> lock(g_lock);
		g_lastHeard = text;
		say("call ended: %s", text);
		if (::strcmp(mode, "DMR") == 0 && slot >= 1 && slot <= 2 && g_start[slot].seen) {
			Heard h = resolveCall(g_start[slot]);
			h.tg = std::to_string(g_start[slot].dstId);
			endCall(h, c);
			g_lastCall = lastCallText(h, c);
			addHeard(h);
			g_start[slot].seen = false;
			say("last heard: %s", g_lastCall.c_str());
		} else if (g_other.count(mode) > 0U) {
			Heard h = resolveOther(mode, g_other[mode]);
			endCall(h, c);
			// getlhd.sh has no P25 branch and prints nothing after a P25 call
			g_lastCall = ::strcmp(mode, "P25") == 0 ? "" : callText(h);
			addHeard(h);
			g_other.erase(mode);
			say("last heard: %s", callText(h).c_str());
		}
	}
}

static void onMessage(mosquitto*, void*, const mosquitto_message* m)
{
	std::string topic(m->topic);
	if (topic == TOPIC_OUT) {
		onRequest((const unsigned char*)m->payload, m->payloadlen);
		return;
	}
	std::string payload((const char*)m->payload, (size_t)m->payloadlen);
	if (topic == "display/log") {
		if (payload.find("Nextion command 0xFC") != std::string::npos)
			screenHoldSeen();
		return;
	}
	try {
		if (topic == "dmr-gateway/network" || topic == "dmr-gateway/keyup") {
			json j = json::parse(payload, nullptr, false);
			if (j.is_discarded())
				return;
			std::string value = topic == "dmr-gateway/keyup" ? stateNetwork(json{{"network", {{"locked", true},
				{"id", j["keyup"].value("id", 0)}, {"name", j["keyup"].value("name", "")}}}}) : stateNetwork(j);
			std::lock_guard<std::mutex> lock(g_lock);
			if (value != g_network)
				say("network: %s", value.c_str());
			g_network = value;
		} else if (topic == "host/json") {
			onHost(payload);
		}
	} catch (const std::exception& e) {
		say("message on %s not understood: %s", topic.c_str(), e.what());
	}
}

static void onConnect(mosquitto* mosq, void*, int rc)
{
	if (rc != 0) {
		say("broker refused the connection (%d)", rc);
		return;
	}
	say("connected");
	// subscribing again on every connect, so a broker restart does not leave us deaf
	::mosquitto_subscribe(mosq, nullptr, TOPIC_OUT, 0);
	::mosquitto_subscribe(mosq, nullptr, "dmr-gateway/network", 1);
	::mosquitto_subscribe(mosq, nullptr, "dmr-gateway/keyup", 0);
	::mosquitto_subscribe(mosq, nullptr, "host/json", 0);
	::mosquitto_subscribe(mosq, nullptr, "display/log", 0);
}

static void stop(int) { g_run = false; }

// Two copies would answer every request twice and fight over one MQTT client ID. The name is an abstract
// socket: no file to go stale, and the kernel frees it however the program ends.
static bool onlyOne(const std::string& address, int port)
{
	struct sockaddr_un name;
	::memset(&name, 0, sizeof(name));
	name.sun_family = AF_UNIX;
	int n = ::snprintf(name.sun_path + 1, sizeof(name.sun_path) - 1, "nxlistener:%s:%d", address.c_str(), port);
	if (n >= (int)sizeof(name.sun_path) - 1)
		n = (int)sizeof(name.sun_path) - 2;
	int fd = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);    // stays open until exit
	if (fd < 0)
		return true;    // cannot check: better to run than not
	return ::bind(fd, (struct sockaddr*)&name, offsetof(struct sockaddr_un, sun_path) + 1 + n) == 0 || errno != EADDRINUSE;
}

int main(int argc, char** argv)
{
	std::string address = "127.0.0.1";
	int port = 1883;
	std::string screen, user;
	for (int i = 1; i + 1 < argc; i += 2) {
		if (!::strcmp(argv[i], "-a"))      address = argv[i + 1];
		else if (!::strcmp(argv[i], "-p")) port = ::atoi(argv[i + 1]);
		else if (!::strcmp(argv[i], "-t")) g_thermal = argv[i + 1];
		else if (!::strcmp(argv[i], "-d")) g_idFile = argv[i + 1];
		else if (!::strcmp(argv[i], "-c")) g_userFile = argv[i + 1];
		else if (!::strcmp(argv[i], "-w")) g_holdMs = ::atoi(argv[i + 1]);
		else if (!::strcmp(argv[i], "-s")) screen = argv[i + 1];
		else if (!::strcmp(argv[i], "-u")) user = argv[i + 1];
		else if (!::strcmp(argv[i], "-g")) g_gatewayName = argv[i + 1];
		else if (!::strcmp(argv[i], "-L")) g_mcpIni = argv[i + 1];          // for the tests
		else if (!::strcmp(argv[i], "-E")) g_fetchCmd = argv[i + 1];        // for the tests
		else if (!::strcmp(argv[i], "-r")) g_tgifId = argv[i + 1];
		else if (!::strcmp(argv[i], "-A")) g_tgifServer = argv[i + 1];
		else if (!::strcmp(argv[i], "-T")) g_themes = {argv[i + 1]};
		else if (!::strcmp(argv[i], "-H")) g_hostIni = argv[i + 1];
		else if (!::strcmp(argv[i], "-G")) g_gatewayIni = argv[i + 1];
		else if (!::strcmp(argv[i], "-D")) g_displayIni = argv[i + 1];
		else if (!::strcmp(argv[i], "-B")) g_binDir = argv[i + 1];
		else if (!::strcmp(argv[i], "-O")) g_osRelease = argv[i + 1];
		else if (!::strcmp(argv[i], "-P")) g_piRelease = argv[i + 1];
		else if (!::strcmp(argv[i], "-C")) g_cpuInfo = argv[i + 1];
		else if (!::strcmp(argv[i], "-M")) g_memInfo = argv[i + 1];
		else if (!::strcmp(argv[i], "-S")) { g_scanCmd = argv[i + 1]; g_scanFallback.clear(); g_scanRetryMs = 0; }
		else if (!::strcmp(argv[i], "-F")) g_profiles = argv[i + 1];
		else if (!::strcmp(argv[i], "-X")) g_applyCmd = argv[i + 1];
		else if (!::strcmp(argv[i], "-Y")) g_wifiCmd = argv[i + 1];
		else if (!::strcmp(argv[i], "-Z")) g_gitCmd = argv[i + 1];
		else if (!::strcmp(argv[i], "-I")) g_spotDir = argv[i + 1];
		else if (!::strcmp(argv[i], "-J")) g_flashCmd = argv[i + 1];
		else if (!::strcmp(argv[i], "-j")) g_flashResult = argv[i + 1];
		else if (!::strcmp(argv[i], "-R")) g_scanRetryMs = ::atoi(argv[i + 1]);
		else { ::fprintf(stderr, "unknown option %s\n", argv[i]); return 2; }
	}
	if (g_tgifId.size() > 10U || g_tgifId.find_first_not_of("0123456789") != std::string::npos) {
		::fprintf(stderr, "the TGIF ID must be a number\n");
		return 2;
	}

	if (!onlyOne(address, port)) {
		::fprintf(stderr, "another nxlistener is already running for %s:%d\n", address.c_str(), port);
		return 3;
	}

	// The screen's port belongs to root and a group. It is opened only when written to, so keep that group (never
	// root's) when giving up root.
	g_screen = screen;
	if (!user.empty()) {
		struct stat st;
		gid_t keep = 0;
		if (!screen.empty() && ::stat(screen.c_str(), &st) == 0 && (st.st_mode & S_IWGRP) != 0)
			keep = st.st_gid;
		struct passwd* who = ::getpwnam(user.c_str());
		if (who == nullptr || ::setgroups(keep != 0 ? 1 : 0, &keep) != 0 || ::setgid(who->pw_gid) != 0 || ::setuid(who->pw_uid) != 0) {
			::fprintf(stderr, "cannot run as %s\n", user.c_str());
			return 1;
		}
	}
	if (!screen.empty() && ::access(screen.c_str(), W_OK) != 0)
		say("cannot write to %s (%s): a stuck screen will not be freed", screen.c_str(), ::strerror(errno));

	::signal(SIGTERM, stop);
	::signal(SIGINT, stop);

	::mosquitto_lib_init();
	g_mosq = ::mosquitto_new("nxlistener", true, nullptr);
	if (g_mosq == nullptr)
		return 1;
	::mosquitto_connect_callback_set(g_mosq, onConnect);
	::mosquitto_message_callback_set(g_mosq, onMessage);
	::mosquitto_reconnect_delay_set(g_mosq, 1, 30, true);
	// At boot this can start before the broker does: wait for it. Later drops reconnect by themselves.
	int rc, tries = 0;
	while (g_run && (rc = ::mosquitto_connect_async(g_mosq, address.c_str(), port, 60)) != MOSQ_ERR_SUCCESS) {
		if (rc == MOSQ_ERR_INVAL) {
			::fprintf(stderr, "cannot connect to %s:%d\n", address.c_str(), port);
			return 1;
		}
		if (tries++ == 0)
			say("waiting for the broker at %s:%d", address.c_str(), port);
		for (int i = 0; i < 10 && g_run; i++)
			::usleep(100000);
	}
	if (!g_run)
		return 0;
	::mosquitto_loop_start(g_mosq);

	say("started");
	say("Screen colors from %s, if it is there", g_themes.front().c_str());
	prepareProfiles();
	while (g_run) {
		::usleep(100000);
		sendDue();
		recover();
		flashResultSeen();
	}

	::mosquitto_disconnect(g_mosq);
	::mosquitto_loop_stop(g_mosq, false);
	::mosquitto_destroy(g_mosq);
	::mosquitto_lib_cleanup();
	say("stopped");
	return 0;
}
