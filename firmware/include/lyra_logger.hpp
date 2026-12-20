#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

#include "lyra_hal.hpp"

namespace lyra {

enum class LogLevel : uint8_t {
    DEBUG = 0,
    INFO  = 1,
    WARN  = 2,
    ERROR = 3
};

struct LogEntry {
    uint64_t    timestamp_ms = 0;
    LogLevel    level        = LogLevel::INFO;
    std::string tag;
    std::string message;
};

const char* logLevelToString(LogLevel level);

class LyraLogger {
public:
    using OutputSink = std::function<void(const std::string&)>;

    explicit LyraLogger(ISystemHal* sys = nullptr, size_t capacity = 128);

    void setMinLevel(LogLevel level);
    LogLevel minLevel() const { return min_level_; }

    void setOutputSink(OutputSink sink);
    void setSerialOutputEnabled(bool enabled) { serial_enabled_ = enabled; }

    void log(LogLevel level, const std::string& tag, const std::string& message);
    void debug(const std::string& tag, const std::string& message);
    void info(const std::string& tag, const std::string& message);
    void warn(const std::string& tag, const std::string& message);
    void error(const std::string& tag, const std::string& message);

    std::vector<LogEntry> entries() const;
    std::vector<LogEntry> entriesAtOrAbove(LogLevel min_level) const;
    size_t                size() const { return count_; }
    size_t                capacity() const { return capacity_; }
    uint64_t              totalLogged() const { return total_logged_; }
    void                  clear();

    static std::string formatEntry(const LogEntry& entry);

private:
    ISystemHal*           sys_            = nullptr;
    size_t                capacity_       = 128;
    LogLevel              min_level_      = LogLevel::DEBUG;
    bool                  serial_enabled_ = false;
    OutputSink            sink_;
    std::vector<LogEntry> ring_;
    size_t                head_         = 0;
    size_t                count_        = 0;
    uint64_t              total_logged_ = 0;
};

}  // namespace lyra
