package com.lyracharm.companion

import android.app.Application
import com.lyracharm.companion.bluetooth.RealLyraBleTransport
import com.lyracharm.companion.logging.LyraLogger
import com.lyracharm.companion.network.HttpBridgeStatusFetcher
import com.lyracharm.companion.service.LyraBridgeService
import com.lyracharm.companion.service.LyraRelayRuntime

class LyraApplication : Application() {

    lateinit var relayRuntime: LyraRelayRuntime
        private set

    override fun onCreate() {
        super.onCreate()
        val prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
        val initialAutoRelay = prefs.getBoolean(KEY_AUTO_RELAY_ENABLED, true)

        relayRuntime = LyraRelayRuntime(
            transport = RealLyraBleTransport(
                context = applicationContext,
                logger = LyraLogger.shared
            ),
            bridgeFetcher = HttpBridgeStatusFetcher(
                isOnCellularOnly = { LyraBridgeService.isCellularOnly(applicationContext) }
            ),
            logger = LyraLogger.shared,
            initialAutoRelayEnabled = initialAutoRelay,
            onAutoRelayEnabledChanged = { enabled ->
                prefs.edit().putBoolean(KEY_AUTO_RELAY_ENABLED, enabled).apply()
            },
            onServiceStateChanged = { shouldRun, isActiveRelay, isConnected, modeLabel ->
                LyraBridgeService.updateIfRunning(
                    context = applicationContext,
                    shouldRun = shouldRun,
                    isActiveRelay = isActiveRelay,
                    isConnected = isConnected,
                    modeLabel = modeLabel
                )
            }
        )
    }

    companion object {
        const val PREFS_NAME = "lyra_companion_prefs"
        const val KEY_AUTO_RELAY_ENABLED = "auto_relay_enabled"
    }
}
