/*
 * nxlistener: answers the TGIF Nextion screen's requests on Pi-Star OS (Beta) from MQTT.
 *
 * The screen's button presses and page changes arrive on display/nextion-out as the old Pi-Star 4
 * script commands. This program never runs them. It looks the command up in a short table and answers
 * from what the gateway and MMDVM-Host publish (dmr-gateway/network, dmr-gateway/keyup, host/json),
 * by writing to display/nextion-in. Anything not in the table is ignored.
 *
 * It also sends the heartbeat the screen waits for (MMDVM.status.val=24 and click S0,1);
 * without it the screen sends restartMMDVM.sh every 10 seconds. It pauses while the host is in any mode with its own page.
 *
 * Usage: nxlistener [-i heartbeat seconds] [-a broker address] [-p broker port] [-t thermal file] [-d DMR ID file] [-w getlhtime delay ms]
 *
 * GPL v2 or later, like the gateway.
 */
#include <mosquitto.h>
#include <nlohmann/json.hpp>

#include <atomic>
#include <cerrno>
#include <cctype>
#include <chrono>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <cstdarg>
#include <cstring>
#include <ctime>
#include <mutex>
#include <signal.h>
#include <string>
#include <sys/socket.h>
#include <sys/un.h>
#include <vector>
#include <thread>
#include <unistd.h>

using json = nlohmann::json;

static const char* TOPIC_OUT = "display/nextion-out";
static const char* TOPIC_IN  = "display/nextion-in";
static const char* SCRIPTS   = "sudo /usr/local/etc/Nextion_Support/";

static std::mutex  g_lock;
static std::string g_network = "NA|NA|NA";   // answer to getDMRnetwork
static std::string g_lastHeard = "";        // answer to getlhtime, empty until a call ends
static std::string g_lastCall = "na|na|na|Heard|Data|Available|No Last";   // answer to getlhd
static std::vector<std::string> g_heard;     // last 16 callers, newest first: "HH:MM:SS MODE CALL NAME PROV COUNTRY"
static std::string g_idFile = "/etc/mmdvmhost/DMRIds.dat";
static std::string g_thermal = "/sys/class/thermal/thermal_zone0/temp";
static mosquitto*  g_mosq = nullptr;
static std::atomic<bool> g_run(true);
// True while the host is in a mode with a page of its own (a call, a POCSAG message). A heartbeat then stops the screen filling
// its last-heard talkgroup; NextionDriver sends it only on the idle page.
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

static std::string answerTemp()
{
	FILE* f = ::fopen(g_thermal.c_str(), "r");
	if (f == nullptr)
		return "NA   NA";
	long milli = 0;
	int n = ::fscanf(f, "%ld", &milli);
	::fclose(f);
	if (n != 1)
		return "NA   NA";
	double c = milli / 1000.0;
	char buf[40];
	::snprintf(buf, sizeof(buf), "%.1f   %.1f", c * 9.0 / 5.0 + 32.0, c);   // Fahrenheit, then Celsius
	return buf;
}

// A DMR call as host/json reports its start, kept until its end arrives
struct Start {
	bool         seen = false;
	unsigned int srcId = 0, dstId = 0;
	std::string  srcInfo, source;
};
static Start g_start[3];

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

static std::string heardPage(unsigned int page);

// Which answer a command gets; false for anything not in the table
static bool answerFor(const std::string& script, const std::string& args, std::string& out)
{
	std::lock_guard<std::mutex> lock(g_lock);
	if (script == "gettemp")
		out = answerTemp();
	else if (script == "getDMRnetwork")
		out = g_network;
	else if (script == "getLH8") {
		unsigned int page = 0;
		if (!args.empty() && args.find_first_not_of(' ') != std::string::npos)
			page = (unsigned int)::atoi(args.c_str());
		if (page > 3U)
			return false;
		out = heardPage(page);
	} else if (script == "getlhd")
		out = g_lastCall;
	else if (script == "getlhtime")
		out = g_lastHeard.empty() ? "--:--/0.0|NA" : g_lastHeard;
	else
		return false;
	return true;
}

// payload: 0xF1, the reply number, then "sudo /usr/local/etc/Nextion_Support/<script>.sh [arguments]"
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

static void onRequest(const unsigned char* data, int len)
{
	if (len < 3 || data[0] != 0xF1)
		return;                         // F0 wants no reply; others are not ours

	unsigned int number = data[1];
	std::string command((const char*)data + 2, (size_t)len - 2);
	if (number < 1 || number > 31 || command.compare(0, ::strlen(SCRIPTS), SCRIPTS) != 0)
		return;

	std::string rest = command.substr(::strlen(SCRIPTS));
	size_t dot = rest.find(".sh");
	if (dot == std::string::npos)
		return;
	std::string script = rest.substr(0, dot);
	std::string args = rest.substr(dot + 3);
	for (char c : args) {               // nothing but plain words may follow the script name
		if (!::isalnum((unsigned char)c) && c != ' ' && c != '_' && c != '-')
			return;
	}

	// the screen only raises this from the idle page: we missed the return to idle, so beat again
	if (script == "restartMMDVM")
		g_callPage = false;

	std::string value;
	if (!answerFor(script, args, value)) {
		say("ignored: %s", script.c_str());
		return;
	}

	char field[24];
	::snprintf(field, sizeof(field), "result%02u.txt", number);
	say("%s%s -> %s = %s", script.c_str(), args.c_str(), field, value.c_str());
	std::string reply = std::string(field) + "=\"" + value + "\"";
	if (script == "getlhtime" && g_holdMs > 0) {
		std::lock_guard<std::mutex> lock(g_laterLock);
		g_later.push_back(Later{std::chrono::steady_clock::now() + std::chrono::milliseconds(g_holdMs), reply});
		return;
	}
	sendAnswer(reply);
}

