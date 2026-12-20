#pragma once

#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

#include "lyra_audio.hpp"
#include "lyra_battery.hpp"
#include "lyra_config.hpp"
#include "lyra_hal.hpp"
#include "lyra_logger.hpp"
#include "lyra_power.hpp"
#include "lyra_ui.hpp"
#include "lyra_wifi_store.hpp"

namespace lyra {

namespace json {

struct Value {
    enum class Type : uint8_t {
        Null,
        Bool,
        Int,
        Double,
        String,
        Array,
        Object
    };

    Type                         type       = Type::Null;
    bool                         bool_val   = false;
    int64_t                      int_val    = 0;
    double                       double_val = 0.0;
    std::string                  str_val;
    std::vector<Value>           array_val;
    std::map<std::string, Value> object_val;

    bool isNull() const { return type == Type::Null; }
    bool isBool() const { return type == Type::Bool; }
    bool isInt() const { return type == Type::Int; }
    bool isNumber() const { return type == Type::Int || type == Type::Double; }
    bool isString() const { return type == Type::String; }
    bool isArray() const { return type == Type::Array; }
    bool isObject() const { return type == Type::Object; }

    bool         hasKey(const std::string& key) const;
    const Value* get(const std::string& key) const;
    bool         getString(const std::string& key, std::string& out) const;
    bool         getInt(const std::string& key, int64_t& out) const;
    bool         getBool(const std::string& key, bool& out) const;
};

bool        parse(const std::string& input, Value& out, std::string* error_out = nullptr);
std::string escape(const std::string& raw);
std::string quote(const std::string& raw);

}  // namespace json

enum class CommandSource : uint8_t {
    UsbSerial = 0,
    BleGatt   = 1,
    Internal  = 2
};

class LyraProtocol {
public:
    using ResponseSink = std::function<void(const std::string&)>;

    LyraProtocol(ISystemHal& sys,
                 LyraBattery& battery,
                 LyraPower& power,
                 LyraWifiStore& wifi,
                 LyraAudio& audio,
                 LyraUi& ui,
                 LyraLogger* logger = nullptr);

    void attachTransports(IBleTransport* ble, IUsbSerialTransport* usb);

    // Parses and dispatches a single JSON command line.
    // Returns the serialized JSON response (without trailing newline).
    // If response_sink is provided, it is invoked BEFORE hardware actions like reboot().
    std::string handleCommandLine(const std::string& json_line,
                                  CommandSource source = CommandSource::Internal,
                                  ResponseSink response_sink = nullptr);

    // Feeds raw chunked bytes (e.g. from USB-C CDC or BLE GATT writes) and dispatches on '\n'.
    void feedStreamBytes(const std::string& chunk, CommandSource source);

    // Serializes full telemetry status matching shared/protocol.json telemetry_status_fields.
    std::string buildStatusJson() const;

    // Pushes current status telemetry over connected BLE/USB transports.
    void broadcastTelemetry();

    void        setFirmwareVersion(const std::string& version) { firmware_version_ = version; }
    std::string firmwareVersion() const { return firmware_version_; }

private:
    static std::string buildErrorAck(const std::string& cmd, const std::string& error);

    ISystemHal&          sys_;
    LyraBattery&         battery_;
    LyraPower&           power_;
    LyraWifiStore&       wifi_;
    LyraAudio&           audio_;
    LyraUi&              ui_;
    LyraLogger*          logger_ = nullptr;
    IBleTransport*       ble_    = nullptr;
    IUsbSerialTransport* usb_    = nullptr;
    std::string          firmware_version_ = config::FIRMWARE_DEFAULT_VERSION;
    std::string          usb_rx_buffer_;
    std::string          ble_rx_buffer_;
};

}  // namespace lyra
