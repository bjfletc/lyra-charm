#include "lyra_protocol.hpp"

#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <sstream>

namespace lyra {
namespace json {

bool Value::hasKey(const std::string& key) const {
    return type == Type::Object && object_val.find(key) != object_val.end();
}

const Value* Value::get(const std::string& key) const {
    if (type != Type::Object) return nullptr;
    auto it = object_val.find(key);
    return (it == object_val.end()) ? nullptr : &it->second;
}

bool Value::getString(const std::string& key, std::string& out) const {
    const Value* v = get(key);
    if (v == nullptr || !v->isString()) return false;
    out = v->str_val;
    return true;
}

bool Value::getInt(const std::string& key, int64_t& out) const {
    const Value* v = get(key);
    if (v == nullptr) return false;
    if (v->isInt()) {
        out = v->int_val;
        return true;
    }
    if (v->type == Type::Double) {
        out = static_cast<int64_t>(v->double_val);
        return true;
    }
    return false;
}

bool Value::getBool(const std::string& key, bool& out) const {
    const Value* v = get(key);
    if (v == nullptr || !v->isBool()) return false;
    out = v->bool_val;
    return true;
}

namespace {

class Parser {
public:
    explicit Parser(const std::string& s) : s_(s) {}

    bool parseRoot(Value& out, std::string& err) {
        skipWs();
        if (!parseValue(out, err)) return false;
        skipWs();
        if (pos_ != s_.size()) {
            err = "Unexpected trailing characters at position " + std::to_string(pos_);
            return false;
        }
        return true;
    }

private:
    const std::string& s_;
    size_t             pos_ = 0;

    void skipWs() {
        while (pos_ < s_.size() && std::isspace(static_cast<unsigned char>(s_[pos_]))) {
            ++pos_;
        }
    }

    bool parseValue(Value& out, std::string& err) {
        skipWs();
        if (pos_ >= s_.size()) {
            err = "Unexpected end of JSON input";
            return false;
        }
        char c = s_[pos_];
        if (c == '{') return parseObject(out, err);
        if (c == '[') return parseArray(out, err);
        if (c == '"') {
            out      = Value{};
            out.type = Value::Type::String;
            return parseString(out.str_val, err);
        }
        if (c == 't') return parseLiteral("true", Value::Type::Bool, true, out, err);
        if (c == 'f') return parseLiteral("false", Value::Type::Bool, false, out, err);
        if (c == 'n') return parseLiteral("null", Value::Type::Null, false, out, err);
        if (c == '-' || (c >= '0' && c <= '9')) return parseNumber(out, err);

        err = std::string("Unexpected token '") + c + "' at position " + std::to_string(pos_);
        return false;
    }

    bool parseLiteral(const char* lit, Value::Type type, bool bval, Value& out, std::string& err) {
        size_t len = std::char_traits<char>::length(lit);
        if (s_.compare(pos_, len, lit) != 0) {
            err = std::string("Invalid literal expected ") + lit;
            return false;
        }
        pos_ += len;
        out          = Value{};
        out.type     = type;
        out.bool_val = bval;
        return true;
    }

    bool parseObject(Value& out, std::string& err) {
        ++pos_;  // consume '{'
        out      = Value{};
        out.type = Value::Type::Object;
        skipWs();
        if (pos_ < s_.size() && s_[pos_] == '}') {
            ++pos_;
            return true;
        }

        while (true) {
            skipWs();
            if (pos_ >= s_.size() || s_[pos_] != '"') {
                err = "Expected string key in JSON object";
                return false;
            }
            std::string key;
            if (!parseString(key, err)) return false;
            skipWs();
            if (pos_ >= s_.size() || s_[pos_] != ':') {
                err = "Expected ':' after key '" + key + "'";
                return false;
            }
            ++pos_;
            Value val;
            if (!parseValue(val, err)) return false;
            out.object_val[key] = std::move(val);

            skipWs();
            if (pos_ >= s_.size()) {
                err = "Unterminated JSON object";
                return false;
            }
            if (s_[pos_] == '}') {
                ++pos_;
                return true;
            }
            if (s_[pos_] != ',') {
                err = "Expected ',' or '}' in JSON object";
                return false;
            }
            ++pos_;
        }
    }

