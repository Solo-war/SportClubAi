<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'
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
  <main class="cabinet">
    <h1>Мой план</h1>
    <p v-if="pending" role="status">Загружаем и проверяем план…</p>
    <div v-if="error" role="alert">
      <p>{{ error.message }}</p>
      <RouterLink v-if="error.code === 'PROFILE_INCOMPLETE'" to="/app/questionnaire">Открыть анкету</RouterLink>
      <button v-else type="button" :disabled="pending" @click="load">Обновить план</button>
    </div>

    <template v-if="plan">
      <p>Версия {{ plan.version_no }} · {{ statuses[plan.version_status] }}</p>
      <p v-if="plan.execution_allowed" role="status">План доступен к выполнению</p>
      <div v-else class="form-panel">
        <p>{{ blockedMessages[plan.blocked_reason] ?? 'Для выполнения плана требуется проверка.' }}</p>
        <ul v-if="plan.reason_codes?.length">
          <li v-for="(code, index) in plan.reason_codes" :key="`${code}-${index}`">
            {{ validationReasons[code] ?? code }}
          </li>
        </ul>
        <RouterLink v-if="['PROFILE_INCOMPLETE', 'PLAN_PAUSED'].includes(plan.blocked_reason)" to="/app/questionnaire">Уточнить анкету</RouterLink>
        <button v-else-if="plan.blocked_reason === 'CHECK_UNAVAILABLE'" type="button" :disabled="pending" @click="load">Повторить загрузку</button>
        <button v-else type="button" :disabled="pending" @click="revalidate">Проверить план</button>
      </div>
      <section v-for="session in plan.sessions" :key="session.session_id ?? session.weekday" class="form-panel session">
        <h2>{{ weekdays[session.weekday - 1] }} · {{ session.checked_estimated_total_minutes ?? session.estimated_total_minutes }} минут</h2>
        <ul>
          <li v-for="(position, index) in session.positions" :key="position.item_id ?? index">
            {{ position.display_name ?? position.exercise_iri }}
            <div v-if="position.prescription.kind === 'timed'">
              {{ position.prescription.sets }} подходов · {{ position.prescription.duration_seconds }} секунд
            </div>
            <div v-else>
              {{ position.prescription.sets }} подходов · {{ position.prescription.reps }} повторений
            </div>
            <div v-if="position.prescription.rest_seconds">Отдых {{ position.prescription.rest_seconds }} секунд</div>
          </li>
        </ul>
      </section>
    </template>
    <p v-else-if="!pending && !error"><RouterLink to="/app/plans/new">Подобрать план</RouterLink></p>
    <p><RouterLink to="/app/profile">Вернуться к профилю</RouterLink></p>
  </main>
</template>

<style scoped>
.session {
  margin-block: 1rem;
}
.session h2,
.session ul {
  margin: 0;
}
</style>
