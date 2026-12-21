package com.kaalvakra.panchasutra

import android.content.Context
import android.util.Log
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File

/** Starts the Panchasutra engine (engine.py, the same program the Windows app runs) on a background thread of this
 *  process. It serves the screens at http://127.0.0.1:8810 and writes engine.json (port, this launch's key, start-up
 *  progress) into its data folder, which the Flutter side reads exactly as on Windows. */
object EngineHost {
    const val PORT = 8810
    private const val TAG = "PanchasutraEngine"

    @Volatile private var thread: Thread? = null
    @Volatile var error: String? = null
        private set

    /** The engine's data folder: inside the app's private storage, so other apps can't read your broker keys. */
    fun dataDir(c: Context): String = File(c.filesDir, "data").absolutePath

    fun running(): Boolean = thread?.isAlive == true

    fun info(c: Context): Map<String, Any?> = mapOf(
        "dataDir" to dataDir(c),
        "port" to PORT,
        "running" to running(),
        "error" to error,
        "pid" to android.os.Process.myPid(),
    )

    @Synchronized
    fun start(c: Context) {
        if (running()) return
        error = null
        val app = c.applicationContext
        // engine.json from an earlier run (the process has ended since) would point at an engine that is gone
        File(dataDir(app), "engine.json").delete()
        val t = Thread({
            // below the screens: the engine's threads (Python makes them from this one, and they keep its priority)
            // never take the processor from the app's buttons and scrolling, even during a scan or model training
            android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_BACKGROUND)
            try {
                if (!Python.isStarted()) Python.start(AndroidPlatform(app))
                val version = try {
                    app.packageManager.getPackageInfo(app.packageName, 0).let { "${it.versionName}+${it.longVersionCode}" }
                } catch (e: Exception) { "dev" }
                // pboot unpacks engine.zip (when this build's copy is new) and runs engine.main; it only returns if the
                // engine stops
                val code = Python.getInstance().getModule("pboot")
                    .callAttr("run", app.filesDir.absolutePath, PORT, version).toInt()
                if (code != 0) error = "The scanner stopped (code $code). Its log is engine.log in ${dataDir(app)}."
            } catch (e: Throwable) {
                error = "The scanner could not start: ${e.message ?: e.javaClass.simpleName}"
                Log.e(TAG, "engine failed", e)
            }
        }, "panchasutra-engine")
        t.isDaemon = true
        thread = t
        t.start()
    }
}
