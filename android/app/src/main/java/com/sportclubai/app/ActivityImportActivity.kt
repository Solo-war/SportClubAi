package com.sportclubai.app

import android.app.Activity
import android.app.AlertDialog
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.health.connect.client.PermissionController
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.time.Instant

private const val rationale = "SportClubAI запрашивает чтение шагов и занятий из Health Connect за последние 30 дней. " +
    "Данные передаются в ваш кабинет по HTTPS только после согласия, подготовки списка и отдельного подтверждения. " +
    "Передаются тип записи, время, источник, идентификатор записи и количество шагов или тип занятия. " +
    "Данные пульса, маршрута и другие медицинские данные не читаются. " +
    "Вы можете отозвать согласие, отозвать системные разрешения и отдельно удалить импортированные записи."

class ActivityImportActivity : ComponentActivity() {
    private val api = ActivityImportApi()
    private val provider by lazy { AndroidHealthDataProvider(applicationContext) }
    private val manager by lazy { HealthConnectManager(provider, api) }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var operation: Job? = null
    private var preview: ImportPreview? = null
    private var entrySession: String? = null
    private lateinit var content: LinearLayout
    private lateinit var providerStatus: TextView
    private lateinit var consentStatus: TextView
    private lateinit var previewStatus: TextView
    private lateinit var status: TextView
    private lateinit var send: Button
    private lateinit var cancel: Button
    private val actions = mutableListOf<Button>()
    private val permissionLauncher = registerForActivityResult(PermissionController.createRequestPermissionResultContract()) {
        refreshProvider()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        entrySession = api.currentSession()
        content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(16, 16, 16, 16)
        }
        val scroll = ScrollView(this).apply {
            addView(content)
            setOnApplyWindowInsetsListener { view, insets ->
                @Suppress("DEPRECATION")
                view.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
                    insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
                insets
            }
        }
        text("Импорт активности").textSize = 24f
        text(rationale)
        providerStatus = text("Health Connect: проверка…")
        action("Разрешения Health Connect") {
            try {
                if (provider.status() == ProviderStatus.AVAILABLE) {
                    permissionLauncher.launch(AndroidHealthDataProvider.permissions)
                } else refreshProvider()
            } catch (_: Exception) {
                providerStatus.text = "Health Connect недоступен. Установите или обновите приложение."
            }
        }
        action("Отозвать системные разрешения") {
            runOperation(requireAccount = false) {
                provider.revokePermissions()
                discardPreview()
                showProviderStatus()
            }
        }
        consentStatus = text("Согласие: не проверено")
        action("Проверить согласие") {
            runOperation { showConsent(api.consent(session())) }
        }
        action("Разрешить передачу активности") {
            confirm("Согласие на передачу", rationale, "Разрешить") {
                runOperation { showConsent(api.consentAction(session(), "POST")) }
            }
        }
        action("Отозвать согласие") {
            runOperation {
                discardPreview()
                showConsent(api.consentAction(session(), "DELETE"))
            }
        }
        action("Подготовить данные за 30 дней") {
            runOperation {
                discardPreview()
                val prepared = manager.prepare()
                if (prepared.session != session()) throw ImportRejected("Сессия изменилась.")
                preview = prepared
                showConsent(prepared.consent)
                val records = prepared.records
                val steps = records.count { it.recordType == "steps" }
                val sessions = records.count { it.recordType == "exercise_session" }
                val sources = records.map { it.sourcePackage }.distinct().sorted().joinToString(", ")
                previewStatus.text = if (records.isEmpty()) "За период нет подходящих записей." else
                    "Подготовлено ${records.size} записей: шаги — $steps, занятия — $sessions.\n" +
                        "Источники: $sources\nПериод: ${records.minOf { it.start }} — ${records.maxOf { it.end }}"
            }
        }
        previewStatus = text("")
        send = action("Подтвердить передачу") {
            val prepared = preview ?: return@action
            runOperation {
                discardPreview()
                val result = manager.send(prepared)
                status.text = "Синхронизация Health Connect ${Instant.now()}\n" +
                    "Добавлено: ${result.inserted}, обновлено: ${result.updated}, без изменений: ${result.unchanged}."
            }
        }
        action("Удалить импортированные записи") {
            confirm("Удалить импортированные записи?", "Будут удалены только ваши импортированные записи Health Connect.", "Удалить") {
                runOperation {
                    discardPreview()
                    status.text = "Удалено записей: ${api.deleteImported(session())}."
                }
            }
        }
        status = text("").apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        cancel = Button(this).apply {
            text = "Отменить"
            setOnClickListener { cancelOperation(showStatus = true) }
            content.addView(this)
        }
        Button(this).apply {
            text = "Вернуться в кабинет"
            setOnClickListener { finish() }
            content.addView(this)
        }
        setContentView(scroll)
        updateButtons()
    }

    override fun onResume() {
        super.onResume()
        if (entrySession != api.currentSession()) consentStatus.text = "Сессия изменилась. Откройте импорт заново."
        refreshProvider()
    }

    override fun onPause() {
        cancelOperation(showStatus = false)
        super.onPause()
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    private fun session(): String = entrySession?.takeIf { it == api.currentSession() }
        ?: throw ImportRejected("Войдите в кабинет клиента и откройте импорт заново.")

    private fun updateButtons() {
        val busy = operation != null
        actions.forEach { it.isEnabled = !busy }
        send.isEnabled = !busy && preview?.records?.isNotEmpty() == true
        cancel.isEnabled = busy || preview != null
    }

    private fun runOperation(requireAccount: Boolean = true, block: suspend () -> Unit) {
        if (operation != null) return
        val task = scope.launch(start = CoroutineStart.LAZY) {
            val running = coroutineContext[Job]
            try {
                status.text = ""
                if (requireAccount) session()
                block()
                if (requireAccount) session()
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: ImportRejected) {
                discardPreview()
                if (entrySession != api.currentSession()) consentStatus.text = "Сессия изменилась. Откройте импорт заново."
                status.text = error.message
            } catch (_: SecurityException) {
                discardPreview()
                status.text = "Разрешения Health Connect отозваны или недоступны."
            } catch (_: Exception) {
                discardPreview()
                status.text = "Не удалось завершить действие. Проверьте соединение и Health Connect."
            } finally {
                if (operation === running) {
                    operation = null
                    updateButtons()
                }
            }
        }
        operation = task
        updateButtons()
        task.start()
    }

    private fun discardPreview() {
        preview = null
        previewStatus.text = ""
    }

    private fun cancelOperation(showStatus: Boolean) {
        val wasActive = operation != null || preview != null
        val running = operation
        operation = null
        running?.cancel()
        discardPreview()
        if (showStatus && wasActive) status.text = "Импорт отменён. Уже принятые сервером пакеты сохранены."
        updateButtons()
    }

    private fun refreshProvider() = runOperation(requireAccount = false) { showProviderStatus() }

    private suspend fun showProviderStatus() {
        providerStatus.text = when (provider.status()) {
            ProviderStatus.UNAVAILABLE -> "Health Connect недоступен на устройстве."
            ProviderStatus.UPDATE_REQUIRED -> "Установите или обновите Health Connect."
            ProviderStatus.AVAILABLE -> if (provider.hasPermissions()) "Health Connect: разрешения выданы."
                else "Health Connect: разрешения не выданы или отозваны."
        }
    }

    private fun showConsent(consent: ConsentState) {
        session()
        consentStatus.text = when {
            consent.active -> "Согласие на передачу действует."
            consent.revokedAt != null -> "Согласие отозвано ${consent.revokedAt}."
            else -> "Согласие на передачу не выдано."
        }
    }

    private fun text(value: String) = TextView(this).apply {
        text = value
        textSize = 16f
        setPadding(0, 8, 0, 8)
        content.addView(this)
    }

    private fun action(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        setOnClickListener { onClick() }
        content.addView(this)
        actions.add(this)
    }

    private fun confirm(title: String, message: String, positive: String, onAccept: () -> Unit) {
        AlertDialog.Builder(this).setTitle(title).setMessage(message)
            .setNegativeButton("Отмена", null).setPositiveButton(positive) { _, _ -> onAccept() }.show()
    }
}

class HealthPermissionsActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(ScrollView(this).apply {
            addView(TextView(this@HealthPermissionsActivity).apply {
                text = rationale
                textSize = 16f
                setPadding(24, 48, 24, 48)
            })
        })
    }
}
