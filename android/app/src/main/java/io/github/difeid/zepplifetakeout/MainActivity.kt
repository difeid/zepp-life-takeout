package io.github.difeid.zepplifetakeout

import android.app.AlertDialog
import android.content.Context
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.text.InputType
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.time.TimeRangeFilter
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.BufferedReader
import java.io.InputStream
import java.io.InputStreamReader
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import java.util.zip.GZIPInputStream

/** A problem that affects every record (permissions, Health Connect down): stop, do not skip. */
private class ImportStopped(message: String, cause: Throwable? = null) : Exception(message, cause)

class MainActivity : ComponentActivity() {

    private companion object {
        const val ROUTE_PERMISSION = "android.permission.health.WRITE_EXERCISE_ROUTE"
        // Batches that turn out too large for one call are split automatically.
        const val MAX_BATCH_RECORDS = 1000
        const val MAX_BATCH_WEIGHT = 5000
        const val MAX_LOGGED_ERRORS = 20
        const val PREFS = "import_progress"
    }

    private lateinit var status: TextView
    private lateinit var log: TextView
    private lateinit var logScroll: ScrollView
    private lateinit var fromField: EditText
    private lateinit var toField: EditText
    private lateinit var importButton: Button
    private lateinit var permissionButton: Button

    private var fileUri: Uri? = null
    private var client: HealthConnectClient? = null
    private var importJob: Job? = null

    private val permissions: Set<String> by lazy {
        RECORD_TYPES.map { HealthPermission.getWritePermission(it) }.toSet() + ROUTE_PERMISSION
    }

