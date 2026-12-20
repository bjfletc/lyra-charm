package com.lyracharm.companion

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.core.content.ContextCompat
import com.lyracharm.companion.logging.LyraLogger
import com.lyracharm.companion.service.LyraBridgeService
import com.lyracharm.companion.theme.LyraTheme
import com.lyracharm.companion.ui.LyraApp
import com.lyracharm.companion.ui.LyraViewModel

class MainActivity : ComponentActivity() {

    private val viewModel: LyraViewModel by viewModels {
        val runtime = (application as LyraApplication).relayRuntime
        LyraViewModel.factory(
            transport = runtime.transport,
            logger = LyraLogger.shared,
            closeTransportOnClear = false,
            relayRuntime = runtime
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
                    onSyncBridgeService = { shouldRun, isActiveRelay, isConnected, modeLabel ->
                        viewModel.updateRelayReadiness(LyraBridgeService.refreshReadiness(applicationContext))
                        LyraBridgeService.sync(
                            context = this,
                            shouldRun = shouldRun,
                            isActiveRelay = isActiveRelay,
                            isConnected = isConnected,
                            modeLabel = modeLabel
                        )
                    },
                    onRequestBatteryUnrestricted = ::requestIgnoreBatteryOptimizations
                )
            }
        }
    }

    override fun onResume() {
        super.onResume()
        viewModel.updateRelayReadiness(LyraBridgeService.refreshReadiness(applicationContext))
    }

    @SuppressLint("BatteryLife")
    private fun requestIgnoreBatteryOptimizations() {
        val directIntent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
            data = Uri.parse("package:$packageName")
        }
        runCatching {
            startActivity(directIntent)
        }.onFailure {
            runCatching {
                startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            }.onFailure { err ->
                LyraLogger.shared.w("Battery", "Could not open battery optimization settings: ${err.message}")
            }
        }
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
}
