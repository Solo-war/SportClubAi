package com.sportclubai.app

import android.webkit.CookieManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.URI
import java.security.MessageDigest
import java.util.UUID
import javax.net.ssl.HttpsURLConnection
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

internal class ActivityImportApi : ActivityImportGateway {
    private val origin = URI(BuildConfig.SPORTCLUB_BASE_URL)

    fun currentCookie(): String? = sessionCookie(CookieManager.getInstance().getCookie("$origin$CONSENT"))
    override fun currentSession() = currentCookie()?.let(::fingerprint)

    override suspend fun consent(session: String): ConsentState = consentAction(session, "GET")

    suspend fun consentAction(session: String, method: String): ConsentState {
        require(method in setOf("GET", "POST", "DELETE"))
        val result = request(session, CONSENT, method)
        return ConsentState(UUID.fromString(result.getString("client_id")).toString(),
            if (result.isNull("consent_version")) null else UUID.fromString(result.getString("consent_version")).toString(),
            result.getBoolean("active"), if (result.isNull("revoked_at")) null else result.getString("revoked_at"))
    }

    override suspend fun importBatch(session: String, version: String, records: List<ActivityRecord>): ImportResult {
        require(records.size in 1..100)
        val body = JSONObject().put("consent_version", version).put("records", JSONArray().apply {
            records.forEach { record -> put(JSONObject().apply {
                put("source", "health_connect")
                put("record_type", record.recordType)
                put("source_record_id", record.recordId)
                put("source_package", record.sourcePackage)
                put("start_at", record.start.toString())
                put("end_at", record.end.toString())
                put("source_modified_at", record.modified?.toString() ?: JSONObject.NULL)
                put("exercise_type", record.exerciseType ?: JSONObject.NULL)
                put("steps", record.steps ?: JSONObject.NULL)
            }) }
        })
        val result = request(session, IMPORT, "POST", body)
        return ImportResult(result.getInt("inserted"), result.getInt("updated"), result.getInt("unchanged"))
    }

    suspend fun deleteImported(session: String): Int = request(session, IMPORT, "DELETE").getInt("deleted")

    suspend fun logout(cookie: String) {
        execute("/api/v1/auth/logout", "POST", cookie)
    }

    private suspend fun request(session: String, path: String, method: String, body: JSONObject? = null): JSONObject {
        val cookie = currentCookie()?.takeIf { fingerprint(it) == session }
            ?: throw ImportRejected("Сессия изменилась. Войдите в кабинет заново.")
        return execute(path, method, cookie, body, session)
    }

    private suspend fun execute(
        path: String,
        method: String,
        cookie: String,
        body: JSONObject? = null,
        expectedSession: String? = null,
    ): JSONObject = withContext(Dispatchers.IO) {
        val uri = URI("$origin$path")
        check(NavigationPolicy.isInternal(uri, origin) && tokenPattern.matches(cookie))
        val connection = uri.toURL().openConnection() as HttpsURLConnection
        suspendCancellableCoroutine { continuation ->
            // Cancel an active HTTP exchange when the foreground import is cancelled.
            continuation.invokeOnCancellation { connection.disconnect() }
            try {
                connection.instanceFollowRedirects = false
                connection.connectTimeout = 5_000
                connection.readTimeout = 10_000
                connection.useCaches = false
                connection.requestMethod = method
                connection.setRequestProperty("Cookie", cookie)
                connection.setRequestProperty("Origin", URI("https", null, origin.host.lowercase(),
                    if (origin.port == 443) -1 else origin.port, null, null, null).toASCIIString())
                connection.setRequestProperty("Accept", "application/json")
                val bytes = body?.toString()?.toByteArray(Charsets.UTF_8)
                if (bytes != null) {
                    connection.doOutput = true
                    connection.setRequestProperty("Content-Type", "application/json")
                    connection.setFixedLengthStreamingMode(bytes.size)
                }
                if (!continuation.isActive) return@suspendCancellableCoroutine
                // Check the currently active cookie immediately before opening the HTTP exchange.
                if (expectedSession != null && currentSession() != expectedSession) {
                    throw ImportRejected("Сессия изменилась. Войдите в кабинет заново.")
                }
                if (bytes != null) connection.outputStream.use { it.write(bytes) }
                val status = connection.responseCode
                if (status !in 200..299) {
                    throw ImportRejected("Сервер отклонил запрос ($status). Проверьте сессию и согласие.")
                }
                val result = JSONObject(connection.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() })
                continuation.resume(result)
            } catch (error: Exception) {
                if (continuation.isActive) continuation.resumeWithException(error)
            } finally {
                connection.disconnect()
            }
        }
    }

    companion object {
        private const val CONSENT = "/api/v1/clients/me/activity-import/consent"
        private const val IMPORT = "/api/v1/workouts/imported-activity"
        private val tokenPattern = Regex("sportclub_session=[A-Za-z0-9_-]+")

        internal fun sessionCookie(cookies: String?): String? = cookies?.split(';')?.map(String::trim)
            ?.filter { it.startsWith("sportclub_session=") }?.singleOrNull()?.takeIf(tokenPattern::matches)

        private fun fingerprint(cookie: String): String = MessageDigest.getInstance("SHA-256")
            .digest(cookie.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    }
}