    private val pickFile = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            fileUri = uri
            updateStatus()
        }
    }

    private val requestPermissions =
        registerForActivityResult(PermissionController.createRequestPermissionResultContract()) { granted ->
            val count = granted.intersect(permissions).size
            if (count < permissions.size) {
                addLog("Permissions granted: $count of ${permissions.size}. Allow all to import everything.")
            }
            updateStatus()
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()   // same layout on all Android versions; insets handled in buildUi
        buildUi()
        when (HealthConnectClient.getSdkStatus(this)) {
            HealthConnectClient.SDK_AVAILABLE -> client = HealthConnectClient.getOrCreate(this)
            HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED ->
                addLog("Health Connect needs an update (Play Store).")
            else -> addLog("Health Connect is not available on this device.")
        }
        updateStatus()
    }

    // Permissions can be changed in Health Connect settings while the app is in the background.
    override fun onResume() {
        super.onResume()
        updateStatus()
    }

    // ------------------------------------------------------------ UI

    private fun buildUi() {
        val dp = resources.displayMetrics.density
        val pad = (16 * dp).toInt()
        val gap = (8 * dp).toInt()
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        // The app is drawn edge-to-edge (targetSdk 35+): keep content clear of the
        // status bar, camera cutout and navigation bar.
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            v.setPadding(pad + bars.left, pad + bars.top, pad + bars.right, pad + bars.bottom)
            WindowInsetsCompat.CONSUMED
        }

        root.addView(TextView(this).apply {
            text = getString(R.string.app_name)
            textSize = 22f
            setTypeface(typeface, Typeface.BOLD)
        })
        root.addView(TextView(this).apply {
            text = getString(R.string.description)
            textSize = 14f
            setPadding(0, gap / 2, 0, gap / 2)
        })
        root.addView(TextView(this).apply {
            text = getString(R.string.disclaimer)
            textSize = 11f
            alpha = 0.6f
            setPadding(0, 0, 0, gap)
        })

        status = TextView(this).apply {
            textSize = 15f
            setPadding(0, gap, 0, gap)
        }
        root.addView(status)

        permissionButton = button("1. Grant Health Connect permissions") {
            requestPermissions.launch(permissions)
        }
        root.addView(permissionButton)
        root.addView(button("2. Choose file (.jsonl.gz)") {
            pickFile.launch(arrayOf("*/*"))
        })

        fromField = dateField("From (YYYY-MM-DD, empty = all)")
        toField = dateField("To (YYYY-MM-DD, empty = all)")
        root.addView(fromField)
        root.addView(toField)

        importButton = button("3. Import") { startOrStopImport() }
        root.addView(importButton)
        root.addView(button("Delete all data written by this app") { confirmDelete() })

        log = TextView(this).apply {
            textSize = 12f
            typeface = Typeface.MONOSPACE
            setTextIsSelectable(true)
            setPadding(0, gap, 0, 0)
        }
        logScroll = ScrollView(this).apply { addView(log) }
        root.addView(logScroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        setContentView(root)
    }

    private fun button(text: String, onClick: () -> Unit) = Button(this).apply {
        this.text = text
        isAllCaps = false
        setOnClickListener { onClick() }
    }

    private fun dateField(hint: String) = EditText(this).apply {
        this.hint = hint
        inputType = InputType.TYPE_CLASS_DATETIME or InputType.TYPE_DATETIME_VARIATION_DATE
        isSingleLine = true
    }

    private fun addLog(line: String) {
        runOnUiThread {
            log.append(line + "\n")
            logScroll.post { logScroll.fullScroll(View.FOCUS_DOWN) }
        }
    }

    private fun setStatus(text: String) = runOnUiThread { status.text = text }

    private fun updateStatus() {
        val c = client ?: run {
            permissionButton.isEnabled = false
            return setStatus("Health Connect unavailable")
        }
        lifecycleScope.launch {
            val granted = try {
                c.permissionController.getGrantedPermissions().intersect(permissions).size
            } catch (e: Exception) {
                addLog("Cannot read permissions: ${e.message}")
                return@launch
            }
            val allGranted = granted == permissions.size
            // Nothing left to ask for: disable the button instead of reopening the dialog.
            permissionButton.isEnabled = !allGranted
            permissionButton.text = if (allGranted) {
                "1. Health Connect permissions granted \u2713"
            } else {
                "1. Grant Health Connect permissions ($granted of ${permissions.size})"
            }
            setStatus("File: ${fileUri?.let { fileName(it) } ?: "not selected"}")
        }
    }

    private fun fileName(uri: Uri): String =
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        } ?: uri.lastPathSegment ?: uri.toString()

    // ------------------------------------------------------------ import

    private fun parseDay(field: EditText, endOfDay: Boolean): Long? {
        val text = field.text.toString().trim()
        if (text.isEmpty()) return null
        val day = LocalDate.parse(text)
        val start = day.atStartOfDay(ZoneOffset.UTC).toEpochSecond()
        return if (endOfDay) start + 86_400 else start
    }

    private fun open(uri: Uri): BufferedReader {
        val raw: InputStream = BufferedInputStream(contentResolver.openInputStream(uri)
            ?: throw IllegalStateException("Cannot open file"))
        raw.mark(2)
        val gzip = raw.read() == 0x1f && raw.read() == 0x8b
        raw.reset()
        val stream = if (gzip) GZIPInputStream(raw, 1 shl 16) else raw
        return BufferedReader(InputStreamReader(stream, Charsets.UTF_8), 1 shl 16)
    }

    private fun startOrStopImport() {
        importJob?.let {
            it.cancel()
            return
        }
        val c = client ?: return addLog("Health Connect unavailable")
        val uri = fileUri ?: return addLog("Choose a file first")
        val from: Long?
        val to: Long?
        try {
            from = parseDay(fromField, false)
            to = parseDay(toField, true)
        } catch (e: Exception) {
            return addLog("Dates must look like 2017-08-01")
        }
        importJob = lifecycleScope.launch {
            val granted = try {
                c.permissionController.getGrantedPermissions()
            } catch (e: Exception) {
                addLog("Cannot read permissions: ${e.message}")
                importJob = null
                return@launch
            }
            val missing = permissions - granted - ROUTE_PERMISSION
            if (missing.isNotEmpty()) {
                addLog("Missing permissions: ${missing.size}. Press 1 first.")
                importJob = null
                return@launch
            }
            val withRoutes = ROUTE_PERMISSION in granted
            if (!withRoutes) addLog("Route permission not granted: workouts are imported without GPS tracks.")
            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            importButton.text = "Stop"
            try {
                runImport(c, uri, from, to, withRoutes)
            } catch (e: kotlinx.coroutines.CancellationException) {
                addLog("Stopped. Press Import again to continue where it stopped.")
            } catch (e: ImportStopped) {
                addLog("Import stopped: ${e.message}")
                addLog("Nothing after the last saved batch was skipped. Fix the cause and press Import to continue.")
            } catch (e: Exception) {
                addLog("Error: ${e.javaClass.simpleName}: ${e.message}")
            } finally {
                window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                importButton.text = "3. Import"
                importJob = null
            }
        }
    }

    private suspend fun runImport(c: HealthConnectClient, uri: Uri, from: Long?, to: Long?, withRoutes: Boolean) {
        val prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val key = "done|$uri|$from|$to|$withRoutes"
        val skip = prefs.getLong(key, 0)

        setStatus("Counting lines ...")
        val total = withContext(Dispatchers.IO) { open(uri).useLines { it.count() } }
        addLog("Lines in file: $total" + if (skip > 0) ", continuing after line $skip" else "")

        var written = 0L
        var failed = 0L
        var loggedErrors = 0
        val started = System.currentTimeMillis()
        val batch = ArrayList<Pair<String, Record>>()
        var batchWeight = 0
        var lineNo = 0L

        suspend fun flush() {
            if (batch.isEmpty()) return
            val result = insertWithRetry(c, batch)
            written += result.first
            failed += result.second
            batch.clear()
            batchWeight = 0
            prefs.edit().putLong(key, lineNo).apply()
            val secs = (System.currentTimeMillis() - started) / 1000
            val done = lineNo - skip
            val left = if (done > 0 && total > lineNo) secs * (total - lineNo) / done else 0
            val percent = if (total > 0) lineNo * 100 / total else 100
            setStatus("Imported $written, failed $failed\n" +
                "Line $lineNo of $total ($percent%), ${secs / 60} min, about ${left / 60 + 1} min left")
        }

        withContext(Dispatchers.IO) {
            open(uri).use { reader ->
                while (isActive) {
                    val line = reader.readLine() ?: break
                    lineNo++
                    if (lineNo <= skip || line.isBlank()) continue
                    // A bad line is skipped and logged instead of stopping the import.
                    val o: JSONObject
                    val record: Record
                    try {
                        o = JSONObject(line)
                        val t = startEpoch(o)
                        if (from != null && t < from) continue
                        if (to != null && t >= to) continue
                        if (!withRoutes && o.has("route")) o.remove("route")
                        record = toRecord(o)
                    } catch (e: Exception) {
                        failed++
                        if (loggedErrors++ < MAX_LOGGED_ERRORS) {
                            addLog("Skipped line $lineNo: ${e.javaClass.simpleName}: ${e.message}")
                        }
                        continue
                    }
                    batch.add(o.getString("id") to record)
                    batchWeight += weight(o)
                    val isExercise = batch.last().second is ExerciseSessionRecord
                    if (batch.size >= MAX_BATCH_RECORDS || batchWeight >= MAX_BATCH_WEIGHT || isExercise) flush()
                }
                flush()
            }
        }
        // Finished: forget the position, so a later import of the same file starts
        // from the beginning (repeated records are updated, not duplicated).
        prefs.edit().remove(key).apply()
        addLog("Done: $written records written, $failed failed.")
    }

    /**
     * Inserts a batch.
     * - Rate limit: wait and try again.
     * - Invalid data (IllegalArgumentException): split the batch to find and skip the bad records.
     * - Missing permission: stop the import.
     * - Anything else (Health Connect busy or restarting): retry the whole batch a few times,
     *   then stop. Records are never skipped because of a problem that is not in the data.
     */
    private suspend fun insertWithRetry(c: HealthConnectClient, batch: List<Pair<String, Record>>): Pair<Long, Long> {
        var rateAttempts = 0
        var otherAttempts = 0
        while (true) {
            try {
                c.insertRecords(batch.map { it.second })
                return batch.size.toLong() to 0L
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: SecurityException) {
                throw ImportStopped("permission denied (${e.message}). Grant all permissions again.", e)
            } catch (e: IllegalArgumentException) {
                if (batch.size > 1) {
                    val half = batch.size / 2
                    val a = insertWithRetry(c, batch.subList(0, half))
                    val b = insertWithRetry(c, batch.subList(half, batch.size))
                    return (a.first + b.first) to (a.second + b.second)
                }
                addLog("Failed ${batch[0].first}: ${e.message}")
                return 0L to 1L
            } catch (e: Exception) {
                val msg = (e.message ?: "").lowercase()
                val rateLimited = ("rate" in msg && "limit" in msg) || "quota" in msg
                if (rateLimited && rateAttempts < 60) {
                    rateAttempts++
                    addLog("Rate limited, waiting 60 s (attempt $rateAttempts)")
                    delay(60_000)
                    continue
                }
                if (!rateLimited && otherAttempts < 3) {
                    otherAttempts++
                    val wait = 10_000L * otherAttempts
                    addLog("${e.javaClass.simpleName}: ${e.message}. Retrying in ${wait / 1000} s")
                    delay(wait)
                    continue
                }
                throw ImportStopped("${e.javaClass.simpleName}: ${e.message}", e)
            }
        }
    }

    // ------------------------------------------------------------ delete

    private fun confirmDelete() {
        AlertDialog.Builder(this)
            .setTitle("Delete imported data?")
            .setMessage("Removes every record this app wrote to Health Connect. " +
                "Data from other apps (Mi Fitness, Google Health, ...) is not touched. " +
                "Copies already synced to Google Health stay there.")
            .setPositiveButton("Delete") { _, _ -> deleteAll() }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun deleteAll() {
        val c = client ?: return addLog("Health Connect unavailable")
        if (importJob != null) return addLog("Stop the import first.")
        lifecycleScope.launch {
            val range = TimeRangeFilter.between(Instant.parse("2000-01-01T00:00:00Z"), Instant.now())
            for (type in RECORD_TYPES) {
                try {
                    c.deleteRecords(type, range)
                    addLog("Deleted ${type.simpleName}")
                } catch (e: Exception) {
                    addLog("Delete ${type.simpleName} failed: ${e.message}")
                }
            }
            getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().clear().apply()
            addLog("Delete finished.")
        }
    }
}
