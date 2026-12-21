/*
 * Loads a screen design (.tft) into a Nextion on a serial port, with Nextion's upload protocol:
 *
 *     nxload FILE.tft PORT [MODEL] [--baud 115200|230400|921600] [--fast]
 *
 * It sends the file in blocks of 4096 bytes and goes on as soon as the screen answers each one. Without --baud it asks the
 * screen to move to 921600 and sends there once it has answered ten times; else it sends at 115200. (Nextion says a screen
 * marks its answer when it takes the higher speeds; a screen that loaded at 921600 did not.) --baud sets the speed; --fast uses the newer upload command (whmi-wris), which lets the screen skip what it already has.
 *     nxload --probe PORT
 * sends no file: it tries each speed, asks the screen 50 times who it is there, and puts the screen back.
 *
 * The protocol as Nextion documents it; nxwright (Apache 2.0) was read for how real screens behave. GPL v2 or later.
 */
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <poll.h>
#include <string>
#include <termios.h>
#include <unistd.h>
#include <vector>

typedef std::chrono::steady_clock Clock;

static const std::string END = "\xff\xff\xff";
static const size_t BLOCK = 4096;

static int g_fd = -1;
static double g_answerWait = 5.0;           // seconds for each answer

struct Speed {
	long baud;
	speed_t code;
};
// The screen's usual speeds first
static const Speed SPEEDS[] = {{115200, B115200}, {9600, B9600}, {921600, B921600}, {230400, B230400},
                               {57600, B57600}, {38400, B38400}, {19200, B19200}, {4800, B4800}, {2400, B2400}};

static void fail(const std::string& why)
{
	std::printf("\nERROR: %s\n", why.c_str());
	std::exit(1);
}

static void pause_ms(int ms) { ::usleep(ms * 1000); }

static bool setSpeed(long baud)
{
	for (const Speed& s : SPEEDS) {
		if (s.baud != baud)
			continue;
		termios t;
		if (::tcgetattr(g_fd, &t) != 0)
			return false;
		::cfmakeraw(&t);
		t.c_cflag |= CLOCAL | CREAD;
		t.c_cc[VMIN] = 0;
		t.c_cc[VTIME] = 0;
		::cfsetispeed(&t, s.code);
		::cfsetospeed(&t, s.code);
		return ::tcsetattr(g_fd, TCSANOW, &t) == 0;
	}
	return false;
}

static void put(const std::string& bytes)
{
	size_t at = 0;
	while (at < bytes.size()) {
		ssize_t n = ::write(g_fd, bytes.data() + at, bytes.size() - at);
		if (n > 0)
			at += (size_t)n;
		else if (n < 0 && errno != EAGAIN && errno != EINTR)
			fail(std::string("cannot write to the port: ") + std::strerror(errno));
		else
			pause_ms(2);
	}
}

// What arrives within the time, added to `got`; returns early once `enough` says so
template <typename F> static void gather(std::string& got, double seconds, F enough)
{
	Clock::time_point end = Clock::now() + std::chrono::milliseconds((long)(seconds * 1000));
	while (!enough(got)) {
		long left = (long)std::chrono::duration_cast<std::chrono::milliseconds>(end - Clock::now()).count();
		if (left <= 0)
			return;
		pollfd p = {g_fd, POLLIN, 0};
		if (::poll(&p, 1, (int)left) <= 0)
			continue;
		char buf[256];
		ssize_t n = ::read(g_fd, buf, sizeof(buf));
		if (n > 0)
			got.append(buf, (size_t)n);
	}
}

struct Screen {
	std::string model, reply;      // reply: its whole answer to "connect"
	long flash = 0, baud = 0;
	int address = -1;
};

// Asks "who are you" at the present speed; false: no answer
static bool hello(Screen& out, long baud)
{
	std::string got;
	const std::string asks[] = {"DRAKJHSUYDGBNCJHGJKSHBDN" + END, "connect" + END, "\xff\xff" "connect" + END};
	for (const std::string& ask : asks) {
		put(ask);
		gather(got, (1000000.0 / baud + 30) / 1000, [](const std::string& g) {
			size_t at = g.find("comok ");
			return at != std::string::npos && g.find(END, at) != std::string::npos;
		});
		size_t at = got.find("comok ");
		size_t end = at == std::string::npos ? at : got.find(END, at);
		if (end == std::string::npos)
			continue;
		out.reply = got.substr(at, end - at);
		std::vector<std::string> field(1);
		for (char c : got.substr(at + 6, end - at - 6)) {
			if (c == ',')
				field.emplace_back();
			else
				field.back() += c;
		}
		field.resize(7);
		out.model = field[2];
		out.flash = std::atol(field[6].c_str());
		size_t dash = field[1].find('-');
		out.address = dash == std::string::npos ? -1 : std::atoi(field[1].c_str() + dash + 1);
		out.baud = baud;
		return true;
	}
	return false;
}