    bool parseArray(Value& out, std::string& err) {
        ++pos_;  // consume '['
        out      = Value{};
        out.type = Value::Type::Array;
        skipWs();
        if (pos_ < s_.size() && s_[pos_] == ']') {
            ++pos_;
            return true;
        }

        while (true) {
            Value elem;
            if (!parseValue(elem, err)) return false;
            out.array_val.push_back(std::move(elem));
            skipWs();
            if (pos_ >= s_.size()) {
                err = "Unterminated JSON array";
                return false;
            }
            if (s_[pos_] == ']') {
                ++pos_;
                return true;
            }
            if (s_[pos_] != ',') {
                err = "Expected ',' or ']' in JSON array";
                return false;
            }
            ++pos_;
        }
    }

    bool parseString(std::string& out, std::string& err) {
        ++pos_;  // consume opening '"'
        out.clear();
        while (pos_ < s_.size()) {
            char c = s_[pos_++];
            if (c == '"') {
                return true;
            }
            if (c == '\\') {
                if (pos_ >= s_.size()) {
                    err = "Unterminated escape sequence in string";
                    return false;
                }
                char esc = s_[pos_++];
                switch (esc) {
                    case '"':  out.push_back('"'); break;
                    case '\\': out.push_back('\\'); break;
                    case '/':  out.push_back('/'); break;
                    case 'b':  out.push_back('\b'); break;
                    case 'f':  out.push_back('\f'); break;
                    case 'n':  out.push_back('\n'); break;
                    case 'r':  out.push_back('\r'); break;
                    case 't':  out.push_back('\t'); break;
                    case 'u': {
                        if (pos_ + 4 > s_.size()) {
                            err = "Incomplete unicode escape";
                            return false;
                        }
                        unsigned int code = 0;
                        for (int i = 0; i < 4; ++i) {
                            char hc = s_[pos_++];
                            code <<= 4;
                            if (hc >= '0' && hc <= '9') code |= static_cast<unsigned int>(hc - '0');
                            else if (hc >= 'a' && hc <= 'f') code |= static_cast<unsigned int>(10 + hc - 'a');
                            else if (hc >= 'A' && hc <= 'F') code |= static_cast<unsigned int>(10 + hc - 'A');
                            else {
                                err = "Invalid hex digit in unicode escape";
                                return false;
                            }
                        }
                        if (code <= 0x7F) {
                            out.push_back(static_cast<char>(code));
                        } else if (code <= 0x7FF) {
                            out.push_back(static_cast<char>(0xC0 | ((code >> 6) & 0x1F)));
                            out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
                        } else {
                            out.push_back(static_cast<char>(0xE0 | ((code >> 12) & 0x0F)));
                            out.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
                            out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
                        }
                        break;
                    }
                    default:
                        err = std::string("Invalid escape char '\\") + esc + "'";
                        return false;
                }
            } else {
                out.push_back(c);
            }
        }
        err = "Unterminated JSON string";
        return false;
    }

