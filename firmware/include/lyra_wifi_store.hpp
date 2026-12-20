#pragma once

#include <cstddef>
#include <string>
#include <vector>

#include "lyra_config.hpp"
#include "lyra_hal.hpp"
#include "lyra_logger.hpp"

namespace lyra {

struct WifiNetworkInfo {
    std::string ssid;
    bool        has_password = false;
};

class LyraWifiStore {
public:
    static constexpr const char* NVS_NAMESPACE = "lyra_wifi";
    static constexpr const char* NVS_COUNT_KEY = "count";

    LyraWifiStore(IStorageHal& storage, LyraLogger* logger = nullptr);

    bool load();
    bool save();

    // Adds a new network or updates password in-place if SSID already exists.
    bool add(const std::string& ssid, const std::string& password, std::string* error_out = nullptr);

    // Removes network matching SSID; returns false if not found.
    bool remove(const std::string& ssid, std::string* error_out = nullptr);

    // Returns redacted list (never contains raw passwords).
    std::vector<WifiNetworkInfo> list() const;

    // Internal lookup for ESP32 Wi-Fi station connection (not exposed via protocol).
    bool getPasswordForStation(const std::string& ssid, std::string& password_out) const;

    size_t count() const { return entries_.size(); }
    size_t maxNetworks() const { return config::MAX_WIFI_NETWORKS; }
    bool   contains(const std::string& ssid) const;

private:
    struct Credential {
        std::string ssid;
        std::string password;
    };

    static bool validateSsid(const std::string& ssid, std::string* error_out);
    static bool validatePassword(const std::string& password, std::string* error_out);

    IStorageHal&            storage_;
    LyraLogger*             logger_ = nullptr;
    std::vector<Credential> entries_;
};

using WifiStore = LyraWifiStore;

struct DefaultWifiEntry {
    const char* ssid     = nullptr;
    const char* password = nullptr;
};

// First-boot helper: seeds a default Wi-Fi network into NVS only when `ssid`
// is non-empty and not already present in the store (preserving user edits).
// Supports both WPA/WPA2 networks and open networks (empty password "").
// Returns true if a new default network was added, false if skipped or invalid.
bool seed_default_wifi(LyraWifiStore& store,
                       const char* ssid,
                       const char* password,
                       LyraLogger* logger = nullptr);

// Seeds a prioritized list of default Wi-Fi networks on first boot.
// Returns the number of newly added networks.
size_t seed_default_wifis(LyraWifiStore& store,
                          const DefaultWifiEntry* entries,
                          size_t count,
                          LyraLogger* logger = nullptr);

}  // namespace lyra
