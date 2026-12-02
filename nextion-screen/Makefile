CXXFLAGS = -g -O2 -Wall -std=c++11 -pthread
nxlistener: nxlistener.cpp
	$(CXX) $(CXXFLAGS) -o $@ nxlistener.cpp -lmosquitto -lpthread
clean:
	rm -f nxlistener