    bool parseNumber(Value& out, std::string& err) {
        size_t start = pos_;
        if (s_[pos_] == '-') ++pos_;
        if (pos_ >= s_.size() || !std::isdigit(static_cast<unsigned char>(s_[pos_]))) {
            err = "Invalid number";
            return false;
        }
        while (pos_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[pos_]))) {
            ++pos_;
        }
        bool is_float = false;
        if (pos_ < s_.size() && s_[pos_] == '.') {
            is_float = true;
            ++pos_;
            if (pos_ >= s_.size() || !std::isdigit(static_cast<unsigned char>(s_[pos_]))) {
                err = "Invalid fractional number";
                return false;
            }
            while (pos_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[pos_]))) {
                ++pos_;
            }
        }
        if (pos_ < s_.size() && (s_[pos_] == 'e' || s_[pos_] == 'E')) {
            is_float = true;
            ++pos_;
            if (pos_ < s_.size() && (s_[pos_] == '+' || s_[pos_] == '-')) ++pos_;
            if (pos_ >= s_.size() || !std::isdigit(static_cast<unsigned char>(s_[pos_]))) {
                err = "Invalid exponent in number";
                return false;
            }
            while (pos_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[pos_]))) {
                ++pos_;
            }
        }

        std::string token = s_.substr(start, pos_ - start);
        out               = Value{};
        if (is_float) {
            out.type       = Value::Type::Double;
            out.double_val = std::strtod(token.c_str(), nullptr);
        } else {
            out.type    = Value::Type::Int;
            out.int_val = std::strtoll(token.c_str(), nullptr, 10);
        }
        return true;
    }
};

}  // namespace

bool parse(const std::string& input, Value& out, std::string* error_out) {
    Parser      parser(input);
    std::string err;
    if (!parser.parseRoot(out, err)) {
        if (error_out != nullptr) *error_out = err;
        return false;
    }
    return true;
}

std::string escape(const std::string& raw) {
    std::string out;
    out.reserve(raw.size() + 8);
    for (unsigned char c : raw) {
        switch (c) {
            case '"':  out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", static_cast<unsigned int>(c));
                    out += buf;
                } else {
                    out.push_back(static_cast<char>(c));
                }
                break;
        }
    }
    return out;
}

std::string quote(const std::string& raw) {
    return "\"" + escape(raw) + "\"";
}

}  // namespace json

// ---------------------------------------------------------------------------
// LyraProtocol Implementation
// ---------------------------------------------------------------------------
LyraProtocol::LyraProtocol(ISystemHal& sys,
                           LyraBattery& battery,
                           LyraPower& power,
                           LyraWifiStore& wifi,
                           LyraAudio& audio,
                           LyraUi& ui,
                           LyraLogger* logger)
    : sys_(sys),
      battery_(battery),
      power_(power),
      wifi_(wifi),
      audio_(audio),
      ui_(ui),
      logger_(logger) {}

void LyraProtocol::attachTransports(IBleTransport* ble, IUsbSerialTransport* usb) {
    ble_ = ble;
    usb_ = usb;

    if (ble_ != nullptr) {
        ble_->setCommandHandler([this](const std::string& payload) {
            // BLE writes may arrive either as full JSON objects or newline-delimited chunks
            if (payload.find('\n') != std::string::npos) {
                feedStreamBytes(payload, CommandSource::BleGatt);
            } else {
                handleCommandLine(payload, CommandSource::BleGatt, [this](const std::string& resp) {
                    if (ble_ != nullptr && ble_->isConnected()) {
                        ble_->sendTelemetry(resp);
                    }
                });
            }
        });
    }

    if (usb_ != nullptr) {
        usb_->setCommandHandler([this](const std::string& payload) {
            if (payload.find('\n') != std::string::npos) {
                feedStreamBytes(payload, CommandSource::UsbSerial);
            } else {
                handleCommandLine(payload, CommandSource::UsbSerial, [this](const std::string& resp) {
                    if (usb_ != nullptr && usb_->isConnected()) {
                        usb_->writeLine(resp);
                    }
                });
            }
        });
    }
}

void LyraProtocol::feedStreamBytes(const std::string& chunk, CommandSource source) {
    std::string& buf = (source == CommandSource::BleGatt) ? ble_rx_buffer_ : usb_rx_buffer_;
    for (char c : chunk) {
        if (c == '\r') continue;
        if (c == '\n') {
            if (!buf.empty()) {
                std::string line = buf;
                buf.clear();
                handleCommandLine(line, source, [this, source](const std::string& resp) {
                    if (source == CommandSource::BleGatt) {
                        if (ble_ != nullptr && ble_->isConnected()) ble_->sendTelemetry(resp);
                    } else if (source == CommandSource::UsbSerial) {
                        if (usb_ != nullptr && usb_->isConnected()) usb_->writeLine(resp);
                    }
                });
            }
        } else if (buf.size() < 4096) {
            buf.push_back(c);
        }
    }
}

