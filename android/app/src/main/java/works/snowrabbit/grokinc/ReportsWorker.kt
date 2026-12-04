package works.snowrabbit.grokinc

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.webkit.CookieManager
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.TimeUnit

/**
 * Completion reports as phone notifications (owner, 2026-12-02: "grok.incは完了報告の通知許可する").
 *
 * The board files a report when an agent finishes a turn with a final answer
 * (GET /api/reports, UI_CONTRACT section 6). This worker asks the board for unread
 * reports with the app's own login cookie and posts one notification per new report:
 * who (owner title, else the agent's name), what (the task), and the first words of
 * the answer. Tapping opens the app.
 *
 * - The first check only remembers what is already unread (no flood of old reports).
 * - Runs about every [INTERVAL_MINUTES] minutes while the phone allows it (a chain of
 *   one-time work), with a 15-minute periodic check as a fallback. Android may delay
 *   both in battery saving; the board keeps every report, so nothing is lost.
 * - Not signed in, no network, or no notification permission: it simply does nothing.
 */
class ReportsWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {

    override suspend fun doWork(): Result {
        try {
            checkOnce(applicationContext)
        } catch (e: Exception) {
            // a failed look is retried by the next run
        }
        if (inputData.getBoolean(KEY_CHAIN, false)) scheduleNext(applicationContext)
        return Result.success()
    }

