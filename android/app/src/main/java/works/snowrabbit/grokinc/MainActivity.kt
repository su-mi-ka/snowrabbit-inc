package works.snowrabbit.grokinc

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ContentResolver
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.webkit.CookieManager
import android.webkit.MimeTypeMap
import android.webkit.SslErrorHandler
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.credentials.CreatePasswordRequest
import androidx.credentials.CredentialManager
import androidx.credentials.GetCredentialRequest
import androidx.credentials.GetPasswordOption
import androidx.credentials.PasswordCredential
import androidx.credentials.exceptions.CreateCredentialException
import androidx.credentials.exceptions.GetCredentialException
import androidx.lifecycle.lifecycleScope
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.ScriptHandler
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import kotlinx.coroutines.launch
import org.json.JSONException
import org.json.JSONObject

/**
 * grok.inc phone app: a full-screen WebView around the organisation board.
 *
 * - The board URL comes from BuildConfig.DEFAULT_URL (set with -PgrokincUrl at
 *   build time) or from the setup screen, stored in app preferences.
 * - Only https is loaded; links to other hosts open in the system browser.
 * - Cookies persist, so the board's login survives app restarts.
 * - Back navigates the WebView history, then leaves the app.
 * - Long-press the launcher icon → "Change server" reopens the setup screen.
 * - Password saving: after a sign-in typed by hand succeeds, the phone's password
 *   manager offers to save it; when the login screen shows again, the app offers
 *   the saved password once and signs in with it. The page side is
 *   assets/grokinc-login.js, injected into the board's origin only.
 * - Completion reports as notifications (ReportsWorker): asks once for the
 *   notification permission (Android 13+) and starts the background checks.
 */
class MainActivity : ComponentActivity() {

    private lateinit var web: WebView
    private lateinit var setup: LinearLayout
    private lateinit var message: TextView
    private lateinit var urlBox: EditText
    private var started = false

    // Password saving (see assets/grokinc-login.js).
    private val credentials by lazy { CredentialManager.create(this) }
    private var bridgeOrigin: Uri? = null
    private var loginScript: ScriptHandler? = null
    private var offeredSavedLogin = false
    private var savedLoginRejected = false
    private var lastFill: Pair<String, String>? = null

    private val prefs by lazy { getSharedPreferences(PREFS, MODE_PRIVATE) }

    // Completion-report notifications: ask once; the answer is the person's (system dialog).
    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    private class FileRequest(val callback: ValueCallback<Array<Uri>>, val picker: Intent, val multiple: Boolean) {
        var launched = false
    }

