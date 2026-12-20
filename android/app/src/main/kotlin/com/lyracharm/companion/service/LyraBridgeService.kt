package com.lyracharm.companion.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.bluetooth.BluetoothManager
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import com.lyracharm.companion.LyraApplication
import com.lyracharm.companion.MainActivity
import com.lyracharm.companion.R
import com.lyracharm.companion.logging.LyraLogger
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

data class PixelRelayReadiness(
    val bluetoothEnabled: Boolean = true,
    val internetAvailable: Boolean = true,
    val uplinkLabel: String = "5G / Wi-Fi Ready",
    val tetheringHint: String = "BLE 5.0 Bridge Ready",
    val isCellularOnly: Boolean = false,
    val batteryUnrestricted: Boolean = false
) {
    val isReady: Boolean get() = bluetoothEnabled && internetAvailable
}

/**
 * Foreground Service (`FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE`) that keeps the process-wide
 * [LyraRelayRuntime] BLE 5.0 connection, 15s bridge availability poller, and automatic off-Wi-Fi
 * 5G ↔ BLE voice relay alive while the phone is locked or MainActivity is closed.
 */
class LyraBridgeService : Service() {

    override fun onCreate() {
        super.onCreate()
        ensureChannel(this)
        refreshReadiness(applicationContext)
        LyraLogger.shared.i(TAG, "LyraBridgeService created")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        refreshReadiness(applicationContext)
        (application as? LyraApplication)?.relayRuntime?.ensureStarted(autoConnect = true)

        when (intent?.action) {
            ACTION_STOP -> {
                LyraLogger.shared.i(TAG, "Stopping Pixel 5G ↔ BLE relay foreground service")
                _isRunning.value = false
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            else -> {
                val modeLabel = intent?.getStringExtra(EXTRA_MODE_LABEL) ?: "Gemini AI Pro"
                val isActiveRelay = intent?.getBooleanExtra(EXTRA_IS_ACTIVE_RELAY, false)
                    ?: ((application as? LyraApplication)?.relayRuntime?.bridgeActive?.value == true)
                val isConnected = intent?.getBooleanExtra(EXTRA_IS_CONNECTED, true) ?: true

                _activeRelayLabel.value = modeLabel
                val notification = buildNotification(
                    context = this,
                    modeLabel = modeLabel,
                    isActiveRelay = isActiveRelay,
                    isConnected = isConnected,
                    uplinkLabel = _readiness.value.uplinkLabel
                )
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                    startForeground(
                        NOTIFICATION_ID,
                        notification,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE
                    )
                } else {
                    startForeground(NOTIFICATION_ID, notification)
                }
                _isRunning.value = true
                LyraLogger.shared.i(
                    TAG,
                    if (isActiveRelay) {
                        "5G ↔ BLE Bridge active ($modeLabel · uplink=${_readiness.value.uplinkLabel})"
                    } else {
                        "Lyra Charm Connected · Standby foreground service active (auto-5G ready)"
                    }
                )
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        _isRunning.value = false
        LyraLogger.shared.i(TAG, "LyraBridgeService destroyed")
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val TAG = "BridgeSvc"
        private const val CHANNEL_ID = "lyra_bridge_channel"
        private const val NOTIFICATION_ID = 4107

        const val ACTION_START = "com.lyracharm.companion.action.START_BRIDGE"
        const val ACTION_STOP = "com.lyracharm.companion.action.STOP_BRIDGE"
        const val EXTRA_MODE_LABEL = "extra_mode_label"
        const val EXTRA_IS_ACTIVE_RELAY = "extra_is_active_relay"
        const val EXTRA_IS_CONNECTED = "extra_is_connected"

        private val _isRunning = MutableStateFlow(false)
        val isRunning: StateFlow<Boolean> = _isRunning.asStateFlow()

        private val _activeRelayLabel = MutableStateFlow("Gemini AI Pro")
        val activeRelayLabel: StateFlow<String> = _activeRelayLabel.asStateFlow()

        private val _readiness = MutableStateFlow(PixelRelayReadiness())
        val readiness: StateFlow<PixelRelayReadiness> = _readiness.asStateFlow()

        private fun ensureChannel(context: Context) {
            val manager = context.getSystemService(NotificationManager::class.java) ?: return
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Lyra Charm 5G Relay",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Keeps the BLE 5.0 connection & 5G relay alive while your phone is locked"
            }
            manager.createNotificationChannel(channel)
        }

        internal fun buildNotification(
            context: Context,
            modeLabel: String,
            isActiveRelay: Boolean,
            isConnected: Boolean,
            uplinkLabel: String
        ): Notification {
            val launchIntent = Intent(context, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP
            }
            val pendingIntent = PendingIntent.getActivity(
                context,
                0,
                launchIntent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            )
            val title = when {
                isActiveRelay -> "Lyra 5G ↔ BLE Relay Active"
                isConnected -> "Lyra Charm Connected · Standby"
                else -> "Lyra Charm · Standby"
            }
            val text = if (isActiveRelay) {
                "Bridging $modeLabel · $uplinkLabel"
            } else {
                "Auto-switches to 5G when off Wi-Fi"
            }
            return NotificationCompat.Builder(context, CHANNEL_ID)
                .setSmallIcon(R.mipmap.ic_launcher)
                .setContentTitle(title)
                .setContentText(text)
                .setOngoing(true)
                .setSilent(true)
                .setContentIntent(pendingIntent)
                .build()
        }

        fun inspectReadiness(context: Context): PixelRelayReadiness {
            val btManager = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
            val btEnabled = runCatching { btManager?.adapter?.isEnabled == true }.getOrDefault(false)

            val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            val caps = runCatching { cm?.getNetworkCapabilities(cm.activeNetwork) }.getOrNull()
            val hasInternet = caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true
            val hasWifi = caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
            val hasCellular = caps?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true
            val hasBtPan = caps?.hasTransport(NetworkCapabilities.TRANSPORT_BLUETOOTH) == true

            val pm = context.getSystemService(Context.POWER_SERVICE) as? PowerManager
            val batteryUnrestricted = runCatching {
                pm?.isIgnoringBatteryOptimizations(context.packageName) == true
            }.getOrDefault(false)

            val uplink = when {
                !hasInternet -> "No Internet Uplink"
                hasWifi && hasCellular -> "Wi-Fi + 5G Ready"
                hasWifi -> "Wi-Fi Uplink Ready"
                hasCellular -> "5G Cellular Ready"
                else -> "Internet Ready"
            }

            val tetherHint = when {
                !btEnabled -> "Turn on Pixel Bluetooth"
                hasBtPan -> "BT Tethering + BLE Bridge"
                else -> "BLE 5.0 Bridge Ready"
            }

            return PixelRelayReadiness(
                bluetoothEnabled = btEnabled,
                internetAvailable = hasInternet,
                uplinkLabel = uplink,
                tetheringHint = tetherHint,
                isCellularOnly = hasCellular && !hasWifi,
                batteryUnrestricted = batteryUnrestricted
            )
        }

        fun isCellularOnly(context: Context): Boolean {
            val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            val caps = runCatching { cm?.getNetworkCapabilities(cm.activeNetwork) }.getOrNull()
            val hasWifi = caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
            val hasCellular = caps?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true
            return hasCellular && !hasWifi
        }

        fun refreshReadiness(context: Context): PixelRelayReadiness {
            val snapshot = inspectReadiness(context)
            _readiness.value = snapshot
            return snapshot
        }

        fun start(
            context: Context,
            modeLabel: String,
            isActiveRelay: Boolean = false,
            isConnected: Boolean = true
        ) {
            refreshReadiness(context)
            val intent = Intent(context, LyraBridgeService::class.java).apply {
                action = ACTION_START
                putExtra(EXTRA_MODE_LABEL, modeLabel)
                putExtra(EXTRA_IS_ACTIVE_RELAY, isActiveRelay)
                putExtra(EXTRA_IS_CONNECTED, isConnected)
            }
            context.startForegroundService(intent)
        }

        fun sync(
            context: Context,
            shouldRun: Boolean,
            isActiveRelay: Boolean,
            isConnected: Boolean,
            modeLabel: String
        ) {
            if (!shouldRun) {
                if (_isRunning.value) {
                    runCatching { stop(context) }
                }
                return
            }
            if (_isRunning.value) {
                updateNotificationInPlace(context, modeLabel, isActiveRelay, isConnected)
            } else {
                runCatching { start(context, modeLabel, isActiveRelay, isConnected) }
                    .onFailure { err ->
                        LyraLogger.shared.w(TAG, "Foreground service start notice: ${err.message}")
                    }
            }
        }

        fun updateIfRunning(
            context: Context,
            shouldRun: Boolean,
            isActiveRelay: Boolean,
            isConnected: Boolean,
            modeLabel: String
        ) {
            if (!shouldRun) {
                if (_isRunning.value) {
                    runCatching { stop(context) }
                }
                return
            }
            if (_isRunning.value) {
                updateNotificationInPlace(context, modeLabel, isActiveRelay, isConnected)
            }
        }

        private fun updateNotificationInPlace(
            context: Context,
            modeLabel: String,
            isActiveRelay: Boolean,
            isConnected: Boolean
        ) {
            val readiness = refreshReadiness(context)
            ensureChannel(context)
            val notification = buildNotification(
                context = context,
                modeLabel = modeLabel,
                isActiveRelay = isActiveRelay,
                isConnected = isConnected,
                uplinkLabel = readiness.uplinkLabel
            )
            runCatching {
                context.getSystemService(NotificationManager::class.java)
                    ?.notify(NOTIFICATION_ID, notification)
            }
        }

        fun stop(context: Context) {
            val intent = Intent(context, LyraBridgeService::class.java).apply {
                action = ACTION_STOP
            }
            context.startService(intent)
        }
    }
}