std::string LyraProtocol::buildErrorAck(const std::string& cmd, const std::string& error) {
    return "{\"type\":\"ack\",\"cmd\":" + json::quote(cmd) + ",\"ok\":false,\"error\":"
           + json::quote(error) + "}";
}

std::string LyraProtocol::buildStatusJson() const {
    const BatteryState& bat    = battery_.state();
    const ModeColors&   colors = ui_.modeColors();
    uint64_t            now_ms = sys_.millis();

    bool        wifi_connected = false;
    std::string active_ssid;
    int         rssi = 0;
    sys_.getWifiStatus(wifi_connected, active_ssid, rssi);

    const VisualCard& card        = ui_.currentCard();
    const TimerState& tmr         = ui_.timerState();
    const std::string card_kind   = card.visible
                                        ? (card.kind.empty() ? std::string(cardTypeToString(card.type)) : card.kind)
                                        : std::string("none");

    std::ostringstream oss;
    oss << "{"
        << "\"type\":\"status\","
        << "\"device_name\":" << json::quote(config::DEVICE_NAME) << ","
        << "\"firmware_version\":" << json::quote(firmware_version_) << ","
        << "\"battery_pct\":" << static_cast<int>(bat.percentage) << ","
        << "\"charging\":" << (bat.charging ? "true" : "false") << ","
        << "\"voltage_mv\":" << bat.voltage_mv << ","
        << "\"active_mode\":" << json::quote(ui_.modeString()) << ","
        << "\"listening\":" << (ui_.isListening() ? "true" : "false") << ","
        << "\"sleeping\":" << (power_.isSleeping() ? "true" : "false") << ","
        << "\"idle_sec\":" << power_.idleSec(now_ms) << ","
        << "\"sleep_timeout_sec\":" << power_.sleepTimeoutSec() << ","
        << "\"card_timeout_sec\":" << ui_.cardTimeoutSec() << ","
        << "\"brightness_pct\":" << static_cast<int>(power_.activeBrightnessPct()) << ","
        << "\"font_style\":" << json::quote(ui_.fontStyleString()) << ","
        << "\"mic_ready\":" << (audio_.isMicReady() ? "true" : "false") << ","
        << "\"speaker_ready\":" << (audio_.isSpeakerReady() ? "true" : "false") << ","
        << "\"wifi_connected\":" << (wifi_connected ? "true" : "false") << ","
        << "\"relay_needed\":" << ((!wifi_connected || sys_.isRelayNeeded()) ? "true" : "false") << ","
        << "\"active_ssid\":" << json::quote(active_ssid) << ","
        << "\"rssi\":" << rssi << ","
        << "\"saved_wifi_count\":" << wifi_.count() << ","
        << "\"psram_kb\":" << sys_.getPsramKb() << ","
        << "\"display_canvas_ok\":" << (ui_.isDisplayCanvasReady() ? "true" : "false") << ","
        << "\"card_active\":" << (card.visible ? "true" : "false") << ","
        << "\"card_kind\":" << json::quote(card_kind) << ","
        << "\"card_title\":" << json::quote(card.visible ? card.title : std::string()) << ","
        << "\"card_value\":" << json::quote(card.visible ? card.headline : std::string()) << ","
        << "\"card_subtitle\":" << json::quote(card.visible ? card.subtitle : std::string()) << ","
        << "\"timer_active\":" << (tmr.active ? "true" : "false") << ","
        << "\"timer_ringing\":" << (tmr.ringing ? "true" : "false") << ","
        << "\"timer_remaining_sec\":" << (tmr.active ? tmr.remaining_sec : 0U) << ","
        << "\"timer_label\":" << json::quote(tmr.active ? tmr.label : std::string()) << ","
        << "\"colors\":{"
        << "\"gemma\":" << json::quote(colors.gemma) << ","
        << "\"gemini\":" << json::quote(colors.gemini) << ","
        << "\"antigravity\":" << json::quote(colors.antigravity)
        << "}"
        << "}";
    return oss.str();
}

