<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'
import DecisionExplanation from './DecisionExplanation.vue'
import { weekdays } from './profileLabels.js'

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
      <p class="eyebrow">Персональная программа</p>
      <h1>Мой план</h1>
      <p>Ваши занятия на неделю и текущий допуск к выполнению.</p>
    </header>
    <p v-if="pending" class="plan-loading" role="status">Загружаем и проверяем план…</p>
    <div v-if="error" class="plan-error" role="alert">
      <p>{{ error.message }}</p>
      <RouterLink v-if="error.code === 'PROFILE_INCOMPLETE'" to="/app/questionnaire">Открыть анкету</RouterLink>
      <button v-else type="button" :disabled="pending" @click="load">Обновить план</button>
    </div>

    <template v-if="plan">
      <div class="plan-state" :class="plan.execution_allowed ? 'plan-state--active' : 'plan-state--blocked'">
        <div class="plan-state-copy">
          <p class="plan-version">Версия {{ plan.version_no }} · {{ statuses[plan.version_status] }}</p>
          <p v-if="plan.execution_allowed" class="plan-state-message" role="status">План доступен к выполнению</p>
          <p v-else class="plan-state-message">{{ blockedMessages[plan.blocked_reason] ?? 'Для выполнения плана требуется проверка.' }}</p>
        </div>
        <ul v-if="!plan.execution_allowed && plan.reason_codes?.length" class="plan-reasons">
          <li v-for="(code, index) in plan.reason_codes" :key="`${code}-${index}`">
            {{ validationReasons[code] ?? code }}
          </li>
        </ul>
        <div v-if="!plan.execution_allowed || plan.version_status === 'active'" class="plan-actions">
          <template v-if="!plan.execution_allowed">
            <RouterLink v-if="['PROFILE_INCOMPLETE', 'PLAN_PAUSED'].includes(plan.blocked_reason)" to="/app/questionnaire">Уточнить анкету</RouterLink>
            <button v-else-if="plan.blocked_reason === 'CHECK_UNAVAILABLE'" type="button" :disabled="pending" @click="load">Повторить загрузку</button>
            <button v-else type="button" :disabled="pending" @click="revalidate">Проверить план</button>
          </template>
          <RouterLink
            v-if="plan.version_status === 'active'"
            :to="{ path: '/app/plans/new', query: { mode: 'soft_return', base_plan_version_id: plan.plan_version_id } }"
          >
            Щадящий возврат после перерыва
          </RouterLink>
        </div>
      </div>
      <DecisionExplanation :explanation="plan.explanation" />
      <section class="schedule" aria-labelledby="schedule-title">
        <div class="schedule-heading">
          <p class="eyebrow">Расписание</p>
          <h2 id="schedule-title">На этой неделе</h2>
        </div>
        <div class="session-grid">
          <section v-for="session in plan.sessions" :key="session.session_id ?? session.weekday" class="form-panel session">
            <header class="session-heading">
              <h3>{{ weekdays[session.weekday - 1] }}</h3>
              <strong class="session-duration">{{ session.checked_estimated_total_minutes ?? session.estimated_total_minutes }} минут</strong>
            </header>
            <ol class="exercise-list">
              <li v-for="(position, index) in session.positions" :key="position.item_id ?? index">
                <strong class="exercise-name">{{ position.display_name ?? position.exercise_iri }}</strong>
                <div class="exercise-prescription" v-if="position.prescription.kind === 'timed'">
                  {{ position.prescription.sets }} подходов · {{ position.prescription.duration_seconds }} секунд
                </div>
                <div class="exercise-prescription" v-else>
                  {{ position.prescription.sets }} подходов · {{ position.prescription.reps }} повторений
                </div>
                <div class="exercise-rest" v-if="position.prescription.rest_seconds">Отдых {{ position.prescription.rest_seconds }} секунд</div>
                <RouterLink v-if="position.item_id" class="replace-position" :to="{ path: '/app/plans/new', query: { mode: 'replace_item', base_plan_version_id: plan.plan_version_id, item_id: position.item_id, item_name: position.display_name ?? position.exercise_iri } }">Заменить позицию</RouterLink>
              </li>
            </ol>
          </section>
        </div>
      </section>
      <p><RouterLink to="/app/workouts">Открыть журнал тренировок</RouterLink></p>
    </template>
    <p v-else-if="!pending && !error" class="empty-plan"><RouterLink to="/app/plans/new">Подобрать план</RouterLink></p>
    <p class="back-link"><RouterLink to="/app/messages">Сообщения</RouterLink></p>
    <p class="back-link"><RouterLink to="/app/profile">Вернуться к профилю</RouterLink></p>
  </main>
