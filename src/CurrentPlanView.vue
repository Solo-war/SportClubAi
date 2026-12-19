<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'
import DecisionExplanation from './DecisionExplanation.vue'
import { goals, weekdays } from './profileLabels.js'

const router = useRouter()
const plan = ref(null)
const error = ref(null)
const pending = ref(true)
let operation = 0

const blockedMessages = {
  PROFILE_INCOMPLETE: 'Завершите или отмените черновик анкеты.',
  CHECK_UNAVAILABLE: 'Сведения для проверки временно недоступны. Повторите загрузку.',
  REVALIDATION_REQUIRED: 'Условия изменились. Проверьте план перед выполнением.',
  PLAN_PAUSED: 'План приостановлен. Обнаружен конфликт, требуется пересмотр.',
}
const validationReasons = {
  KNOWN_CONTRAINDICATION: 'Обнаружено совпадение с ограничением клиента.',
  LIMITATION_EVIDENCE_MISSING: 'Недостаточно сведений, чтобы проверить ограничения.',
  CATALOG_NOT_VERIFIED: 'Сведения об упражнении требуют проверки.',
  CATALOG_DATA_INCOMPLETE: 'В каталоге не хватает сведений об упражнении.',
  EQUIPMENT_UNAVAILABLE: 'Для плана требуется недоступное оборудование.',
  GOAL_MISMATCH: 'Упражнение не соответствует цели плана.',
  SESSION_TIME_LIMIT_EXCEEDED: 'Занятие превышает выбранный лимит времени.',
  INVALID_SCHEDULE: 'Расписание больше не соответствует анкете.',
  EMPTY_PLAN: 'В плане отсутствуют позиции.',
}
const statuses = { active: 'Активный', paused: 'Приостановлен', superseded: 'Заменён' }

const kpiSummary = computed(() => {
  const current = plan.value
  if (!current) return null
  const sessions = current.sessions ?? []
  const sessionDays = sessions
    .map((s) => weekdays[s.weekday - 1])
    .filter(Boolean)
    .join(', ')
  const primaryFocus = sessions
    .flatMap((s) => s.positions ?? [])
    .map((p) => p.slot_focus)
    .find(Boolean)
  const focusLabel = primaryFocus ? (goals[primaryFocus] ?? primaryFocus) : null
  const minutesList = sessions
    .map((s) => s.checked_estimated_total_minutes ?? s.estimated_total_minutes)
    .filter((m) => typeof m === 'number' && Number.isFinite(m))
  const durationRange = minutesList.length
    ? (Math.min(...minutesList) === Math.max(...minutesList)
      ? `${Math.min(...minutesList)} мин`
      : `${Math.min(...minutesList)}–${Math.max(...minutesList)} мин`)
    : '—'
  const preferredMinutes = current.explanation?.preferred_session_minutes
  return {
    frequencyValue: `${sessions.length} зан. / нед.`,
    frequencyMeta: [focusLabel, sessionDays].filter(Boolean).join(' · ') || 'Недельное расписание',
    durationValue: durationRange,
    durationMeta: preferredMinutes != null ? `Ориентир: ${preferredMinutes} мин` : 'Расчёт по сессиям',
    statusValue: current.execution_allowed ? 'Допуск открыт' : 'Требуется проверка',
    statusMeta: `Версия ${current.version_no} · ${statuses[current.version_status] ?? current.version_status}`,
  }
})

async function run(action) {
  const current = ++operation
  error.value = null
  pending.value = true
  try {
    await action(() => current === operation)
  } catch (failure) {
    if (current !== operation) return
    if (failure.status === 401) {
      plan.value = null
      await router.replace('/app/login')
    } else error.value = failure
  } finally {
    if (current === operation) pending.value = false
  }
}

function load() {
  return run(async (isCurrent) => {
    const { current } = await api('/plans/current')
    if (isCurrent()) plan.value = current
  })
}

