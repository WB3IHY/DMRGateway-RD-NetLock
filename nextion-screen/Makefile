CXXFLAGS = -g -O2 -Wall -std=c++11 -pthread
nxlistener: nxlistener.cpp
	$(CXX) $(CXXFLAGS) -o $@ nxlistener.cpp -lmosquitto -lpthread
# The loader is committed already built, so hotspots need no compiler. Build it in the Alpine armhf root (ARMv6).
nxload: nxload.cpp
	$(CXX) -Os -static -s -Wall -Wextra -std=c++11 -o $@ nxload.cpp
clean:
	rm -f nxlistener