</template>

<style scoped>
.current-plan {
  width: min(100% - 2rem, 72rem);
}
.plan-heading { margin-bottom: 2rem; }
.eyebrow { margin: 0 0 .4rem; color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
.plan-heading h1 { margin: 0; font-size: clamp(2.4rem, 6vw, 4rem); }
.plan-heading > p:last-child { margin: .75rem 0 0; color: var(--text-muted); }
.plan-loading, .plan-error, .empty-plan { padding: 1.25rem; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface); }
.plan-error { display: grid; justify-items: start; gap: .75rem; border-color: var(--danger); }
.plan-error p { margin: 0; overflow-wrap: anywhere; }
.plan-state { display: grid; gap: 1rem; padding: clamp(1.25rem, 3vw, 2rem); border: 1px solid; border-radius: var(--radius); }
.plan-state--active { border-color: var(--accent); background: #233020; }
.plan-state--blocked { border-color: #9c8060; background: #30291f; }
.plan-version { margin: 0 0 .25rem; color: var(--text-muted); font-size: .875rem; }
.plan-state-message { margin: 0; color: var(--text-primary); font-size: clamp(1.15rem, 2vw, 1.5rem); font-weight: 700; line-height: 1.35; }
.plan-state--active .plan-state-message[role='status'] { color: var(--accent); }
.plan-reasons { margin: 0; padding-left: 1.25rem; color: var(--text-primary); overflow-wrap: anywhere; }
.plan-actions { display: flex; flex-wrap: wrap; gap: .75rem; }
.plan-actions :is(a, button) { display: inline-flex; align-items: center; justify-content: center; min-height: 2.75rem; padding: .5rem 1rem; border: 1px solid var(--accent); border-radius: .65rem; background: var(--accent); color: #18200f; font: inherit; font-weight: 700; text-decoration: none; cursor: pointer; }
.plan-actions :is(a, button):hover { background: #b8c9a8; }
.plan-actions button:disabled { cursor: wait; }
.schedule { margin-top: 2.5rem; }
.schedule-heading { margin-bottom: 1.25rem; }
.schedule-heading h2 { margin: 0; font-size: clamp(1.7rem, 4vw, 2.3rem); }
.session-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1rem; }
.session { min-width: 0; align-content: start; gap: 1.5rem; background: var(--surface); }
.session-heading { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: .5rem 1rem; padding-bottom: 1rem; border-bottom: 1px solid var(--border); }
.session-heading h3 { margin: 0; font-size: 1.4rem; }
.session-duration { color: var(--accent); font-size: 1.25rem; white-space: nowrap; }
.exercise-list { display: grid; gap: 1rem; margin: 0; padding-left: 1.35rem; }
.exercise-list li { padding-left: .25rem; min-width: 0; overflow-wrap: anywhere; }
.exercise-list li::marker { color: var(--accent); font-weight: 700; }
.exercise-name { display: block; }
.exercise-prescription, .exercise-rest { color: var(--text-muted); font-size: .93rem; }
.back-link { margin: 2rem 0 0; }
@media (max-width: 700px) {
  .session-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 480px) {
  .current-plan { width: min(100% - 1.25rem, 72rem); }
  .plan-actions :is(a, button) { width: 100%; }
}
</style>
