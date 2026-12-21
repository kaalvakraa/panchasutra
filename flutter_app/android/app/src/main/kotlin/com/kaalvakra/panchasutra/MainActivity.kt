package com.kaalvakra.panchasutra

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.File

/** The app window. The screens are Flutter; the engine (Python) runs in this same process, kept alive by
 *  [EngineService] while you are away, until the day's end-of-day scan has finished. */
class MainActivity : FlutterActivity() {

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "panchasutra/engine").setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    // where the engine keeps its data; nothing starts yet
                    "info" -> result.success(EngineHost.info(this) + mapOf(
                        // started by the automated walk-through: Flutter then always builds its accessibility tree,
                        // which is how the test finds the buttons
                        "semantics" to (intent?.getBooleanExtra("ps_semantics", false) == true),
                    ))
                    // start the engine (once per app run) and the background service that keeps it running
                    "start" -> {
                        EngineHost.start(applicationContext)
                        EngineService.start(this)
                        result.success(EngineHost.info(this))
                    }
                    "status" -> result.success(EngineHost.info(this))
                    // stop scanning in the background and close the app
                    "quit" -> {
                        result.success(true)
                        EngineService.quit(this)
                        finishAndRemoveTask()
                    }
                    "batteryExempt" -> result.success(batteryExempt())
                    "askBatteryExempt" -> { askBatteryExempt(); result.success(batteryExempt()) }
                    "notificationsAllowed" -> result.success(notificationsAllowed())
                    "askNotifications" -> {
                        if (Build.VERSION.SDK_INT >= 33 && !notificationsAllowed()) {
                            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 41)
                        }
                        result.success(notificationsAllowed())
                    }
                    // open a file the engine made (an exported PDF) in another app, or share it
                    "openFile" -> result.success(openFile(call.argument<String>("path") ?: "", call.argument<Boolean>("share") == true))
                    else -> result.notImplemented()
                }
            } catch (e: Exception) {
                result.error("engine", e.message ?: e.javaClass.simpleName, null)
            }
        }
    }

    override fun onStart() {
        super.onStart()
        EngineService.appVisible = true
    }

    override fun onStop() {
        EngineService.appVisible = false
        super.onStop()
    }

    private fun notificationsAllowed(): Boolean =
        Build.VERSION.SDK_INT < 33 ||
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    private fun batteryExempt(): Boolean {
        val pm = getSystemService(POWER_SERVICE) as PowerManager
        return pm.isIgnoringBatteryOptimizations(packageName)
    }

    private fun askBatteryExempt() {
        if (batteryExempt()) return
        try {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        } catch (e: ActivityNotFoundException) {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        }
    }

    private fun openFile(path: String, share: Boolean): Boolean {
        val f = File(path).canonicalFile
        val data = File(EngineHost.dataDir(this)).canonicalFile
        if (!f.isFile || !f.path.startsWith(data.path + File.separator)) return false   // only files the engine made
        val uri = FileProvider.getUriForFile(this, "$packageName.files", f)
        val type = if (f.name.endsWith(".pdf", true)) "application/pdf" else "*/*"
        val intent = if (share) {
            Intent(Intent.ACTION_SEND).setType(type).putExtra(Intent.EXTRA_STREAM, uri)
        } else {
            Intent(Intent.ACTION_VIEW).setDataAndType(uri, type)
        }.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        return try {
            startActivity(Intent.createChooser(intent, if (share) "Share ${f.name}" else "Open ${f.name}"))
            true
        } catch (e: ActivityNotFoundException) {
            false
        }
    }
}
