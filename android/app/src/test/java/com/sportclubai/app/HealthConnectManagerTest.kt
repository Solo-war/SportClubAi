package com.sportclubai.app

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant

class HealthConnectManagerTest {
    private val now = Instant.parse("2026-12-18T10:00:00Z")
    private val record = ActivityRecord("steps", "id-1", "com.example.synthetic", now.minusSeconds(120),
        now.minusSeconds(60), now.minusSeconds(30), steps = 123)
    private val provider = FakeProvider()
    private val api = FakeApi()
    private val manager = HealthConnectManager(provider, api) { now }

    @Test fun unsupportedUnavailableAndDeniedDoNotReadOrUseNetwork() = runBlocking {
        for (status in listOf(ProviderStatus.UNAVAILABLE, ProviderStatus.UPDATE_REQUIRED)) {
            provider.state = status
            rejected { manager.prepare() }
        }
        provider.state = ProviderStatus.AVAILABLE
        provider.granted = false
        rejected { manager.prepare() }
        assertEquals(0, provider.reads)
        assertEquals(0, api.consentReads)
        assertEquals(0, api.batches.size)
    }

    @Test fun revokedConsentDoesNotReadOrUpload() = runBlocking {
        api.state = api.state.copy(active = false)
        rejected { manager.prepare() }
        assertEquals(0, provider.reads)
        assertEquals(0, api.batches.size)
    }

    @Test fun duplicateRecordsAndThirtyDayBoundaryAndBatchLimit() = runBlocking {
        val records = (1..201).map { record.copy(recordId = "id-$it") }
        provider.records = records + record + record.copy(recordId = "future", end = now.plusSeconds(1)) +
            record.copy(recordId = "old", start = now.minusSeconds(31L * 86400))
        val preview = manager.prepare()
        assertEquals(201, preview.records.size)
        val result = manager.send(preview)
        assertEquals(listOf(100, 100, 1), api.batches.map { it.size })
        assertEquals(201, result.inserted)
        assertEquals(201, api.batches.flatten().distinct().size)
    }

    @Test fun revokedPermissionAfterPreviewMakesNoFurtherNetworkCall() = runBlocking {
        val preview = manager.prepare()
        val callsBeforeSend = api.consentReads
        provider.granted = false
        rejected { manager.send(preview) }
        assertEquals(callsBeforeSend, api.consentReads)
        assertTrue(api.batches.isEmpty())
    }

    @Test fun changedSessionDuringReadCancelsPreparedData() = runBlocking {
        provider.afterRead = { api.session = "other" }
        rejected { manager.prepare() }
        assertTrue(api.batches.isEmpty())
    }

    @Test fun changedAccountConsentOrSessionAfterPreviewPreventsUpload() = runBlocking {
        val preview = manager.prepare()
        api.state = api.state.copy(clientId = "other-client")
        rejected { manager.send(preview) }
        api.state = preview.consent.copy(version = "new-version")
        rejected { manager.send(preview) }
        api.state = preview.consent.copy(active = false)
        rejected { manager.send(preview) }
        api.state = preview.consent
        api.session = "other-session"
        rejected { manager.send(preview) }
        assertTrue(api.batches.isEmpty())
    }

    @Test fun changedSessionBetweenConsentCheckAndUploadPreventsUpload() = runBlocking {
        val preview = manager.prepare()
        api.onConsent = { api.session = "new-session" }
        rejected { manager.send(preview) }
        assertTrue(api.batches.isEmpty())
    }

    @Test fun cancellationDuringReadDoesNotSend() = runBlocking {
        val entered = CompletableDeferred<Unit>()
        provider.afterRead = { entered.complete(Unit); awaitCancellation() }
        val job = launch { manager.prepare() }
        entered.await()
        job.cancelAndJoin()
        assertTrue(api.batches.isEmpty())
    }

    @Test fun onlyExactSessionCookieIsUsedAndDuplicatesFailClosed() {
        assertEquals("sportclub_session=abc_DEF-123", ActivityImportApi.sessionCookie("theme=dark; sportclub_session=abc_DEF-123; other=hello"))
        assertNull(ActivityImportApi.sessionCookie("other_sportclub_session=abc; theme=dark"))
        assertNull(ActivityImportApi.sessionCookie("sportclub_session=abc; sportclub_session=def"))
        assertNull(ActivityImportApi.sessionCookie("sportclub_session=abc\nInjected: header"))
        assertNull(ActivityImportApi.sessionCookie("sportclub_session="))
    }

    private suspend fun rejected(block: suspend () -> Unit) {
        try {
            block()
            fail("Expected a rejected import")
        } catch (_: ImportRejected) {
        }
    }

    private inner class FakeProvider : HealthDataProvider {
        var state = ProviderStatus.AVAILABLE
        var granted = true
        var reads = 0
        var records = listOf(record)
        var afterRead: suspend () -> Unit = {}
        override fun status() = state
        override suspend fun hasPermissions() = granted
        override suspend fun read(start: Instant, end: Instant): List<ActivityRecord> {
            reads++
            afterRead()
            return records
        }
    }

    private class FakeApi : ActivityImportGateway {
        var session = "session"
        var state = ConsentState("client", "version", true, null)
        var consentReads = 0
        var onConsent = {}
        val batches = mutableListOf<List<ActivityRecord>>()
        override fun currentSession() = session
        override suspend fun consent(session: String): ConsentState {
            assertEquals(this.session, session)
            consentReads++
            onConsent()
            return state
        }
        override suspend fun importBatch(session: String, version: String, records: List<ActivityRecord>): ImportResult {
            assertEquals(this.session, session)
            assertEquals(state.version, version)
            batches.add(records)
            return ImportResult(records.size, 0, 0)
        }
    }
}
