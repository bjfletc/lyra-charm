#include "lyra_wifi_store.hpp"

#include <algorithm>
#include <cstdlib>

namespace lyra {

LyraWifiStore::LyraWifiStore(IStorageHal& storage, LyraLogger* logger)
    : storage_(storage), logger_(logger) {}

bool LyraWifiStore::validateSsid(const std::string& ssid, std::string* error_out) {
    if (ssid.empty()) {
        if (error_out != nullptr) *error_out = "SSID cannot be empty";
        return false;
    }
    if (ssid.size() > config::MAX_WIFI_SSID_LEN) {
        if (error_out != nullptr) *error_out = "SSID exceeds 32 bytes";
        return false;
    }
    return true;
}

bool LyraWifiStore::validatePassword(const std::string& password, std::string* error_out) {
    if (password.size() > config::MAX_WIFI_PASSWORD_LEN) {
        if (error_out != nullptr) *error_out = "Password exceeds 63 bytes";
        return false;
    }
    return true;
}

bool LyraWifiStore::load() {
    entries_.clear();
    std::string count_str;
    if (!storage_.getString(NVS_NAMESPACE, NVS_COUNT_KEY, count_str)) {
        return true;  // Empty store on first boot is valid
    }

    int count_val = std::atoi(count_str.c_str());
    if (count_val < 0) count_val = 0;
    size_t n = std::min<size_t>(static_cast<size_t>(count_val), config::MAX_WIFI_NETWORKS);

    for (size_t i = 0; i < n; ++i) {
        std::string ssid;
        std::string pass;
        std::string ssid_key = "ssid_" + std::to_string(i);
        std::string pass_key = "pass_" + std::to_string(i);
        if (storage_.getString(NVS_NAMESPACE, ssid_key, ssid) && !ssid.empty()) {
            storage_.getString(NVS_NAMESPACE, pass_key, pass);
            entries_.push_back(Credential{ssid, pass});
        }
    }

    if (logger_ != nullptr) {
        logger_->info("WIFI", "Loaded " + std::to_string(entries_.size()) + " saved Wi-Fi networks");
    }
    return true;
}

bool LyraWifiStore::save() {
    bool ok = true;
    for (size_t i = 0; i < config::MAX_WIFI_NETWORKS; ++i) {
        std::string ssid_key = "ssid_" + std::to_string(i);
        std::string pass_key = "pass_" + std::to_string(i);
        if (i < entries_.size()) {
            ok = storage_.setString(NVS_NAMESPACE, ssid_key, entries_[i].ssid) && ok;
            ok = storage_.setString(NVS_NAMESPACE, pass_key, entries_[i].password) && ok;
        } else {
            storage_.removeKey(NVS_NAMESPACE, ssid_key);
            storage_.removeKey(NVS_NAMESPACE, pass_key);
        }
    }
    ok = storage_.setString(NVS_NAMESPACE, NVS_COUNT_KEY, std::to_string(entries_.size())) && ok;
    return ok;
}

bool LyraWifiStore::add(const std::string& ssid, const std::string& password, std::string* error_out) {
    if (!validateSsid(ssid, error_out)) {
        return false;
    }
    if (!validatePassword(password, error_out)) {
        return false;
    }

    for (auto& entry : entries_) {
        if (entry.ssid == ssid) {
            std::string prev_password = entry.password;
            entry.password            = password;
            bool persisted            = save();
            if (!persisted) {
                entry.password = prev_password;
                if (error_out != nullptr) {
                    *error_out = "Failed to persist Wi-Fi store";
                }
                return false;
            }
            if (logger_ != nullptr) {
                logger_->info("WIFI", "Updated credentials for SSID '" + ssid + "' (password redacted)");
            }
            return true;
        }
    }

    if (entries_.size() >= config::MAX_WIFI_NETWORKS) {
        if (error_out != nullptr) {
            *error_out = "Wi-Fi store full (max 8 networks)";
        }
        if (logger_ != nullptr) {
            logger_->warn("WIFI", "Cannot add '" + ssid + "': store full (max 8)");
        }
        return false;
    }

    entries_.push_back(Credential{ssid, password});
    bool persisted = save();
    if (!persisted) {
        entries_.pop_back();
        if (error_out != nullptr) {
            *error_out = "Failed to persist Wi-Fi store";
        }
        return false;
    }
    if (logger_ != nullptr) {
        logger_->info("WIFI", "Saved SSID '" + ssid + "' (total=" + std::to_string(entries_.size()) + ")");
    }
    return true;
}

bool LyraWifiStore::remove(const std::string& ssid, std::string* error_out) {
    auto it = std::find_if(entries_.begin(), entries_.end(), [&](const Credential& c) {
        return c.ssid == ssid;
    });
    if (it == entries_.end()) {
        if (error_out != nullptr) {
            *error_out = "SSID not found";
        }
        return false;
    }

    size_t     idx     = static_cast<size_t>(it - entries_.begin());
    Credential removed = *it;
    entries_.erase(it);
    bool persisted = save();
    if (!persisted) {
        entries_.insert(entries_.begin() + static_cast<std::ptrdiff_t>(idx), removed);
        if (error_out != nullptr) {
            *error_out = "Failed to persist Wi-Fi store";
        }
        return false;
    }
    if (logger_ != nullptr) {
        logger_->info("WIFI", "Removed SSID '" + ssid + "' (total=" + std::to_string(entries_.size()) + ")");
    }
    return true;
}

std::vector<WifiNetworkInfo> LyraWifiStore::list() const {
    std::vector<WifiNetworkInfo> out;
    out.reserve(entries_.size());
    for (const auto& entry : entries_) {
        out.push_back(WifiNetworkInfo{entry.ssid, !entry.password.empty()});
    }
    return out;
}

bool LyraWifiStore::getPasswordForStation(const std::string& ssid, std::string& password_out) const {
    for (const auto& entry : entries_) {
        if (entry.ssid == ssid) {
            password_out = entry.password;
            return true;
        }
    }
    return false;
}

bool LyraWifiStore::contains(const std::string& ssid) const {
    for (const auto& entry : entries_) {
        if (entry.ssid == ssid) {
            return true;
        }
    }
    return false;
}

bool seed_default_wifi(LyraWifiStore& store,
                       const char* ssid,
                       const char* password,
                       LyraLogger* logger) {
    if (ssid == nullptr || ssid[0] == '\0') {
        return false;
    }
    std::string ssid_str(ssid);
    if (store.contains(ssid_str)) {
        if (logger != nullptr) {
            logger->debug("WIFI", "Default SSID '" + ssid_str + "' already saved; skipping seed");
        }
        return false;
    }

    std::string pass_str = (password != nullptr) ? std::string(password) : std::string();
    std::string err;
    bool        ok = store.add(ssid_str, pass_str, &err);
    if (logger != nullptr) {
        if (ok) {
            logger->info("WIFI",
                         "Seeded first-boot default Wi-Fi SSID '" + ssid_str
                             + "' (password redacted)");
        } else {
            logger->warn("WIFI",
                         "Failed to seed default Wi-Fi SSID '" + ssid_str + "': " + err);
        }
    }
    return ok;
}

size_t seed_default_wifis(LyraWifiStore& store,
                          const DefaultWifiEntry* entries,
                          size_t count,
                          LyraLogger* logger) {
    if (entries == nullptr || count == 0) {
        return 0;
    }
    size_t added = 0;
    for (size_t i = 0; i < count; ++i) {
        if (seed_default_wifi(store, entries[i].ssid, entries[i].password, logger)) {
            ++added;
        }
    }
    return added;
}

}  // namespace lyra