    private var fileRequest: FileRequest? = null
    private var pickerOpen = false
    private val chooseFiles = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        pickerOpen = false
        val request = fileRequest
        // A superseded system picker can finish after another input asked for files.
        if (request?.launched == true) {
            fileRequest = null
            val data = result.data
            val uris = if (result.resultCode == RESULT_OK && data != null && onBoardPage()) {
                val items = linkedSetOf<Uri>()
                data.data?.let(items::add)
                data.clipData?.let { clips ->
                    for (index in 0 until clips.itemCount) clips.getItemAt(index).uri?.let(items::add)
                }
                val documents = items.filter { it.scheme == ContentResolver.SCHEME_CONTENT }
                (if (request.multiple) documents else documents.take(1)).takeIf { it.isNotEmpty() }?.toTypedArray()
            } else null
            request.callback.onReceiveValue(uris)
        }
        launchFilePickerIfReady()
    }

    private fun onBoardPage(): Boolean {
        val page = web.url?.let(::originOf) ?: return false
        val home = originOf(currentUrl()) ?: return false
        return sameOrigin(page, home) && web.visibility == View.VISIBLE
    }

    private fun launchFilePickerIfReady() {
        val next = fileRequest ?: return
        if (pickerOpen || next.launched) return
        if (!onBoardPage()) {
            cancelFileRequest()
            return
        }
        pickerOpen = true
        next.launched = true
        try {
            chooseFiles.launch(next.picker)
        } catch (_: ActivityNotFoundException) {
            pickerOpen = false
            cancelFileRequest()
        }
    }

    private fun cancelFileRequest() {
        val previous = fileRequest
        fileRequest = null
        previous?.callback?.onReceiveValue(null)
    }

    private inner class BoardChromeClient : WebChromeClient() {
        override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
            if (view !== web || !onBoardPage()) return false
            if (params.mode != FileChooserParams.MODE_OPEN && params.mode != FileChooserParams.MODE_OPEN_MULTIPLE) return false
            val multiple = params.mode == FileChooserParams.MODE_OPEN_MULTIPLE
            val types = params.acceptTypes.orEmpty().flatMap { it.split(',') }.mapNotNull { entry ->
                val token = entry.trim().lowercase()
                when {
                    token.startsWith('.') -> MimeTypeMap.getSingleton().getMimeTypeFromExtension(token.drop(1))
                    token.contains('/') -> token
                    else -> null
                }
            }.distinct()
            val picker = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = types.singleOrNull() ?: "*/*"
                if (types.size > 1 && "*/*" !in types) putExtra(Intent.EXTRA_MIME_TYPES, types.toTypedArray())
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, multiple)
            }
            val previous = fileRequest
            fileRequest = FileRequest(callback, picker, multiple)
            previous?.callback?.onReceiveValue(null)
            launchFilePickerIfReady()
            return true
        }
    }

    private fun currentUrl(): String =
        prefs.getString(KEY_URL, null)?.trim().takeUnless { it.isNullOrEmpty() } ?: BuildConfig.DEFAULT_URL

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        pickerOpen = savedInstanceState?.getBoolean(KEY_PICKER_OPEN) == true
        window.statusBarColor = Color.parseColor(INK)
        window.navigationBarColor = Color.parseColor(INK)

        val root = FrameLayout(this).apply { setBackgroundColor(Color.parseColor(INK)) }
        web = WebView(this).apply { setBackgroundColor(Color.parseColor(INK)) }
        setup = buildSetup()
        root.addView(web, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
        root.addView(setup, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
        setContentView(root)

        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            useWideViewPort = true
            loadWithOverviewMode = true
            setSupportZoom(false)
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            cacheMode = WebSettings.LOAD_DEFAULT
            userAgentString = "$userAgentString grok.inc-app/${BuildConfig.VERSION_NAME}"
        }
        CookieManager.getInstance().apply {
            setAcceptCookie(true)
            setAcceptThirdPartyCookies(web, false)
        }
        web.webChromeClient = BoardChromeClient()
        web.webViewClient = BoardClient()

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                when {
                    setup.visibility == View.VISIBLE && started -> showWeb()
                    web.canGoBack() -> web.goBack()
                    else -> {
                        isEnabled = false
                        onBackPressedDispatcher.onBackPressed()
                    }
                }
            }
        })

        currentUrl().takeIf { it.isNotBlank() }?.let { installLoginBridge(it) }
        if (savedInstanceState != null) {
            web.restoreState(savedInstanceState)
            started = web.url != null
        }
        handleIntent(intent, fresh = savedInstanceState == null)
        startReportNotifications()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent, fresh = false)
    }

    private fun handleIntent(intent: Intent?, fresh: Boolean) {
        val url = currentUrl()
        when {
            intent?.action == ACTION_SETUP -> showSetup(getString(R.string.setup_hint))
            url.isBlank() -> showSetup(getString(R.string.need_url))
            fresh || !started -> load(url)
            else -> showWeb()
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putBoolean(KEY_PICKER_OPEN, pickerOpen)
        web.saveState(outState)
    }

    override fun onDestroy() {
        cancelFileRequest()
        super.onDestroy()
    }

    override fun onPause() {
        CookieManager.getInstance().flush()
        super.onPause()
    }

    private fun startReportNotifications() {
        ReportsWorker.ensureChannel(this)
        if (android.os.Build.VERSION.SDK_INT >= 33 && !prefs.getBoolean(KEY_ASKED_NOTIFY, false) &&
            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED
        ) {
            prefs.edit().putBoolean(KEY_ASKED_NOTIFY, true).apply()
            askNotifications.launch(android.Manifest.permission.POST_NOTIFICATIONS)
        }
        ReportsWorker.start(this)
    }

    private fun load(url: String) {
        started = true
        showWeb()
        installLoginBridge(url)
        web.loadUrl(url)
    }

    /** "https://host[:port]" for an https URL, or null. */
    private fun originOf(url: String): Uri? {
        val parsed = Uri.parse(url)
        val host = parsed.host
        if (parsed.scheme != "https" || host.isNullOrBlank()) return null
        val port = if (parsed.port == -1 || parsed.port == 443) "" else ":${parsed.port}"
        return Uri.parse("https://$host$port")
    }

    private fun sameOrigin(a: Uri, b: Uri): Boolean {
        fun port(u: Uri) = if (u.port == -1) 443 else u.port
        return a.scheme == b.scheme && a.host.equals(b.host, ignoreCase = true) && port(a) == port(b)
    }

    /**
     * Injects assets/grokinc-login.js and the `grokincApp` bridge into the board's
     * origin only. Older WebViews without these features simply get no password
     * saving; the board works as before.
     */
    private fun installLoginBridge(url: String) {
        val origin = originOf(url) ?: return
        if (bridgeOrigin?.let { sameOrigin(it, origin) } == true) return
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) ||
            !WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)
        ) return
        if (bridgeOrigin != null) {
            WebViewCompat.removeWebMessageListener(web, BRIDGE_NAME)
            loginScript?.remove()
            loginScript = null
        }
        val rule = origin.toString()
        WebViewCompat.addWebMessageListener(web, BRIDGE_NAME, setOf(rule)) { _, message, sourceOrigin, isMainFrame, reply ->
            if (isMainFrame && sameOrigin(sourceOrigin, origin)) {
                message.data?.let { onBridgeMessage(it, reply) }
            }
        }
        val script = assets.open(LOGIN_SCRIPT).bufferedReader(Charsets.UTF_8).use { it.readText() }
        loginScript = WebViewCompat.addDocumentStartJavaScript(web, script, setOf(rule))
        bridgeOrigin = origin
        offeredSavedLogin = false
        savedLoginRejected = false
        lastFill = null
    }

    private fun onBridgeMessage(data: String, reply: JavaScriptReplyProxy) {
        val message = try { JSONObject(data) } catch (e: JSONException) { return }
        when (message.optString("type")) {
            "need-login" -> if (!offeredSavedLogin && !savedLoginRejected) {
                offeredSavedLogin = true
                offerSavedLogin(reply)
            }
            "login-ok" -> {
                val user = message.optString("username")
                val password = message.optString("password")
                val filled = message.optBoolean("fromManager") && lastFill == (user to password)
                lastFill = null
                if (password.isNotEmpty() && !filled) savePassword(user, password)
            }
            "login-failed" -> if (message.optBoolean("fromManager")) {
                // The saved password was refused (changed on the server): stop
                // offering it until the next start, so a sign-in never loops.
                savedLoginRejected = true
                lastFill = null
            }
        }
    }

    private fun offerSavedLogin(reply: JavaScriptReplyProxy) {
        lifecycleScope.launch {
            val saved = try {
                credentials.getCredential(
                    this@MainActivity,
                    GetCredentialRequest(listOf(GetPasswordOption())),
                ).credential
            } catch (e: GetCredentialException) {
                null // nothing saved yet, or the person closed the sheet
            }
            if (saved is PasswordCredential && saved.password.isNotEmpty()) {
                lastFill = saved.id to saved.password
                reply.postMessage(
                    JSONObject()
                        .put("type", "fill")
                        .put("username", saved.id)
                        .put("password", saved.password)
                        .toString(),
                )
            }
        }
    }

    private fun savePassword(user: String, password: String) {
        lifecycleScope.launch {
            try {
                credentials.createCredential(this@MainActivity, CreatePasswordRequest(user, password))
            } catch (e: CreateCredentialException) {
                // Declined, or no password manager on this phone: keep working without it.
            }
        }
    }

    private fun showWeb() {
        setup.visibility = View.GONE
        web.visibility = View.VISIBLE
    }

    private fun showSetup(text: String) {
        cancelFileRequest()
        message.text = text
        urlBox.setText(currentUrl())
        web.visibility = if (started) View.INVISIBLE else View.GONE
        setup.visibility = View.VISIBLE
    }

    private fun dp(value: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value.toFloat(), resources.displayMetrics).toInt()

    private fun buildSetup(): LinearLayout {
        val pad = dp(24)
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(pad, pad, pad, pad)
            setBackgroundColor(Color.parseColor(INK))
            visibility = View.GONE
        }
        box.addView(TextView(this).apply {
            text = getString(R.string.app_name)
            textSize = 28f
            setTextColor(Color.parseColor(PAPER))
        })
        message = TextView(this).apply {
            textSize = 15f
            setTextColor(Color.parseColor(PAPER_DIM))
            setPadding(0, dp(12), 0, dp(12))
        }
        box.addView(message)
        urlBox = EditText(this).apply {
            hint = "https://"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            setSingleLine(true)
            setTextColor(Color.parseColor(PAPER))
            setHintTextColor(Color.parseColor(PAPER_DIM))
        }
        box.addView(urlBox, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        box.addView(Button(this).apply {
            text = getString(R.string.open)
            setOnClickListener {
                val typed = urlBox.text.toString().trim()
                val parsed = Uri.parse(typed)
                if (!typed.startsWith("https://") || parsed.host.isNullOrBlank()) {
                    message.text = getString(R.string.https_only)
                    return@setOnClickListener
                }
                prefs.edit().putString(KEY_URL, typed).apply()
                load(typed)
            }
        }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(12) })
        box.addView(TextView(this).apply {
            text = getString(R.string.setup_footer)
            textSize = 12f
            setTextColor(Color.parseColor(PAPER_DIM))
            setPadding(0, dp(16), 0, 0)
        })
        return box
    }

    private inner class BoardClient : WebViewClient() {
        override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
            cancelFileRequest()
            super.onPageStarted(view, url, favicon)
        }

        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val target = request.url
            val home = Uri.parse(currentUrl())
            if (target.host.equals(home.host, ignoreCase = true)) return false
            runCatching { startActivity(Intent(Intent.ACTION_VIEW, target)) }
            return true
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) {
                showSetup(getString(R.string.load_failed, error.description))
            }
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            if (request.isForMainFrame && response.statusCode >= 500) {
                showSetup(getString(R.string.load_failed, "HTTP ${response.statusCode}"))
            }
        }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: android.net.http.SslError) {
            handler.cancel()
            showSetup(getString(R.string.ssl_failed))
        }

        override fun onPageFinished(view: WebView, url: String?) {
            CookieManager.getInstance().flush()
        }
    }

    companion object {
        const val ACTION_SETUP = "works.snowrabbit.grokinc.SETUP"
        private const val BRIDGE_NAME = "grokincApp"
        private const val LOGIN_SCRIPT = "grokinc-login.js"
        const val PREFS = "grokinc"
        const val KEY_URL = "url"
        private const val KEY_ASKED_NOTIFY = "asked_notifications"
        private const val KEY_PICKER_OPEN = "open_document_picker"
        private const val INK = "#1c1b18"
        private const val PAPER = "#f4efe6"
        private const val PAPER_DIM = "#b8b0a2"
    }
}
