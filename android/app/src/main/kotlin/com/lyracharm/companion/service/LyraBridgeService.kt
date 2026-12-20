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
import androidx.core.app.NotificationCompat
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
    val isCellularOnly: Boolean = false
) {
    val isReady: Boolean get() = bluetoothEnabled && internetAvailable
}

/**
 * Foreground Service scaffold that keeps the Pixel 5G ↔ BLE relay alive for
 * Gemini AI Pro Live Voice ("Ursa") and Antigravity remote agentic tasks.
 *
 * Because the ESP32-S3 uses BLE 5.0 (not Classic Bluetooth PAN), this service
 * bridges the Lyra Charm directly to the Pixel's 5G / Wi-Fi uplink over BLE GATT
 * automatically (alongside Android system Bluetooth tethering).
 */
class LyraBridgeService : Service() {

    override fun onCreate() {
        super.onCreate()
        ensureChannel()
        refreshReadiness(applicationContext)
        LyraLogger.shared.i(TAG, "LyraBridgeService created")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        refreshReadiness(applicationContext)
        when (intent?.action) {
            ACTION_STOP -> {
                LyraLogger.shared.i(TAG, "Stopping Pixel 5G ↔ BLE relay bridge")
                _isRunning.value = false
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            else -> {
                val modeLabel = intent?.getStringExtra(EXTRA_MODE_LABEL) ?: "Gemini AI Pro · Ursa"
                _activeRelayLabel.value = modeLabel
                val notification = buildNotification(modeLabel)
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
                    "5G ↔ BLE Bridge active ($modeLabel · uplink=${_readiness.value.uplinkLabel})"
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

    private fun ensureChannel() {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Lyra Charm 5G Relay",
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = "Keeps the Pixel 5G ↔ BLE bridge alive for Gemini Live & Antigravity"
        }
        manager.createNotificationChannel(channel)
    }

    private fun buildNotification(modeLabel: String): Notification {
        val launchIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP
        }
        val pendingIntent = PendingIntent.getActivity(
            this,
            0,
            launchIntent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle("Lyra Charm 5G ↔ BLE Bridge Active")
            .setContentText("$modeLabel · ${_readiness.value.uplinkLabel}")
            .setOngoing(true)
            .setContentIntent(pendingIntent)
            .build()
    }

    companion object {
        private const val TAG = "BridgeSvc"
        private const val CHANNEL_ID = "lyra_bridge_channel"
        private const val NOTIFICATION_ID = 4107

        const val ACTION_START = "com.lyracharm.companion.action.START_BRIDGE"
        const val ACTION_STOP = "com.lyracharm.companion.action.STOP_BRIDGE"
        const val EXTRA_MODE_LABEL = "extra_mode_label"

        private val _isRunning = MutableStateFlow(false)
        val isRunning: StateFlow<Boolean> = _isRunning.asStateFlow()

        private val _activeRelayLabel = MutableStateFlow("Gemini AI Pro · Ursa")
        val activeRelayLabel: StateFlow<String> = _activeRelayLabel.asStateFlow()

        private val _readiness = MutableStateFlow(PixelRelayReadiness())
        val readiness: StateFlow<PixelRelayReadiness> = _readiness.asStateFlow()

        fun inspectReadiness(context: Context): PixelRelayReadiness {
            val btManager = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
            val btEnabled = runCatching { btManager?.adapter?.isEnabled == true }.getOrDefault(false)

            val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            val caps = runCatching { cm?.getNetworkCapabilities(cm.activeNetwork) }.getOrNull()
            val hasInternet = caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true
            val hasWifi = caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
            val hasCellular = caps?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true
            val hasBtPan = caps?.hasTransport(NetworkCapabilities.TRANSPORT_BLUETOOTH) == true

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
                isCellularOnly = hasCellular && !hasWifi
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

        fun start(context: Context, modeLabel: String) {
            refreshReadiness(context)
            val intent = Intent(context, LyraBridgeService::class.java).apply {
                action = ACTION_START
                putExtra(EXTRA_MODE_LABEL, modeLabel)
            }
            context.startForegroundService(intent)
        }

        fun stop(context: Context) {
            val intent = Intent(context, LyraBridgeService::class.java).apply {
                action = ACTION_STOP
            }
            context.startService(intent)
        }
    }
}
