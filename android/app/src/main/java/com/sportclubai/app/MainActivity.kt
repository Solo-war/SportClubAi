package com.sportclubai.app

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.net.http.SslError
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.SslErrorHandler
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebStorage
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import android.window.OnBackInvokedDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import java.io.ByteArrayInputStream
import java.net.URI

class MainActivity : Activity() {
    private val origin = URI(BuildConfig.SPORTCLUB_BASE_URL)
    private lateinit var root: LinearLayout
    private lateinit var toolbar: LinearLayout
    private val toolbarActions = mutableListOf<Button>()
    private lateinit var webView: WebView
    private lateinit var status: TextView
    private lateinit var retry: Button
    private var target = "$origin/app"
    private var signingOut = false
    private var failed = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setOnApplyWindowInsetsListener { view, insets ->
                @Suppress("DEPRECATION")
                view.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
                    insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
                insets
            }
        }
        toolbar = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(LinearLayout(this@MainActivity).apply {
                addView(action("Войти") { navigate("$origin/app/login") })
                addView(action("План") { navigate("$origin/app/plans/current") })
                addView(action("Сообщения") { navigate("$origin/app/messages") })
            })
            addView(LinearLayout(this@MainActivity).apply {
                addView(action("Health Connect") { startActivity(Intent(this@MainActivity, ActivityImportActivity::class.java)) })
                addView(action("Выйти", ::logout))
            })
        }
        status = TextView(this).apply {
            tag = "status"
            setPadding(16, 16, 16, 16)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        retry = Button(this).apply {
            text = "Повторить"
            tag = "retry"
            visibility = View.GONE
            setOnClickListener { navigate(target) }
        }
        root.addView(toolbar)
        root.addView(status)
        root.addView(retry)
        setContentView(root)
        createWebView()
        navigate(target)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(
                OnBackInvokedDispatcher.PRIORITY_DEFAULT, ::back
            )
        }
    }

    private fun action(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        setOnClickListener { onClick() }
        toolbarActions.add(this)
    }

    @Suppress("SetJavaScriptEnabled") // Only exact-origin pages are allowed; no native JavaScript bridge.
    private fun createWebView() {
        webView = WebView(this).apply {
            tag = "cabinet"
            settings.javaScriptEnabled = false
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            settings.cacheMode = WebSettings.LOAD_NO_CACHE
            settings.javaScriptCanOpenWindowsAutomatically = false
            settings.setSupportMultipleWindows(false)
            settings.safeBrowsingEnabled = true
            CookieManager.getInstance().setAcceptThirdPartyCookies(this, false)
            webViewClient = CabinetClient()
        }
        root.addView(webView, LinearLayout.LayoutParams(-1, 0, 1f))
    }

    private fun navigate(url: String) {
        if (signingOut || !isInternal(url)) return
        target = url
        loading()
        webView.settings.javaScriptEnabled = true
        webView.loadUrl(url)
    }

    private fun isInternal(url: String) = NavigationPolicy.parse(url)
        ?.let { NavigationPolicy.isInternal(it, origin) } == true

    private fun loading() {
        failed = false
        status.text = "Загрузка…"
        status.visibility = View.VISIBLE
        retry.visibility = View.GONE
        webView.visibility = View.VISIBLE
    }

    private fun failure(message: String) {
        failed = true
        webView.visibility = View.GONE
        status.text = message
        status.visibility = View.VISIBLE
        retry.visibility = View.VISIBLE
    }

    private fun openBrowser(uri: URI) {
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(uri.toASCIIString())).apply {
                addCategory(Intent.CATEGORY_BROWSABLE)
            })
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(this, "Браузер недоступен", Toast.LENGTH_SHORT).show()
        }
    }

    private inner class CabinetClient : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            if (view !== webView || signingOut) return true
            val uri = NavigationPolicy.parse(request.url.toString()) ?: return true
            if (NavigationPolicy.isInternal(uri, origin)) return false
            if (request.isForMainFrame && NavigationPolicy.isBrowserLink(uri)) {
                openBrowser(uri)
                // A redirect may occur before the cabinet has displayed any page.
                if (status.visibility == View.VISIBLE) failure("Ссылка открыта в браузере.")
            }
            return true
        }

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            val uri = NavigationPolicy.parse(request.url.toString())
            val allowed = uri != null && if (request.isForMainFrame) {
                NavigationPolicy.isInternal(uri, origin)
            } else {
                NavigationPolicy.isResource(uri, origin)
            }
            if (allowed) return null
            return WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden", emptyMap(),
                ByteArrayInputStream(ByteArray(0)))
        }

        override fun onPageStarted(view: WebView, url: String, favicon: android.graphics.Bitmap?) {
            if (view !== webView || signingOut) return
            if (!isInternal(url)) {
                view.settings.javaScriptEnabled = false
                view.stopLoading()
                if (!failed) failure("Переход заблокирован.")
                return
            }
            view.settings.javaScriptEnabled = true
            target = url
            loading()
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String, isReload: Boolean) {
            if (view !== webView || signingOut) return
            if (isInternal(url)) {
                target = url
            } else if (view.url == url && !failed) {
                // Vue Router can change the route with History API without a new page load.
                view.settings.javaScriptEnabled = false
                view.stopLoading()
                failure("Переход заблокирован.")
                NavigationPolicy.parse(url)?.takeIf(NavigationPolicy::isBrowserLink)?.let(::openBrowser)
            }
        }

        override fun onPageFinished(view: WebView, url: String) {
            if (view !== webView || signingOut || failed || !isInternal(url)) return
            status.visibility = View.GONE
            CookieManager.getInstance().flush()
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (view === webView && !signingOut && !failed && request.isForMainFrame) {
                failure("Не удалось загрузить кабинет. Проверьте соединение и повторите.")
            }
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, errorResponse: WebResourceResponse) {
            if (view === webView && !signingOut && request.isForMainFrame) {
                failure("Сервис временно недоступен (${errorResponse.statusCode}). Повторите попытку.")
            }
        }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            handler.cancel()
            if (view === webView && !signingOut) {
                failure("Не удалось проверить сертификат сервера. Повторите позже.")
            }
        }
    }

    private fun logout() {
        if (signingOut) return
        signingOut = true
        toolbarActions.forEach { it.isEnabled = false }
        val api = ActivityImportApi()
        val appContext = applicationContext
        api.currentCookie()?.let { cookie ->
            // Revoke the session captured at logout, even if a new login begins while the server responds.
            CoroutineScope(Dispatchers.Main.immediate).launch {
                try {
                    api.logout(cookie)
                } catch (_: Exception) {
                    Toast.makeText(appContext,
                        "Сессия на устройстве удалена. Сервер не подтвердил выход.", Toast.LENGTH_LONG).show()
                }
            }
        }
        retry.visibility = View.GONE
        status.text = "Выход…"
        status.visibility = View.VISIBLE
        destroyWebView(clear = true)
        CookieManager.getInstance().removeAllCookies {
            CookieManager.getInstance().flush()
            WebStorage.getInstance().deleteAllData()
            if (isFinishing || isDestroyed) return@removeAllCookies
            createWebView()
            signingOut = false
            toolbarActions.forEach { it.isEnabled = true }
            navigate("$origin/app/login")
        }
    }

    private fun destroyWebView(clear: Boolean = false) {
        webView.stopLoading()
        if (clear) {
            webView.clearCache(true)
            webView.clearHistory()
            webView.clearFormData()
        }
        root.removeView(webView)
        webView.destroy()
    }

    private fun back() {
        if (signingOut) return
        if (webView.canGoBack()) {
            val history = webView.copyBackForwardList()
            val previous = history.getItemAtIndex(history.currentIndex - 1).url
            if (!isInternal(previous)) {
                navigate("$origin/app")
                return
            }
            webView.settings.javaScriptEnabled = true
            failed = false
            webView.visibility = View.VISIBLE
            status.visibility = View.GONE
            retry.visibility = View.GONE
            webView.goBack()
        } else finish()
    }

    @Deprecated("Legacy Android back dispatch")
    override fun onBackPressed() = back()

    override fun onDestroy() {
        if (!signingOut) destroyWebView()
        super.onDestroy()
    }
}
