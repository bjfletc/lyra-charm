package com.lyracharm.companion.logging

import android.util.Log
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.concurrent.atomic.AtomicLong

enum class LogLevel(val shortLabel: String) {
    DEBUG("DBG"),
    INFO("INF"),
    WARN("WRN"),
    ERROR("ERR")
}

data class LogEntry(
    val id: Long,
    val timestampMs: Long,
    val formattedTime: String,
    val level: LogLevel,
    val tag: String,
    val message: String
)

class LyraLogger(
    private val maxEntries: Int = 400,
    private val logcatSink: (LogLevel, String, String) -> Unit = ::defaultLogcatSink
) {
    private val idCounter = AtomicLong(0L)
    private val _entries = MutableStateFlow<List<LogEntry>>(emptyList())
    val entries: StateFlow<List<LogEntry>> = _entries.asStateFlow()

    fun d(tag: String, message: String) = log(LogLevel.DEBUG, tag, message)
    fun i(tag: String, message: String) = log(LogLevel.INFO, tag, message)
    fun w(tag: String, message: String) = log(LogLevel.WARN, tag, message)
    fun e(tag: String, message: String) = log(LogLevel.ERROR, tag, message)

    fun log(level: LogLevel, tag: String, message: String) {
        val now = System.currentTimeMillis()
        val entry = LogEntry(
            id = idCounter.incrementAndGet(),
            timestampMs = now,
            formattedTime = TIME_FORMATTER.format(Instant.ofEpochMilli(now)),
            level = level,
            tag = tag,
            message = message
        )
        runCatching { logcatSink(level, "$LOGCAT_ROOT/$tag", message) }
        _entries.update { current ->
            val updated = current + entry
            if (updated.size > maxEntries) updated.takeLast(maxEntries) else updated
        }
    }

    fun clear() {
        _entries.value = emptyList()
    }

    companion object {
        const val LOGCAT_ROOT = "LyraCharm"

        private val TIME_FORMATTER: DateTimeFormatter =
            DateTimeFormatter.ofPattern("HH:mm:ss.SSS").withZone(ZoneId.systemDefault())

        val shared: LyraLogger = LyraLogger()

        private fun defaultLogcatSink(level: LogLevel, tag: String, message: String) {
            when (level) {
                LogLevel.DEBUG -> Log.d(tag, message)
                LogLevel.INFO -> Log.i(tag, message)
                LogLevel.WARN -> Log.w(tag, message)
                LogLevel.ERROR -> Log.e(tag, message)
            }
        }
    }
}
