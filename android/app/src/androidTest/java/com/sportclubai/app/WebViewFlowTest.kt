package com.sportclubai.app

import android.net.Uri
import android.os.SystemClock
import android.view.KeyEvent
import android.view.View
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.widget.Button
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

@RunWith(AndroidJUnit4::class)
class WebViewFlowTest {
    private val origin = BuildConfig.SPORTCLUB_BASE_URL

    @Test fun shellRejectsUntrustedResourcesAndDocuments() {
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val view = web(activity)
                val client = view.webViewClient
                assertNull(client.shouldInterceptRequest(view, request("$origin/app", true)))
                assertNull(client.shouldInterceptRequest(view, request("$origin/assets/main.js", false)))
                assertEquals(403, client.shouldInterceptRequest(view, request("$origin/assets/main.js", true))?.statusCode)
                assertEquals(403, client.shouldInterceptRequest(view, request("https://evil.example/app", true))?.statusCode)
                assertEquals(403, client.shouldInterceptRequest(view, request("https://evil.example/evil.js", false))?.statusCode)
                assertTrue(client.shouldOverrideUrlLoading(view, request("javascript:alert(1)", true)))
                assertTrue(client.shouldOverrideUrlLoading(view, request("https://evil.example/app", false)))
                assertFalse(view.settings.allowFileAccess)
                assertFalse(view.settings.allowContentAccess)
                assertFalse(CookieManager.getInstance().acceptThirdPartyCookies(view))
            }
        }
    }

    @Test fun networkFailureShowsRetryAndLogoutClearsSession() {
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                web(activity).settings.blockNetworkLoads = true
                click(activity, "План")
            }
            waitFor { visible(scenario, "retry") }
            scenario.onActivity { activity ->
                val manager = CookieManager.getInstance()
                manager.setCookie(origin, "shell_test_cookie=synthetic; Secure; Path=/")
                assertTrue(manager.getCookie(origin).orEmpty().contains("shell_test_cookie="))
                click(activity, "Выйти")
            }
            waitFor {
                var recreated = false
                scenario.onActivity { recreated = it.window.decorView.findViewWithTag<WebView>("cabinet") != null }
                recreated && !CookieManager.getInstance().getCookie(origin).orEmpty().contains("shell_test_cookie=")
            }
            scenario.onActivity { activity ->
                assertFalse(web(activity).canGoBack())
            }
        }
    }

    @Test fun untrustedCertificateCannotDisplayPage() {
        assumeTrue("Build against a dedicated origin with an untrusted certificate",
            InstrumentationRegistry.getArguments().getString("tlsFailureExpected") == "true")
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            repeat(2) {
                waitFor {
                    var result = false
                    scenario.onActivity { activity ->
                        val status = activity.window.decorView.findViewWithTag<TextView>("status")
                        result = status.isShown && status.text.contains("сертификат") && !web(activity).isShown
                    }
                    result
                }
                scenario.onActivity { activity ->
                    activity.window.decorView.findViewWithTag<Button>("retry").performClick()
                }
            }
        }
    }

    @Test fun loginPlanMessagesBackOfflineAndRetryOnSyntheticServer() {
        val args = InstrumentationRegistry.getArguments()
        val username = args.getString("syntheticUsername")
        val password = args.getString("syntheticPassword")
        assumeTrue("A dedicated HTTPS synthetic account is required", !origin.endsWith(".invalid") &&
            !username.isNullOrBlank() && !password.isNullOrBlank())
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { activity -> click(activity, "Выйти") }
            waitFor { js(scenario, "document.querySelector('input[autocomplete=username]') !== null") == "true" }
            js(scenario, """
                (() => {
                    const set = (name, value) => {
                        const field = document.querySelector('input[autocomplete=' + name + ']');
                        field.value = value;
                        field.dispatchEvent(new Event('input', { bubbles: true }));
                    };
                    set('username', ${JSONObject.quote(username)});
                    set('current-password', ${JSONObject.quote(password)});
                    document.querySelector('button[type=submit]').click();
                })()
            """.trimIndent())
            waitFor { js(scenario, "location.pathname !== '/app/login'") == "true" }
            scenario.onActivity { activity -> click(activity, "План") }
            waitFor { js(scenario, "Boolean(document.querySelector('.plan-state'))") == "true" }
            scenario.onActivity { activity -> click(activity, "Сообщения") }
            waitFor { js(scenario, "Boolean(document.querySelector('.messages-section'))") == "true" }
            InstrumentationRegistry.getInstrumentation().sendKeyDownUpSync(KeyEvent.KEYCODE_BACK)
            waitFor { js(scenario, "Boolean(document.querySelector('.plan-state'))") == "true" }
            scenario.onActivity { activity ->
                web(activity).settings.blockNetworkLoads = true
                click(activity, "Сообщения")
            }
            waitFor { visible(scenario, "retry") }
            scenario.onActivity { activity ->
                web(activity).settings.blockNetworkLoads = false
                activity.window.decorView.findViewWithTag<Button>("retry").performClick()
            }
            waitFor { js(scenario, "Boolean(document.querySelector('.messages-section'))") == "true" }
            scenario.onActivity { activity -> click(activity, "Выйти") }
            waitFor { js(scenario, "document.querySelector('input[autocomplete=username]') !== null") == "true" }
            scenario.onActivity { activity -> assertFalse(web(activity).canGoBack()) }
        }
    }

    private fun web(activity: MainActivity): WebView = activity.window.decorView.findViewWithTag("cabinet")

    private fun click(activity: MainActivity, label: String) {
        val buttons = ArrayList<View>()
        activity.window.decorView.findViewsWithText(buttons, label, View.FIND_VIEWS_WITH_TEXT)
        buttons.filterIsInstance<Button>().first { it.text == label }.performClick()
    }

    private fun visible(scenario: ActivityScenario<MainActivity>, tag: String): Boolean {
        var result = false
        scenario.onActivity { result = it.window.decorView.findViewWithTag<View>(tag).isShown }
        return result
    }

    private fun js(scenario: ActivityScenario<MainActivity>, script: String): String? {
        val latch = CountDownLatch(1)
        var result: String? = null
        scenario.onActivity { activity ->
            web(activity).evaluateJavascript(script) { result = it; latch.countDown() }
        }
        latch.await(2, TimeUnit.SECONDS)
        return result
    }

    private fun waitFor(condition: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + 30_000
        while (SystemClock.elapsedRealtime() < deadline) {
            if (condition()) return
            SystemClock.sleep(200)
        }
        fail("Timed out waiting for expected WebView state")
    }

    private fun request(url: String, mainFrame: Boolean) = object : WebResourceRequest {
        override fun getUrl(): Uri = Uri.parse(url)
        override fun isForMainFrame() = mainFrame
        override fun isRedirect() = false
        override fun hasGesture() = false
        override fun getMethod() = "GET"
        override fun getRequestHeaders(): Map<String, String> = emptyMap()
    }
}
