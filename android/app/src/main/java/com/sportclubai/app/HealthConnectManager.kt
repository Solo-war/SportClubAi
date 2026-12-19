package com.sportclubai.app

import android.content.Context
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import java.time.Duration
import java.time.Instant

internal enum class ProviderStatus { AVAILABLE, UPDATE_REQUIRED, UNAVAILABLE }

internal class ImportRejected(message: String) : Exception(message)

internal data class ActivityRecord(
    val recordType: String,
    val recordId: String,
    val sourcePackage: String,
    val start: Instant,
    val end: Instant,
    val modified: Instant?,
    val exerciseType: Int? = null,
    val steps: Long? = null,
)

internal data class ConsentState(val clientId: String, val version: String?, val active: Boolean, val revokedAt: String?)
internal data class ImportResult(val inserted: Int, val updated: Int, val unchanged: Int)
internal data class ImportPreview(val session: String, val consent: ConsentState, val records: List<ActivityRecord>)

internal interface HealthDataProvider {
    fun status(): ProviderStatus
    suspend fun hasPermissions(): Boolean
    suspend fun read(start: Instant, end: Instant): List<ActivityRecord>
}

internal interface ActivityImportGateway {
    fun currentSession(): String?
    suspend fun consent(session: String): ConsentState
    suspend fun importBatch(session: String, version: String, records: List<ActivityRecord>): ImportResult
}

internal class HealthConnectManager(
    private val provider: HealthDataProvider,
    private val api: ActivityImportGateway,
    private val now: () -> Instant = Instant::now,
) {
    private suspend fun checkProvider() {
        currentCoroutineContext().ensureActive()
        when (provider.status()) {
            ProviderStatus.UNAVAILABLE -> throw ImportRejected("Health Connect недоступен на устройстве.")
            ProviderStatus.UPDATE_REQUIRED -> throw ImportRejected("Установите или обновите Health Connect.")
            ProviderStatus.AVAILABLE -> Unit
        }
        if (!provider.hasPermissions()) throw ImportRejected("Разрешения Health Connect не выданы или отозваны.")
    }

    private suspend fun checkSession(session: String) {
        currentCoroutineContext().ensureActive()
        if (api.currentSession() != session) throw ImportRejected("Сессия изменилась. Войдите в кабинет заново.")
    }

    private fun activeVersion(consent: ConsentState): String = consent.version?.takeIf { consent.active }
        ?: throw ImportRejected("Требуется действующее согласие на передачу активности.")

    suspend fun prepare(): ImportPreview {
        checkProvider()
        val session = api.currentSession() ?: throw ImportRejected("Войдите в кабинет клиента.")
        val consent = api.consent(session)
        activeVersion(consent)
        checkSession(session)
        checkProvider()
        val end = now()
        val start = end.minus(Duration.ofDays(30))
        val records = provider.read(start, end).filter {
            !it.start.isBefore(start) && !it.end.isAfter(end) && it.end.isAfter(it.start)
        }.distinct()
        checkProvider()
        checkSession(session)
        return ImportPreview(session, consent, records)
    }

    suspend fun send(preview: ImportPreview): ImportResult {
        val version = activeVersion(preview.consent)
        var inserted = 0
        var updated = 0
        var unchanged = 0
        for (batch in preview.records.chunked(100)) {
            checkProvider()
            checkSession(preview.session)
            val consent = api.consent(preview.session)
            if (consent.clientId != preview.consent.clientId || activeVersion(consent) != version) {
                throw ImportRejected("Пользователь или версия согласия изменились. Подготовьте данные заново.")
            }
            checkProvider()
            checkSession(preview.session)
            val end = now()
            if (batch.any { it.start.isBefore(end.minus(Duration.ofDays(30))) || it.end.isAfter(end) }) {
                throw ImportRejected("Период данных изменился. Подготовьте данные заново.")
            }
            val result = api.importBatch(preview.session, version, batch)
            checkSession(preview.session)
            inserted += result.inserted
            updated += result.updated
            unchanged += result.unchanged
        }
        return ImportResult(inserted, updated, unchanged)
    }
}

internal class AndroidHealthDataProvider(private val context: Context) : HealthDataProvider {
    private val client by lazy { HealthConnectClient.getOrCreate(context) }

    override fun status() = when (HealthConnectClient.getSdkStatus(context)) {
        HealthConnectClient.SDK_AVAILABLE -> ProviderStatus.AVAILABLE
        HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED -> ProviderStatus.UPDATE_REQUIRED
        else -> ProviderStatus.UNAVAILABLE
    }

    override suspend fun hasPermissions() = status() == ProviderStatus.AVAILABLE &&
        client.permissionController.getGrantedPermissions().containsAll(permissions)

    suspend fun revokePermissions() {
        if (status() == ProviderStatus.AVAILABLE) client.permissionController.revokeAllPermissions()
    }

    override suspend fun read(start: Instant, end: Instant): List<ActivityRecord> =
        readPages<StepsRecord>(start, end) {
            ActivityRecord("steps", it.metadata.id, it.metadata.dataOrigin.packageName,
                it.startTime, it.endTime, it.metadata.lastModifiedTime, steps = it.count)
        } + readPages<ExerciseSessionRecord>(start, end) {
            ActivityRecord("exercise_session", it.metadata.id, it.metadata.dataOrigin.packageName,
                it.startTime, it.endTime, it.metadata.lastModifiedTime, exerciseType = it.exerciseType)
        }

    private suspend inline fun <reified T : Record> readPages(
        start: Instant,
        end: Instant,
        convert: (T) -> ActivityRecord,
    ): List<ActivityRecord> {
        val records = mutableListOf<ActivityRecord>()
        var token: String? = null
        do {
            currentCoroutineContext().ensureActive()
            if (!hasPermissions()) throw ImportRejected("Разрешения Health Connect отозваны.")
            val page = client.readRecords(ReadRecordsRequest(T::class, TimeRangeFilter.between(start, end), pageToken = token))
            records.addAll(page.records.map(convert))
            if (!page.pageToken.isNullOrEmpty() && page.pageToken == token) throw ImportRejected("Не удалось прочитать все записи Health Connect.")
            token = page.pageToken
        } while (!token.isNullOrEmpty())
        return records
    }

    companion object {
        val permissions = setOf(HealthPermission.getReadPermission(StepsRecord::class),
            HealthPermission.getReadPermission(ExerciseSessionRecord::class))
    }
}
