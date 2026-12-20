#include "lyra_logger.hpp"

#include <cstdio>

#ifdef ESP_PLATFORM
#include <esp_log.h>
#endif

namespace lyra {

const char* logLevelToString(LogLevel level) {
    switch (level) {
        case LogLevel::DEBUG: return "DEBUG";
        case LogLevel::INFO:  return "INFO";
        case LogLevel::WARN:  return "WARN";
        case LogLevel::ERROR: return "ERROR";
    }
    return "INFO";
}

LyraLogger::LyraLogger(ISystemHal* sys, size_t capacity)
    : sys_(sys),
      capacity_(capacity > 0 ? capacity : 1),
      ring_(capacity_) {}

void LyraLogger::setMinLevel(LogLevel level) {
    min_level_ = level;
}

void LyraLogger::setOutputSink(OutputSink sink) {
    sink_ = std::move(sink);
}

void LyraLogger::log(LogLevel level, const std::string& tag, const std::string& message) {
    if (static_cast<uint8_t>(level) < static_cast<uint8_t>(min_level_)) {
        return;
    }

    LogEntry entry;
    entry.timestamp_ms = (sys_ != nullptr) ? sys_->millis() : 0;
    entry.level        = level;
    entry.tag          = tag;
    entry.message      = message;

    size_t idx = (head_ + count_) % capacity_;
    if (count_ == capacity_) {
        ring_[head_] = entry;
        head_        = (head_ + 1) % capacity_;
    } else {
        ring_[idx] = entry;
        ++count_;
    }
    ++total_logged_;

    std::string formatted = formatEntry(entry);

#ifdef ESP_PLATFORM
    switch (level) {
        case LogLevel::DEBUG: ESP_LOGD(tag.c_str(), "%s", message.c_str()); break;
        case LogLevel::INFO:  ESP_LOGI(tag.c_str(), "%s", message.c_str()); break;
        case LogLevel::WARN:  ESP_LOGW(tag.c_str(), "%s", message.c_str()); break;
        case LogLevel::ERROR: ESP_LOGE(tag.c_str(), "%s", message.c_str()); break;
    }
#endif

    if (serial_enabled_ && sys_ != nullptr) {
        sys_->printSerial(formatted);
    }
    if (sink_) {
        sink_(formatted);
    }
}

void LyraLogger::debug(const std::string& tag, const std::string& message) {
    log(LogLevel::DEBUG, tag, message);
}

void LyraLogger::info(const std::string& tag, const std::string& message) {
    log(LogLevel::INFO, tag, message);
}

void LyraLogger::warn(const std::string& tag, const std::string& message) {
    log(LogLevel::WARN, tag, message);
}

void LyraLogger::error(const std::string& tag, const std::string& message) {
    log(LogLevel::ERROR, tag, message);
}

std::vector<LogEntry> LyraLogger::entries() const {
    std::vector<LogEntry> out;
    out.reserve(count_);
    for (size_t i = 0; i < count_; ++i) {
        out.push_back(ring_[(head_ + i) % capacity_]);
    }
    return out;
}

std::vector<LogEntry> LyraLogger::entriesAtOrAbove(LogLevel min_level) const {
    std::vector<LogEntry> out;
    for (size_t i = 0; i < count_; ++i) {
        const LogEntry& e = ring_[(head_ + i) % capacity_];
        if (static_cast<uint8_t>(e.level) >= static_cast<uint8_t>(min_level)) {
            out.push_back(e);
        }
    }
    return out;
}

void LyraLogger::clear() {
    head_  = 0;
    count_ = 0;
}

std::string LyraLogger::formatEntry(const LogEntry& entry) {
    char prefix[64];
    std::snprintf(prefix,
                  sizeof(prefix),
                  "[%08llu][%s][",
                  static_cast<unsigned long long>(entry.timestamp_ms),
                  logLevelToString(entry.level));
    std::string out(prefix);
    out += entry.tag;
    out += "] ";
    out += entry.message;
    return out;
}

}  // namespace lyra