function revalidate() {
  if (pending.value || !plan.value) return
  const versionId = plan.value.plan_version_id
  return run(async (isCurrent) => {
    await api('/plans/current/revalidate', { method: 'POST', body: { plan_version_id: versionId } })
    if (!isCurrent()) return
    const { current } = await api('/plans/current')
    if (isCurrent()) plan.value = current
  })
}

onMounted(load)
onBeforeUnmount(() => { operation += 1 })
</script>

<template>
  <main class="cabinet current-plan">
    <header class="plan-heading">
      <div class="plan-heading-copy">
        <p class="eyebrow">Персональная программа</p>
        <h1>Мой план</h1>
        <p class="plan-subtitle">Ваши занятия на неделю и текущий допуск к выполнению.</p>
      </div>
      <div class="plan-header-actions">
        <RouterLink class="lab-btn-primary header-action-btn" to="/app/workouts">Записать тренировку</RouterLink>
        <RouterLink
          v-if="plan?.version_status === 'active'"
          class="header-secondary-btn"
          :to="{ path: '/app/plans/new', query: { mode: 'soft_return', base_plan_version_id: plan.plan_version_id } }"
        >
          Щадящий возврат после перерыва
        </RouterLink>
      </div>
    </header>
    <p v-if="pending" class="plan-loading" role="status">Загружаем и проверяем план…</p>
    <div v-if="error" class="plan-error" role="alert">
      <p>{{ error.message }}</p>
      <RouterLink v-if="error.code === 'PROFILE_INCOMPLETE'" to="/app/questionnaire">Открыть анкету</RouterLink>
      <button v-else type="button" :disabled="pending" @click="load">Обновить план</button>
    </div>

    <template v-if="plan">
      <section v-if="kpiSummary" class="lab-kpi-grid plan-kpi-grid" aria-label="Сводка плана">
        <div class="lab-kpi">
          <div class="lab-kpi-label">Частота и фокус</div>
          <div class="lab-kpi-value">{{ kpiSummary.frequencyValue }}</div>
          <div class="kpi-meta">{{ kpiSummary.frequencyMeta }}</div>
        </div>
        <div class="lab-kpi">
          <div class="lab-kpi-label">Длительность занятия</div>
          <div class="lab-kpi-value">{{ kpiSummary.durationValue }}</div>
          <div class="kpi-meta">{{ kpiSummary.durationMeta }}</div>
        </div>
        <div class="lab-kpi">
          <div class="lab-kpi-label">Статус и допуск</div>
          <div class="lab-kpi-value" :class="plan.execution_allowed ? 'kpi-ok' : 'kpi-warn'">{{ kpiSummary.statusValue }}</div>
          <div class="kpi-meta">{{ kpiSummary.statusMeta }}</div>
        </div>
      </section>

      <div class="plan-state" :class="plan.execution_allowed ? 'plan-state--active' : 'plan-state--blocked'">
        <div class="plan-state-copy">
          <p class="plan-version lab-num">Версия {{ plan.version_no }} · {{ statuses[plan.version_status] }}</p>
          <p v-if="plan.execution_allowed" class="plan-state-message" role="status">План доступен к выполнению</p>
          <p v-else class="plan-state-message">{{ blockedMessages[plan.blocked_reason] ?? 'Для выполнения плана требуется проверка.' }}</p>
        </div>
        <ul v-if="!plan.execution_allowed && plan.reason_codes?.length" class="plan-reasons">
          <li v-for="(code, index) in plan.reason_codes" :key="`${code}-${index}`">
            {{ validationReasons[code] ?? code }}
          </li>
        </ul>
        <div v-if="!plan.execution_allowed" class="plan-actions">
          <RouterLink v-if="['PROFILE_INCOMPLETE', 'PLAN_PAUSED'].includes(plan.blocked_reason)" to="/app/questionnaire">Уточнить анкету</RouterLink>
          <button v-else-if="plan.blocked_reason === 'CHECK_UNAVAILABLE'" type="button" :disabled="pending" @click="load">Повторить загрузку</button>
          <button v-else type="button" :disabled="pending" @click="revalidate">Проверить план</button>
        </div>
      </div>

      <DecisionExplanation :explanation="plan.explanation" class="plan-explanation" />

      <section class="schedule" aria-labelledby="schedule-title">
        <div class="schedule-heading">
          <p class="eyebrow">Расписание</p>
          <h2 id="schedule-title">На этой неделе</h2>
        </div>
        <div class="session-grid">
          <section v-for="session in plan.sessions" :key="session.session_id ?? session.weekday" class="form-panel session">
            <header class="session-heading">
              <h3>{{ weekdays[session.weekday - 1] }}</h3>
              <strong class="session-duration lab-num">{{ session.checked_estimated_total_minutes ?? session.estimated_total_minutes }} минут</strong>
            </header>
            <ol class="exercise-list">
              <li v-for="(position, index) in session.positions" :key="position.item_id ?? index" class="lab-row exercise-item">
                <div class="exercise-main">
                  <strong class="exercise-name">{{ position.display_name ?? position.exercise_iri }}</strong>
                  <div class="exercise-prescription lab-num" v-if="position.prescription.kind === 'timed'">
                    {{ position.prescription.sets }} подходов · {{ position.prescription.duration_seconds }} секунд
                  </div>
                  <div class="exercise-prescription lab-num" v-else>
                    {{ position.prescription.sets }} подходов · {{ position.prescription.reps }} повторений
                  </div>
                  <div class="exercise-rest lab-num" v-if="position.prescription.rest_seconds">Отдых {{ position.prescription.rest_seconds }} секунд</div>
                </div>
                <RouterLink v-if="position.item_id" class="replace-position" :to="{ path: '/app/plans/new', query: { mode: 'replace_item', base_plan_version_id: plan.plan_version_id, item_id: position.item_id, item_name: position.display_name ?? position.exercise_iri } }">Заменить позицию</RouterLink>
              </li>
            </ol>
          </section>
        </div>
      </section>
      <div class="plan-footer-links">
        <RouterLink to="/app/workouts">Открыть журнал тренировок</RouterLink>
        <RouterLink to="/app/messages">Сообщения</RouterLink>
        <RouterLink to="/app/profile">Вернуться к профилю</RouterLink>
      </div>
    </template>
    <template v-else>
      <p v-if="!pending && !error" class="empty-plan"><RouterLink to="/app/plans/new">Подобрать план</RouterLink></p>
      <div class="plan-footer-links">
        <RouterLink to="/app/messages">Сообщения</RouterLink>
        <RouterLink to="/app/profile">Вернуться к профилю</RouterLink>
      </div>
    </template>
  </main>