// date|time|mode|call|name|city, state, country|talkgroup|packet loss|BER, the Pi-Star 4 getlhd.sh layout.
// The Beta has no city or country, so that column says N/A (what the old script gave for an unknown call).
static void resolveCall(const Start& st, std::string& call, std::string& name)
{
	call = st.srcInfo;
	name.clear();
	std::string dbCall, dbName;
	bool known = lookupId(st.srcId, dbCall, dbName);
	if (known)
		name = dbName;
	bool plain = !call.empty() && call.find_first_not_of("0123456789") == std::string::npos;
	if (call.empty() || plain)
		call = known ? dbCall : std::to_string(st.srcId);
}

static std::string lastCallText(const Start& st, const json& end, const std::string& call, const std::string& name)
{
	char day[16], clock[16];
	time_t t = ::time(nullptr);
	::strftime(day, sizeof(day), "%Y-%m-%d", ::localtime(&t));
	::strftime(clock, sizeof(clock), "%H:%M", ::localtime(&t));

	char loss[16] = "N/A", ber[16] = "N/A";
	if (end.contains("loss") && end["loss"].is_number())
		::snprintf(loss, sizeof(loss), "%.0f%%", end["loss"].get<double>());
	if (end.contains("ber") && end["ber"].is_number())
		::snprintf(ber, sizeof(ber), "%.1f%%", end["ber"].get<double>());

	return std::string(day) + "|" + clock + "|DMR|" + call + "|" + name + "|N/A|" + std::to_string(st.dstId) + "|" + loss + "|" + ber;
}

// getLH8.sh <page>: four of the last 16 callers, "HH:MM:SS MODE CALL NAME STATE COUNTRY|" each, as the
// Pi-Star 4 script printed them. A call with no name in the ID file is "NoName", the state "NA".
static std::string heardPage(unsigned int page)
{
	std::string out;
	size_t start = (size_t)page * 4U;
	for (size_t i = start; i < start + 4U && i < g_heard.size(); i++)
		out += g_heard[i] + "|";
	return out.empty() ? "|" : out;
}

static void addHeard(const std::string& call, const std::string& name)
{
	char clock[16];
	time_t t = ::time(nullptr);
	::strftime(clock, sizeof(clock), "%H:%M:%S", ::localtime(&t));
	std::string entry = std::string(clock) + " DMR " + call + " " + (name.empty() ? "NoName" : name) + " NA ";

	for (size_t i = 0; i < g_heard.size(); i++) {       // one entry per callsign, newest kept
		std::string key = " DMR " + call + " ";
		if (g_heard[i].find(key) == 8U) {
			g_heard.erase(g_heard.begin() + (long)i);
			break;
		}
	}
	g_heard.insert(g_heard.begin(), entry);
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
		if (away != g_callPage.exchange(away))
			say("heartbeat %s (mode %s)", away ? "paused" : "resumed", now.c_str());
		return;
	}
	for (const char* mode : {"DMR", "YSF", "P25", "NXDN"}) {
		if (!j.contains(mode) || !j[mode].is_object())
			continue;
		const json& c = j[mode];
		std::string action = c.value("action", "");
		int slot = c.value("slot", 0);

		// "late_entry" is a call the hotspot joined part-way (every call heard while scanning), still a call to record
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
			std::string call, name;
			resolveCall(g_start[slot], call, name);
			g_lastCall = lastCallText(g_start[slot], c, call, name);
			addHeard(call, name);
			g_start[slot].seen = false;
			say("last heard: %s", g_lastCall.c_str());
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
	int port = 1883, seconds = 3;
	for (int i = 1; i + 1 < argc; i += 2) {
		if (!::strcmp(argv[i], "-i"))      seconds = ::atoi(argv[i + 1]);
		else if (!::strcmp(argv[i], "-a")) address = argv[i + 1];
		else if (!::strcmp(argv[i], "-p")) port = ::atoi(argv[i + 1]);
		else if (!::strcmp(argv[i], "-t")) g_thermal = argv[i + 1];
		else if (!::strcmp(argv[i], "-d")) g_idFile = argv[i + 1];
		else if (!::strcmp(argv[i], "-w")) g_holdMs = ::atoi(argv[i + 1]);
		else { ::fprintf(stderr, "unknown option %s\n", argv[i]); return 2; }
	}
	if (seconds < 1)
		seconds = 1;

	if (!onlyOne(address, port)) {
		::fprintf(stderr, "another nxlistener is already running for %s:%d\n", address.c_str(), port);
		return 3;
	}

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

	say("started, heartbeat every %d s", seconds);
	while (g_run) {
		if (!g_callPage) {
			toScreen("MMDVM.status.val=24");
			toScreen("click S0,1");
		}
		for (int i = 0; i < seconds * 10 && g_run; i++) {
			::usleep(100000);
			sendDue();
		}
	}

	::mosquitto_disconnect(g_mosq);
	::mosquitto_loop_stop(g_mosq, false);
	::mosquitto_destroy(g_mosq);
	::mosquitto_lib_cleanup();
	say("stopped");
	return 0;
}
