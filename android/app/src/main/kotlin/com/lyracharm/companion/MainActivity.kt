package com.lyracharm.companion

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.core.content.ContextCompat
import com.lyracharm.companion.bluetooth.RealLyraBleTransport
import com.lyracharm.companion.logging.LyraLogger
import com.lyracharm.companion.network.HttpBridgeStatusFetcher
import com.lyracharm.companion.service.LyraBridgeService
import com.lyracharm.companion.theme.LyraTheme
import com.lyracharm.companion.ui.LyraApp
import com.lyracharm.companion.ui.LyraViewModel

class MainActivity : ComponentActivity() {

    private val prefs by lazy {
        applicationContext.getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
    }

    private val viewModel: LyraViewModel by viewModels {
        LyraViewModel.factory(
            transport = RealLyraBleTransport(
                context = applicationContext,
                logger = LyraLogger.shared
            ),
            logger = LyraLogger.shared,
            bridgeFetcher = HttpBridgeStatusFetcher(
                isOnCellularOnly = { LyraBridgeService.isCellularOnly(applicationContext) }
            ),
            enableBridgePolling = true,
            initialAutoRelayEnabled = prefs.getBoolean(KEY_AUTO_RELAY_ENABLED, true),
            onAutoRelayEnabledChanged = { enabled ->
                prefs.edit().putBoolean(KEY_AUTO_RELAY_ENABLED, enabled).apply()
            }
        )
    }

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { results ->
        val granted = results.values.all { it }
        LyraLogger.shared.i(
            "Permissions",
            if (granted) "BLE permissions granted" else "Some BLE permissions were declined: $results"
        )
        if (granted) {
            viewModel.connect()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.parseColor("#090B14")),
            navigationBarStyle = SystemBarStyle.dark(Color.parseColor("#111526"))
        )
        requestBlePermissions()
        viewModel.updateRelayReadiness(LyraBridgeService.refreshReadiness(applicationContext))

        setContent {
            LyraTheme {
                LyraApp(
                    viewModel = viewModel,
                    onRequestBlePermissions = ::requestBlePermissions,
                    onToggleBridgeService = { enable, modeLabel ->
                        viewModel.updateRelayReadiness(LyraBridgeService.refreshReadiness(applicationContext))
                        runCatching {
                            if (enable) {
                                LyraBridgeService.start(this, modeLabel)
                            } else {
                                LyraBridgeService.stop(this)
                            }
                        }.onFailure { err ->
                            LyraLogger.shared.w("BridgeSvc", "Foreground service notice: ${err.message}")
                        }
                    }
                )
            }
        }
    }

    override fun onResume() {
        super.onResume()
        viewModel.updateRelayReadiness(LyraBridgeService.refreshReadiness(applicationContext))
    }

    private fun requestBlePermissions() {
        val perms = buildList {
            add(Manifest.permission.BLUETOOTH_SCAN)
            add(Manifest.permission.BLUETOOTH_CONNECT)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                add(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
        val missing = perms.filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isNotEmpty()) {
            permissionLauncher.launch(missing.toTypedArray())
        }
    }

    companion object {
        private const val PREFS_NAME = "lyra_companion_prefs"
        private const val KEY_AUTO_RELAY_ENABLED = "auto_relay_enabled"
    }
}
