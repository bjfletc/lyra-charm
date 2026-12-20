CXX ?= /usr/bin/g++
CXXFLAGS := -std=c++17 -Wall -Wextra -Wpedantic -O2 -Iinclude -DLYRA_NATIVE_HOST=1
BUILD_DIR := build

CORE_SRCS := \
	src/lyra_logger.cpp \
	src/lyra_battery.cpp \
	src/lyra_power.cpp \
	src/lyra_wifi_store.cpp \
	src/lyra_audio.cpp \
	src/lyra_ui.cpp \
	src/lyra_protocol.cpp

CORE_OBJS := $(patsubst src/%.cpp,$(BUILD_DIR)/%.o,$(CORE_SRCS))
TEST_BIN := $(BUILD_DIR)/test_firmware

.PHONY: all test assets clean

all: test

$(BUILD_DIR):
	@mkdir -p $(BUILD_DIR)

$(BUILD_DIR)/%.o: src/%.cpp include/*.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -c $< -o $@

$(TEST_BIN): $(CORE_OBJS) test/test_firmware.cpp include/*.hpp | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) $(CORE_OBJS) test/test_firmware.cpp -o $(TEST_BIN)

test: $(TEST_BIN)
	@./$(TEST_BIN)

assets:
	python3 scripts/convert_assets.py

clean:
	rm -rf $(BUILD_DIR)