void LyraProtocol::broadcastTelemetry() {
    std::string status = buildStatusJson();
    if (ble_ != nullptr && ble_->isConnected()) {
        ble_->sendTelemetry(status);
    }
    if (usb_ != nullptr && usb_->isConnected()) {
        usb_->writeLine(status);
    }
}

std::string LyraProtocol::handleCommandLine(const std::string& json_line,
                                            CommandSource source,
                                            ResponseSink response_sink) {
    auto emit = [&](const std::string& resp) -> std::string {
        if (response_sink) {
            response_sink(resp);
        }
        return resp;
    };

    json::Value req;
    std::string parse_err;
    if (!json::parse(json_line, req, &parse_err) || !req.isObject()) {
        if (logger_ != nullptr) {
            logger_->warn("PROTO", "Invalid JSON command: " + parse_err);
        }
        return emit(buildErrorAck("unknown", "Invalid JSON: " + parse_err));
    }

    std::string cmd;
    if (!req.getString("cmd", cmd) || cmd.empty()) {
        return emit(buildErrorAck("unknown", "Missing 'cmd' field"));
    }

    WakeReason wake_reason = (source == CommandSource::BleGatt) ? WakeReason::BleCommand
                                                                : WakeReason::UsbCommand;
    uint64_t   now_ms      = sys_.millis();

    if (cmd == "get_status") {
        return emit(buildStatusJson());
    }

    if (cmd == "set_mode") {
        std::string mode_str;
        BrainMode   mode = BrainMode::Gemini;
        if (!req.getString("mode", mode_str) || !parseBrainMode(mode_str, mode)) {
            return emit(buildErrorAck(cmd, "Invalid mode; expected gemma|gemini|antigravity"));
        }
        power_.recordActivity(now_ms, wake_reason);
        ui_.setMode(mode);
        return emit("{\"type\":\"ack\",\"cmd\":\"set_mode\",\"ok\":true,\"active_mode\":"
                    + json::quote(ui_.modeString()) + "}");
    }

    if (cmd == "show_card") {
        std::string kind_str;
        std::string type_str;
        CardType    ctype = CardType::None;
        bool        valid = false;
        if (req.getString("kind", kind_str) && !kind_str.empty() && parseCardType(kind_str, ctype)) {
            type_str = kind_str;
            valid    = true;
        } else if (req.getString("card_type", type_str) && parseCardType(type_str, ctype)) {
            valid = true;
        }
        if (!valid) {
            return emit(buildErrorAck(
                cmd,
                "Invalid card_type; expected weather|timer|fact|text|inches|weather_moon|constellation"));
        }
        std::string title;
        std::string headline;
        std::string subtitle;
        req.getString("title", title);
        if (!req.getString("value", headline) || headline.empty()) {
            req.getString("headline", headline);
        }
        if (!req.getString("sub", subtitle) || subtitle.empty()) {
            req.getString("subtitle", subtitle);
        }

        power_.recordActivity(now_ms, wake_reason);
        ui_.showCard(ctype, title, headline, subtitle, now_ms, type_str);
        return emit("{\"type\":\"ack\",\"cmd\":\"show_card\",\"ok\":true,\"card_type\":"
                    + json::quote(cardTypeToString(ctype)) + ",\"card_kind\":"
                    + json::quote(type_str) + "}");
    }

    if (cmd == "dismiss_card") {
        power_.recordActivity(now_ms, wake_reason);
        ui_.dismissCard();
        if (!ui_.isTimerBusy()) {
            power_.setSleepInhibited(false, now_ms);
        }
        return emit("{\"type\":\"ack\",\"cmd\":\"dismiss_card\",\"ok\":true}");
    }

    if (cmd == "start_timer") {
        int64_t seconds = 0;
        if (!req.getInt("seconds", seconds) || seconds < 1 || seconds > 86400) {
            return emit(buildErrorAck(cmd, "Invalid 'seconds'; expected 1..86400"));
        }
        std::string label;
        req.getString("label", label);
        bool show_card = true;
        req.getBool("show_card", show_card);

        power_.recordActivity(now_ms, wake_reason);
        power_.setSleepInhibited(true, now_ms);
        ui_.startTimer(static_cast<uint32_t>(seconds), label, now_ms, show_card);
        const TimerState& tmr = ui_.timerState();
        return emit("{\"type\":\"ack\",\"cmd\":\"start_timer\",\"ok\":true,\"timer_active\":true,"
                    "\"timer_remaining_sec\":" + std::to_string(tmr.remaining_sec)
                    + ",\"timer_label\":" + json::quote(tmr.label) + "}");
    }

    if (cmd == "cancel_timer") {
        power_.recordActivity(now_ms, wake_reason);
        ui_.cancelTimer(now_ms);
        power_.setSleepInhibited(false, now_ms);
        return emit("{\"type\":\"ack\",\"cmd\":\"cancel_timer\",\"ok\":true,\"timer_active\":false}");
    }

    if (cmd == "wifi_list") {
        auto               nets = wifi_.list();
        std::ostringstream oss;
        oss << "{\"type\":\"wifi_list\",\"networks\":[";
        for (size_t i = 0; i < nets.size(); ++i) {
            if (i > 0) oss << ",";
            oss << "{\"ssid\":" << json::quote(nets[i].ssid)
                << ",\"has_password\":" << (nets[i].has_password ? "true" : "false") << "}";
        }
        oss << "],\"count\":" << nets.size() << ",\"max_networks\":" << wifi_.maxNetworks() << "}";
        return emit(oss.str());
    }

    if (cmd == "wifi_add") {
        std::string ssid;
        std::string password;
        if (!req.getString("ssid", ssid)) {
            return emit(buildErrorAck(cmd, "Missing 'ssid' string"));
        }
        req.getString("password", password);  // optional for open networks

        std::string err;
        if (!wifi_.add(ssid, password, &err)) {
            return emit(buildErrorAck(cmd, err));
        }
        return emit("{\"type\":\"ack\",\"cmd\":\"wifi_add\",\"ok\":true,\"ssid\":"
                    + json::quote(ssid) + ",\"saved_wifi_count\":" + std::to_string(wifi_.count())
                    + "}");
    }

    if (cmd == "wifi_remove") {
        std::string ssid;
        if (!req.getString("ssid", ssid) || ssid.empty()) {
            return emit(buildErrorAck(cmd, "Missing 'ssid' string"));
        }
        std::string err;
        if (!wifi_.remove(ssid, &err)) {
            return emit(buildErrorAck(cmd, err));
        }
        return emit("{\"type\":\"ack\",\"cmd\":\"wifi_remove\",\"ok\":true,\"ssid\":"
                    + json::quote(ssid) + ",\"saved_wifi_count\":" + std::to_string(wifi_.count())
                    + "}");
    }

    if (cmd == "set_settings") {
        // Validate string enums & hex colors upfront so settings apply atomically
        FontStyle   parsed_font = ui_.fontStyle();
        bool        has_font    = false;
        std::string font_str;
        if (req.hasKey("font_style")) {
            if (!req.getString("font_style", font_str) || !parseFontStyle(font_str, parsed_font)) {
                return emit(
                    buildErrorAck(cmd, "Invalid font_style; expected rounded|geometric|mono|editorial"));
            }
            has_font = true;
        }

        std::string col_gemma;
        std::string col_gemini;
        std::string col_ag;
        uint32_t    rgb_check = 0;

        bool has_col_gemma = req.hasKey("color_gemma");
        if (has_col_gemma) {
            if (!req.getString("color_gemma", col_gemma) || !config::parseHexColor(col_gemma, rgb_check)) {
                return emit(buildErrorAck(cmd, "Invalid color_gemma hex (#RRGGBB)"));
            }
        }
        bool has_col_gemini = req.hasKey("color_gemini");
        if (has_col_gemini) {
            if (!req.getString("color_gemini", col_gemini) || !config::parseHexColor(col_gemini, rgb_check)) {
                return emit(buildErrorAck(cmd, "Invalid color_gemini hex (#RRGGBB)"));
            }
        }
        bool has_col_ag = req.hasKey("color_antigravity");
        if (has_col_ag) {
            if (!req.getString("color_antigravity", col_ag) || !config::parseHexColor(col_ag, rgb_check)) {
                return emit(buildErrorAck(cmd, "Invalid color_antigravity hex (#RRGGBB)"));
            }
        }

        int64_t val = 0;
        if (req.getInt("sleep_timeout_sec", val)) {
            if (val < 0) val = 0;
            power_.setSleepTimeoutSec(static_cast<uint32_t>(val));
        }
        if (req.getInt("card_timeout_sec", val)) {
            if (val < 0) val = 0;
            ui_.setCardTimeoutSec(static_cast<uint32_t>(val));
        }
        if (req.getInt("brightness_pct", val)) {
            if (val < 0) val = 0;
            if (val > 100) val = 100;
            power_.setActiveBrightnessPct(static_cast<uint8_t>(val));
        }
        if (has_font) {
            ui_.setFontStyle(parsed_font);
        }
        if (has_col_gemma) {
            ui_.setModeColor(BrainMode::Gemma, col_gemma);
        }
        if (has_col_gemini) {
            ui_.setModeColor(BrainMode::Gemini, col_gemini);
        }
        if (has_col_ag) {
            ui_.setModeColor(BrainMode::Antigravity, col_ag);
        }

        power_.recordActivity(now_ms, wake_reason);
        ui_.render();

        if (logger_ != nullptr) {
            logger_->info("PROTO", "Applied quick settings update");
        }
        return emit("{\"type\":\"ack\",\"cmd\":\"set_settings\",\"ok\":true}");
    }

    if (cmd == "wake") {
        power_.wake(now_ms, wake_reason);
        ui_.render();
        return emit("{\"type\":\"ack\",\"cmd\":\"wake\",\"ok\":true,\"sleeping\":false}");
    }

    if (cmd == "sleep") {
        power_.sleepNow(now_ms);
        return emit("{\"type\":\"ack\",\"cmd\":\"sleep\",\"ok\":true,\"sleeping\":true}");
    }

    if (cmd == "reboot") {
        std::string reason = "user_requested";
        req.getString("reason", reason);
        if (reason.empty()) {
            reason = "user_requested";
        }
        if (logger_ != nullptr) {
            logger_->warn("PROTO", "Remote reboot requested (reason=" + reason + ")");
        }
        std::string ack = "{\"type\":\"ack\",\"cmd\":\"reboot\",\"ok\":true,\"reason\":"
                          + json::quote(reason) + "}";
        // Emit ACK before invoking hardware reboot so peer receives confirmation!
        emit(ack);
        sys_.reboot(reason);
        return ack;
    }

    if (cmd == "shutdown") {
        std::string reason = "user_requested";
        req.getString("reason", reason);
        if (reason.empty()) {
            reason = "user_requested";
        }
        if (logger_ != nullptr) {
            logger_->warn("PROTO", "Remote shutdown requested (reason=" + reason + ")");
        }
        std::string ack = "{\"type\":\"ack\",\"cmd\":\"shutdown\",\"ok\":true,\"reason\":"
                          + json::quote(reason) + "}";
        // Emit ACK before invoking hardware power-off so peer receives confirmation!
        emit(ack);
        sys_.shutdown(reason);
        return ack;
    }

    return emit(buildErrorAck(cmd, "Unknown command '" + cmd + "'"));
}

}  // namespace lyra
