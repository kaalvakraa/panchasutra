package com.kaalvakra.panchasutra

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/** Keeps the app's process, and with it the engine, running while you are away from the app, the way the Windows app
 *  stays in the tray: on a trading day until today's end-of-day scan is saved (Settings, "keep running until the
 *  end-of-day scan"), so live prices, the intraday scans every 5 minutes and the evening scan still happen. Then it
 *  stops by itself. The notification says it is running and has a Quit button. */
class EngineService : Service() {
    companion object {
        private const val CHANNEL = "engine"
        private const val NOTE_ID = 8810
        private const val ACTION_QUIT = "com.kaalvakra.panchasutra.QUIT"
        @Volatile var appVisible = false

        fun start(c: Context) {
            ContextCompat.startForegroundService(c, Intent(c, EngineService::class.java))
        }

        /** Quit from the app: stop the service and end the process (the engine with it). */
        fun quit(c: Context) {
            c.stopService(Intent(c, EngineService::class.java))
            Handler(Looper.getMainLooper()).postDelayed({ android.os.Process.killProcess(android.os.Process.myPid()) }, 400)
        }
    }

    private val handler = Handler(Looper.getMainLooper())
    private var wake: PowerManager.WakeLock? = null
    private var stopAsked = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        val nm = getSystemService(NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, "Scanner running", NotificationManager.IMPORTANCE_LOW).apply {
                    description = "Shown while Panchasutra keeps scanning with the app closed"
                    setShowBadge(false)
                },
            )
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_QUIT) {
            stopEverything(force = true)          // Quit in the notification closes the app too
            return START_NOT_STICKY
        }
        val type = if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0
        ServiceCompat.startForeground(this, NOTE_ID, note("Scanning the market"), type)
        EngineHost.start(applicationContext)
        if (wake == null) {
            wake = (getSystemService(POWER_SERVICE) as PowerManager)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Panchasutra:engine").apply {
                    setReferenceCounted(false)
                    acquire(12 * 60 * 60 * 1000L)   // at most 12 hours; the check below lets go sooner
                }
        }
        handler.removeCallbacks(check)
        handler.postDelayed(check, 60_000)
        return START_STICKY
    }

    private fun note(text: String): Notification {
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val quit = PendingIntent.getService(
            this, 1, Intent(this, EngineService::class.java).setAction(ACTION_QUIT),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_engine)
            .setContentTitle("Panchasutra")
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(open)
            .addAction(0, "Quit", quit)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .build()
    }

    /** Every minute while the app is closed: is there still a reason to keep scanning? */
    private val check = object : Runnable {
        override fun run() {
            Thread {
                val s = status()
                handler.post {
                    if (stopAsked) return@post
                    if (s != null) {
                        val (stay, text) = s
                        (getSystemService(NOTIFICATION_SERVICE) as NotificationManager).notify(NOTE_ID, note(text))
                        if (!stay && !appVisible) {
                            stopEverything()
                            return@post
                        }
                    }
                    handler.postDelayed(this, 60_000)
                }
            }.start()
        }
    }

    /** (keep running?, line for the notification) from the engine's own status, or null when it does not answer. */
    private fun status(): Pair<Boolean, String>? = try {
        val info = JSONObject(File(EngineHost.dataDir(this), "engine.json").readText())
        val port = info.optInt("port", EngineHost.PORT)
        val c = URL("http://127.0.0.1:$port/api/ps/status").openConnection() as HttpURLConnection
        c.connectTimeout = 5000
        c.readTimeout = 20000
        c.setRequestProperty("X-Panchasutra-Token", info.optString("token"))
        val j = c.inputStream.bufferedReader().use { JSONObject(it.readText()) }
        c.disconnect()
        val today = j.optJSONObject("today") ?: JSONObject()
        val settings = j.optJSONObject("settings") ?: JSONObject()
        val keep = settings.opt("tray_until_eod") != false
        val tradingDay = today.optBoolean("trading_day", false)
        val eodDone = today.optBoolean("eod_done", false)
        val next = j.optString("next_intraday", "")
        val text = when {
            !tradingDay -> "Not a trading day"
            eodDone -> "Today's end-of-day scan is done"
            next.isNotEmpty() && next != "null" -> "Next intraday scan $next"
            else -> "Waiting for today's end-of-day scan"
        }
        Pair(keep && tradingDay && !eodDone, text)
    } catch (e: Exception) {
        null
    }

    private fun stopEverything(force: Boolean = false) {
        stopAsked = true
        handler.removeCallbacks(check)
        try { wake?.release() } catch (_: Exception) {}
        wake = null
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
        if (force || !appVisible) {
            // the engine lives in this process: with the app closed, end it too, so nothing runs on
            handler.postDelayed({ android.os.Process.killProcess(android.os.Process.myPid()) }, 300)
        }
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        stopEverything()
    }

    override fun onDestroy() {
        handler.removeCallbacks(check)
        try { wake?.release() } catch (_: Exception) {}
        super.onDestroy()
    }
}