static std::string instruction(const Screen& s, const std::string& text)
{
	std::string address;
	if (s.address > 0 && s.address <= 0xFFFF) {
		address += (char)(s.address & 0xFF);
		address += (char)(s.address >> 8);
	}
	return address + text + END;
}

static bool findScreen(Screen& screen)
{
	for (const Speed& s : SPEEDS) {
		if (!setSpeed(s.baud))
			continue;
		::tcflush(g_fd, TCIFLUSH);
		if (hello(screen, s.baud))
			return true;
	}
	return false;
}

// Asks the screen to change speed (until it restarts) and follows it
static void moveTo(const Screen& screen, long baud)
{
	put(instruction(screen, "baud=" + std::to_string(baud)));
	::tcdrain(g_fd);
	pause_ms(300);
	setSpeed(baud);
	::tcflush(g_fd, TCIFLUSH);
}

// Which speeds this screen on this port really talks at. Nothing is stored in the screen.
static int probe(const std::string& port)
{
	if (port.empty())
		fail("use: nxload --probe PORT");
	g_fd = ::open(port.c_str(), O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
	if (g_fd < 0)
		fail("cannot open " + port + ": " + std::strerror(errno));
	Screen screen;
	if (!findScreen(screen))
		fail("no screen answered on " + port);
	long home = screen.baud;
	std::printf("Screen: %s at %ld bauds\n", screen.model.c_str(), home);
	std::printf("Its answer: %s\n", screen.reply.c_str());
	for (long baud : {230400L, 921600L}) {
		moveTo(screen, baud);
		int heard = 0;
		Screen at;
		for (int i = 0; i < 50; i++)
			heard += hello(at, baud) ? 1 : 0;
		std::printf("%ld bauds: answered %d times of 50\n", baud, heard);
		moveTo(screen, home);
		if (!hello(at, home)) {
			// it may not have moved at all, or not heard the way back
			Screen lost;
			if (findScreen(lost) && lost.baud != home)
				moveTo(screen, home);
			if (!hello(at, home))
				fail("the screen is not answering at its own speed: switch it off and on");
		}
	}
	std::printf("The screen is back at %ld bauds\n", home);
	return 0;
}

int main(int argc, char** argv)
{
	std::string file, port, model;
	long baud = 0;                 // 0: the fastest that works
	bool fast = false, probing = false;
	for (int i = 1; i < argc; i++) {
		std::string a = argv[i];
		if (a == "--fast")
			fast = true;
		else if (a == "--probe")
			probing = true;
		else if (a == "--baud" && i + 1 < argc)
			baud = std::atol(argv[++i]);
		else if (a == "--wait" && i + 1 < argc)
			g_answerWait = std::atof(argv[++i]);
		else if (file.empty())
			file = a;
		else if (port.empty())
			port = a;
		else
			model = a;
	}
	if (probing)
		return probe(file);                       // the only other word is the port
	if (port.empty())
		fail("use: nxload FILE.tft PORT [MODEL] [--baud 115200|230400|921600] [--fast]");
	if (baud != 0 && baud != 115200 && baud != 230400 && baud != 921600)
		fail("--baud: 115200, 230400 or 921600");

	std::string data;
	FILE* in = std::fopen(file.c_str(), "rb");
	if (in == nullptr)
		fail("cannot read " + file);
	char buf[65536];
	for (size_t n; (n = std::fread(buf, 1, sizeof(buf), in)) > 0;)
		data.append(buf, n);
	std::fclose(in);
	if (data.empty())
		fail(file + " is empty");

	g_fd = ::open(port.c_str(), O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
	if (g_fd < 0)
		fail("cannot open " + port + ": " + std::strerror(errno));

	Screen screen;
	if (!findScreen(screen))
		fail("no screen answered on " + port);
	std::printf("Screen: %s at %ld bauds\n", screen.model.c_str(), screen.baud);
	if (!model.empty() && screen.model.find(model) == std::string::npos)
		fail("this is not a " + model + ": nothing was sent");
	if (screen.flash > 0 && (long)data.size() > screen.flash)
		fail("the file is too big for this screen: nothing was sent");

	// awake, or it ignores the upload command
	put(instruction(screen, "sleep=0"));
	put(instruction(screen, "thsp=0"));
	::tcdrain(g_fd);
	pause_ms((int)(1000000 / screen.baud) + 30);

	bool chosen = baud != 0;
	if (!chosen)
		baud = 921600;

	if (baud != screen.baud) {
		// move the screen first: it may not take a new speed from the upload command itself
		put(instruction(screen, "baud=" + std::to_string(baud)));
		::tcdrain(g_fd);
		pause_ms(300);
		Screen again;
		bool there = setSpeed(baud);
		Clock::time_point end = Clock::now() + std::chrono::milliseconds((long)(g_answerWait * 1000));
		while (there && !hello(again, baud))
			there = Clock::now() < end;
		for (int i = 0; there && i < 10; i++)          // and it must go on answering
			there = hello(again, baud);
		if (there) {
			std::printf("Now at %ld bauds\n", baud);
		} else {
			// nothing has been sent: back to the screen's own speed, whether or not it ever moved
			if (setSpeed(baud))
				moveTo(screen, screen.baud);
			setSpeed(screen.baud);
			if (chosen || screen.baud > 115200 || !hello(again, screen.baud))
				fail("the screen did not answer at " + std::to_string(baud) +
				     " bauds: switch it off and on, then try a lower --baud. Nothing was sent");
			std::printf("The screen did not answer at %ld bauds: sending at %ld instead\n", baud, screen.baud);
			baud = screen.baud;
		}
	}

	::tcflush(g_fd, TCIFLUSH);
	put(instruction(screen, std::string(fast ? "whmi-wris " : "whmi-wri ") + std::to_string(data.size()) + "," +
	                        std::to_string(baud) + ",0"));
	std::string answers;
	auto has = [](const std::string& g) { return g.find('\x05') != std::string::npos; };
	gather(answers, g_answerWait, has);
	if (!has(answers))
		fail("the screen did not accept the upload: switch it off and on, then try again" +
		     std::string(fast ? " without --fast" : ""));
	answers.erase(0, answers.find('\x05') + 1);

	Clock::time_point start = Clock::now();
	size_t place = 0, skipped = 0;
	int said = -1;
	// said before the first block goes: a script can tell that sending began even if that block is never answered
	std::printf("Sending %zu bytes at %ld bauds\n", data.size(), baud);
	std::fflush(stdout);
	while (place < data.size()) {
		size_t len = std::min(BLOCK, data.size() - place);
		put(data.substr(place, len));
		auto answered = [fast](const std::string& g) {
			return g.find('\x05') != std::string::npos || (fast && g.find('\x08') != std::string::npos);
		};
		::tcdrain(g_fd);
		gather(answers, g_answerWait, answered);
		if (!answered(answers))
			fail("the screen stopped answering after " + std::to_string(place + len) + " bytes: switch it off and on, and load again");
		size_t at = answers.find_first_of(fast ? "\x05\x08" : "\x05");
		bool skip = answers[at] == '\x08';
		answers.erase(0, at + 1);
		place += len;
		if (skip) {
			gather(answers, g_answerWait, [](const std::string& g) { return g.size() >= 4; });
			if (answers.size() < 4)
				fail("the screen gave no place to go on from: switch it off and on, and load again");
			size_t to = 0;
			for (int i = 3; i >= 0; i--)
				to = (to << 8) | (unsigned char)answers[i];
			answers.erase(0, 4);
			if (to != 0) {
				if (to < place || to > data.size())
					fail("the screen asked for a place that cannot be: switch it off and on, and load again");
				skipped += to - place;
				place = to;
			}
		}
		int percent = (int)(100 * place / data.size());
		if (percent != said) {
			said = percent;
			std::printf("\rDownloading, %d%%...", percent);
			std::fflush(stdout);
		}
	}
	double took = std::chrono::duration<double>(Clock::now() - start).count();
	std::printf("\nFile transferred successfully: %zu bytes in %.0f s, %zu skipped, %ld bauds%s\n",
	            data.size(), took, skipped, baud, fast ? ", fast" : "");
	return 0;
}