    companion object {
        const val CHANNEL = "reports"
        private const val CHAIN_WORK = "grokinc-reports-chain"
        private const val PERIODIC_WORK = "grokinc-reports-periodic"
        private const val KEY_CHAIN = "chain"
        private const val INTERVAL_MINUTES = 3L
        private const val KEY_SEEN = "reports_seen"
        private const val KEY_BASELINE = "reports_baseline_done"
        private const val KEEP_SEEN = 300
        private const val FETCH_LIMIT = 50
        private const val NOTIFY_ONE_BY_ONE = 5
        private const val SUMMARY_ID = 0x5a0b

        private val network = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        /** Start (or keep) the checks. Called when the app opens. */
        fun start(context: Context) {
            val wm = WorkManager.getInstance(context)
            wm.enqueueUniquePeriodicWork(
                PERIODIC_WORK,
                ExistingPeriodicWorkPolicy.KEEP,
                PeriodicWorkRequestBuilder<ReportsWorker>(15, TimeUnit.MINUTES).setConstraints(network).build(),
            )
            wm.enqueueUniqueWork(
                CHAIN_WORK,
                ExistingWorkPolicy.KEEP,
                OneTimeWorkRequestBuilder<ReportsWorker>()
                    .setConstraints(network)
                    .setInputData(androidx.work.workDataOf(KEY_CHAIN to true))
                    .build(),
            )
        }

        private fun scheduleNext(context: Context) {
            WorkManager.getInstance(context).enqueueUniqueWork(
                CHAIN_WORK,
                ExistingWorkPolicy.APPEND_OR_REPLACE,
                OneTimeWorkRequestBuilder<ReportsWorker>()
                    .setInitialDelay(INTERVAL_MINUTES, TimeUnit.MINUTES)
                    .setConstraints(network)
                    .setInputData(androidx.work.workDataOf(KEY_CHAIN to true))
                    .build(),
            )
        }

        fun ensureChannel(context: Context) {
            val nm = context.getSystemService(NotificationManager::class.java) ?: return
            if (nm.getNotificationChannel(CHANNEL) == null) {
                nm.createNotificationChannel(
                    NotificationChannel(CHANNEL, context.getString(R.string.reports_channel), NotificationManager.IMPORTANCE_DEFAULT),
                )
            }
        }

        private fun boardUrl(context: Context): String {
            val prefs = context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
            return (prefs.getString(MainActivity.KEY_URL, null)?.trim().takeUnless { it.isNullOrEmpty() }
                ?: BuildConfig.DEFAULT_URL).trim()
        }

        suspend fun checkOnce(context: Context) {
            val base = boardUrl(context)
            if (!base.startsWith("https://")) return
            val cookie = withContext(Dispatchers.Main) { CookieManager.getInstance().getCookie(base) } ?: return
            val body = withContext(Dispatchers.IO) {
                val conn = URL(base.trimEnd('/') + "/api/reports?unread=1&limit=$FETCH_LIMIT").openConnection() as HttpURLConnection
                try {
                    conn.connectTimeout = 10_000
                    conn.readTimeout = 15_000
                    conn.instanceFollowRedirects = false
                    conn.setRequestProperty("Cookie", cookie)
                    conn.setRequestProperty("Accept", "application/json")
                    if (conn.responseCode != 200) null else conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                } finally {
                    conn.disconnect()
                }
            } ?: return
            val items = JSONObject(body).optJSONArray("items") ?: return
            val prefs = context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
            val seen = prefs.getString(KEY_SEEN, "").orEmpty().split(',').filter { it.isNotBlank() }.toMutableList()
            val baseline = !prefs.getBoolean(KEY_BASELINE, false)
            val fresh = mutableListOf<JSONObject>()
            for (i in 0 until items.length()) {
                val item = items.optJSONObject(i) ?: continue
                val id = item.optString("id")
                if (id.isBlank() || id in seen) continue
                fresh.add(item)
            }
            // 2026-12-02 (screen side's finding): reports that arrive while notifications are not
            // allowed must not be marked seen, or they are never shown after the person allows them.
            // Only the very first check (the baseline) marks without notifying.
            if (!baseline && fresh.isNotEmpty() && !canNotify(context)) return
            fresh.forEach { seen.add(it.optString("id")) }
            prefs.edit()
                .putString(KEY_SEEN, seen.takeLast(KEEP_SEEN).joinToString(","))
                .putBoolean(KEY_BASELINE, true)
                .apply()
            if (baseline || fresh.isEmpty()) return
            // items come newest first: the newest few one by one (oldest of them first), the rest as one summary
            val oneByOne = fresh.take(NOTIFY_ONE_BY_ONE)
            oneByOne.asReversed().forEach { notify(context, it) }
            val rest = fresh.size - oneByOne.size
            if (rest > 0) notifySummary(context, rest)
        }

        private fun notifySummary(context: Context, count: Int) {
            if (!canNotify(context)) return
            ensureChannel(context)
            val open = PendingIntent.getActivity(
                context,
                0,
                Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            val notification = NotificationCompat.Builder(context, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat_report)
                .setContentTitle(context.getString(R.string.app_name))
                .setContentText(context.getString(R.string.reports_more, count))
                .setContentIntent(open)
                .setAutoCancel(true)
                .setCategory(NotificationCompat.CATEGORY_STATUS)
                .build()
            try {
                NotificationManagerCompat.from(context).notify(SUMMARY_ID, notification)
            } catch (e: SecurityException) {
                // permission withdrawn between the check and the post
            }
        }

        private fun canNotify(context: Context): Boolean {
            if (Build.VERSION.SDK_INT >= 33 &&
                ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
            ) return false
            return NotificationManagerCompat.from(context).areNotificationsEnabled()
        }

        private fun notify(context: Context, item: JSONObject) {
            if (!canNotify(context)) return
            ensureChannel(context)
            val owner = item.optJSONObject("owner")?.optString("title").orEmpty().takeIf { it.isNotBlank() && it != "null" }
            val author = item.optJSONObject("author")?.optString("name").orEmpty().takeIf { it.isNotBlank() && it != "null" }
            val who = owner ?: author ?: item.optString("name").ifBlank { context.getString(R.string.app_name) }
            val outcome = when (item.optString("outcome")) {
                "error" -> context.getString(R.string.outcome_error)
                "closed" -> context.getString(R.string.outcome_closed)
                else -> context.getString(R.string.outcome_done)
            }
            val task = item.optString("task").takeIf { it.isNotBlank() && it != "null" }
            val preview = item.optString("preview").takeIf { it.isNotBlank() && it != "null" }
            val open = PendingIntent.getActivity(
                context,
                0,
                Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            val text = listOfNotNull(task, preview).joinToString(" — ")
            val notification = NotificationCompat.Builder(context, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat_report)
                .setContentTitle(context.getString(R.string.report_title, who, outcome))
                .setContentText(text)
                .setStyle(NotificationCompat.BigTextStyle().bigText(text))
                .setContentIntent(open)
                .setAutoCancel(true)
                .setCategory(NotificationCompat.CATEGORY_STATUS)
                .build()
            try {
                NotificationManagerCompat.from(context).notify(item.optString("id").hashCode(), notification)
            } catch (e: SecurityException) {
                // permission withdrawn between the check and the post
            }
        }
    }
}