</template>

<style scoped>
.current-plan {
  width: min(100% - 2rem, 72rem);
}
.plan-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 1rem 1.5rem;
  margin-bottom: 1.5rem;
}
.plan-heading-copy {
  min-width: 0;
}
.eyebrow {
  margin: 0 0 0.35rem;
  color: var(--accent);
  font-size: 0.74rem;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
.plan-heading h1 {
  margin: 0;
  font-size: clamp(1.9rem, 4.2vw, 2.75rem);
}
.plan-subtitle {
  margin: 0.45rem 0 0;
  color: var(--text-muted);
}
.plan-header-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.65rem;
}
.header-action-btn,
.header-secondary-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 2.6rem;
  padding: 0.45rem 1rem;
  border-radius: var(--radius);
  text-decoration: none;
  font-size: 0.88rem;
  white-space: nowrap;
}
.header-action-btn {
  color: var(--accent-contrast);
}
.header-secondary-btn {
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-primary);
  font-weight: 500;
}
.header-secondary-btn:hover {
  border-color: var(--accent);
  background: var(--surface-elevated);
}
.plan-kpi-grid {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-bottom: 1rem;
}
.kpi-meta {
  margin-top: 0.25rem;
  color: var(--text-muted);
  font-size: 0.78rem;
  overflow-wrap: anywhere;
}
.kpi-ok {
  color: var(--accent);
}
.kpi-warn {
  color: var(--warning);
}
.plan-loading,
.plan-error,
.empty-plan {
  padding: 1.25rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--surface);
}
.plan-error {
  display: grid;
  justify-items: start;
  gap: 0.75rem;
  border-color: var(--danger);
  background: var(--danger-soft);
}
.plan-error p {
  margin: 0;
  overflow-wrap: anywhere;
}
.plan-state {
  display: grid;
  gap: 0.85rem;
  padding: clamp(1rem, 2.5vw, 1.4rem);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
}
.plan-state--active {
  border-color: rgba(183, 235, 91, 0.4);
  background: var(--accent-soft);
}
.plan-state--blocked {
  border-color: rgba(251, 191, 36, 0.4);
  background: var(--warning-soft);
}
.plan-version {
  margin: 0 0 0.2rem;
  color: var(--text-muted);
  font-size: 0.82rem;
}
.plan-state-message {
  margin: 0;
  color: var(--text-primary);
  font-size: clamp(1.05rem, 1.8vw, 1.3rem);
  font-weight: 700;
  line-height: 1.35;
}
.plan-state--active .plan-state-message[role='status'] {
  color: var(--accent);
}
.plan-reasons {
  margin: 0;
  padding-left: 1.25rem;
  color: var(--text-primary);
  overflow-wrap: anywhere;
}
.plan-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem;
}
.plan-actions :is(a, button) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 2.6rem;
  padding: 0.45rem 1rem;
  border: 1px solid var(--accent);
  border-radius: var(--radius);
  background: var(--accent);
  color: var(--accent-contrast);
  font: inherit;
  font-weight: 700;
  text-decoration: none;
  cursor: pointer;
}
.plan-actions :is(a, button):hover {
  background: var(--accent-hover);
  border-color: var(--accent-hover);
}
.plan-actions button:disabled {
  cursor: wait;
}
.plan-explanation {
  margin-top: 1rem;
}
.schedule {
  margin-top: 1.75rem;
}
.schedule-heading {
  margin-bottom: 1rem;
}
.schedule-heading h2 {
  margin: 0;
  font-size: clamp(1.35rem, 3vw, 1.75rem);
}
.session-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1rem;
}
.session {
  min-width: 0;
  align-content: start;
  gap: 1rem;
  background: var(--surface);
}
.session-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem 1rem;
  padding-bottom: 0.85rem;
  border-bottom: 1px solid var(--border);
}
.session-heading h3 {
  margin: 0;
  font-size: 1.2rem;
}
.session-duration {
  color: var(--accent);
  font-size: 1.05rem;
  white-space: nowrap;
}
.exercise-list {
  display: grid;
  gap: 0.65rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.exercise-item {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 1rem;
  min-width: 0;
  overflow-wrap: anywhere;
}
.exercise-main {
  min-width: 0;
}
.exercise-name {
  display: block;
  font-size: 0.95rem;
}
.exercise-prescription,
.exercise-rest {
  color: var(--text-muted);
  font-size: 0.85rem;
}
.replace-position {
  font-size: 0.84rem;
  font-weight: 600;
  white-space: nowrap;
}
.plan-footer-links {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem 1.5rem;
  margin-top: 1.75rem;
  padding-top: 1rem;
  border-top: 1px solid var(--border);
  font-size: 0.9rem;
}
@media (max-width: 700px) {
  .plan-kpi-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .session-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 480px) {
  .current-plan {
    width: min(100% - 1.25rem, 72rem);
  }
  .plan-header-actions,
  .header-action-btn,
  .header-secondary-btn,
  .plan-actions :is(a, button) {
    width: 100%;
    white-space: normal;
    text-align: center;
  }
}
</style>
