<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'

const router = useRouter()
const items = ref([])
const queueStatus = ref('open')
const hasMore = ref(false)
const offset = ref(0)
const pending = ref(false)
const error = ref(null)
const retryAction = ref(null)
const notice = ref('')
const outcomes = ref({})
const exercises = ref({})
const limitations = ref({})
const notes = ref({})
const resolvedReviews = ref({})
const recalculated = ref({})
const decisionSubmitted = ref({})
const decisionAttempts = new Map()
let operation = 0

const reasonLabels = {
  KNOWN_CONTRAINDICATION: 'Обнаружено совпадение с ограничением клиента.',
  LIMITATION_EVIDENCE_MISSING: 'Для проверки ограничений не хватает сведений.',
  CATALOG_NOT_VERIFIED: 'Сведения об упражнении требуют проверки.',
  CATALOG_DATA_INCOMPLETE: 'В каталоге не хватает сведений об упражнении.',
  EQUIPMENT_UNAVAILABLE: 'Недоступно требуемое оборудование.',
  GOAL_MISMATCH: 'Упражнение не соответствует цели плана.',
  SESSION_TIME_LIMIT_EXCEEDED: 'Занятие превышает лимит времени.',
}

async function keyStorageName(action, id, body) {
  const bytes = new TextEncoder().encode(JSON.stringify(body))
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  const fingerprint = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
  return `sportclubai.staff.${action}:${id}:${fingerprint}`
}

async function storedKey(action, id, body) {
  const key = await keyStorageName(action, id, body)
  let value = sessionStorage.getItem(key)
  if (!value) { value = crypto.randomUUID(); sessionStorage.setItem(key, value) }
  return value
}

async function forgetKey(action, id, body) {
  sessionStorage.removeItem(await keyStorageName(action, id, body))
}

async function run(action, retry) {
  if (pending.value) return
  const current = ++operation
  pending.value = true
  error.value = null
  retryAction.value = null
  notice.value = ''
  try {
    await action(() => current === operation)
  } catch (failure) {
    if (current !== operation) return
    if (failure.status === 401) {
      sessionStorage.removeItem('sportclubai.role')
      await router.replace('/app/login')
    } else {
      error.value = failure
      retryAction.value = retry
    }
  } finally {
    if (current === operation) pending.value = false
  }
}

function load(reset = true) {
  return run(async (isCurrent) => {
    const nextOffset = reset ? 0 : offset.value
    const data = await api(`/staff/training/reviews?status=${queueStatus.value}&limit=20&offset=${nextOffset}`)
    if (!isCurrent()) return
    items.value = reset ? data.items : [...items.value, ...data.items]
    for (const item of data.items) {
      const attempt = decisionAttempts.get(item.review_request_id)
      if (attempt) {
        outcomes.value[item.review_request_id] = attempt.outcome
        notes.value[item.review_request_id] = attempt.note
        exercises.value[item.review_request_id] = attempt.exercise_iri ?? ''
        limitations.value[item.review_request_id] = attempt.covered_limitation_iris ?? []
        decisionSubmitted.value[item.review_request_id] = true
      } else outcomes.value[item.review_request_id] ??= 'changes_required'
      limitations.value[item.review_request_id] ??= []
    }
    offset.value = nextOffset + data.items.length
    hasMore.value = data.has_more
  }, () => load(reset))
}

function showQueue(status) {
  if (pending.value || queueStatus.value === status) return
  queueStatus.value = status
  items.value = []
  offset.value = 0
  hasMore.value = false
  void load()
}

function isResolved(item) {
  return item.status === 'resolved' || !!resolvedReviews.value[item.review_request_id]
}

function requestPayload(item) {
  return item.mode === 'replace_item'
    ? { mode: 'replace_item', base_plan_version_id: item.base_plan_version_id, item_id: item.item_id }
    : { mode: 'new_plan' }
}

async function saveDecision(item) {
  const outcome = outcomes.value[item.review_request_id] || 'changes_required'
  const priorAttempt = decisionAttempts.get(item.review_request_id)
  const body = priorAttempt ?? { expected_review_revision: item.review_revision, outcome, note: notes.value[item.review_request_id] || '' }
  decisionSubmitted.value = { ...decisionSubmitted.value, [item.review_request_id]: true }
  if (outcome === 'candidate_evidence_confirmed' && !priorAttempt) {
    body.exercise_iri = exercises.value[item.review_request_id]
    body.covered_limitation_iris = limitations.value[item.review_request_id] || []
  }
  if (!priorAttempt) decisionAttempts.set(item.review_request_id, body)
  await run(async (isCurrent) => {
    let resolution
    try {
      resolution = await api(`/staff/training/reviews/${encodeURIComponent(item.review_request_id)}/resolve`, {
        method: 'POST', headers: { 'Idempotency-Key': await storedKey('decision-key', item.review_request_id, body) }, body,
      })
    } catch (failure) {
      if (failure.status && failure.status !== 503) {
        decisionAttempts.delete(item.review_request_id)
        decisionSubmitted.value = { ...decisionSubmitted.value, [item.review_request_id]: false }
      }
      throw failure
    }
    if (!isCurrent()) return
    decisionAttempts.delete(item.review_request_id)
    await forgetKey('decision-key', item.review_request_id, body)
    resolvedReviews.value = { ...resolvedReviews.value, [item.review_request_id]: resolution }
    if (resolution.recalculation_required) notice.value = 'Решение сохранено. Запустите расчёт, чтобы получить варианты.'
    else {
      items.value = items.filter(({ review_request_id }) => review_request_id !== item.review_request_id)
      notice.value = 'Решение сохранено'
    }
  }, () => saveDecision(item))
}

async function recalculate(item) {
  await run(async (isCurrent) => {
    const body = requestPayload(item)
    const result = await api(`/staff/training/clients/${encodeURIComponent(item.client_id)}/plan-requests`, {
      method: 'POST', headers: { 'Idempotency-Key': await storedKey('recalc-key', item.review_request_id, body) }, body,
    })
    if (!isCurrent()) return
    await forgetKey('recalc-key', item.review_request_id, body)
    recalculated.value = { ...recalculated.value, [item.review_request_id]: result }
    notice.value = 'Расчёт завершён'
  }, () => recalculate(item))
}

onMounted(() => {
  if (sessionStorage.getItem('sportclubai.role') !== 'staff') {
    router.replace('/app/login')
    return
  }
  void load()
})
onBeforeUnmount(() => { operation += 1 })
</script>

<template>
  <main class="cabinet staff-reviews">
    <header>
      <p class="eyebrow">ИИ-тренер / сотрудник</p>
      <h1>Проверка планов</h1>
      <p class="intro">Очередь запросов, которым нужна проверка специалиста.</p>
    </header>
    <div class="queue-tabs" aria-label="Статус проверки">
      <button type="button" :aria-pressed="queueStatus === 'open'" :disabled="pending" @click="showQueue('open')">Открытые</button>
      <button type="button" :aria-pressed="queueStatus === 'resolved'" :disabled="pending" @click="showQueue('resolved')">Завершённые</button>
    </div>
    <p v-if="pending" role="status">Обновляем очередь…</p>
    <div v-if="error" class="form-panel error-panel" role="alert">
      <p>{{ error.message }}</p>
      <div class="form-actions">
        <button type="button" :disabled="pending" @click="retryAction?.()">Повторить действие</button>
      </div>
    </div>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="!pending && !items.length && !error" class="empty-state">{{ queueStatus === 'open' ? 'Открытых запросов нет.' : 'Завершённых запросов нет.' }}</p>
    <section v-for="item in items" :key="item.review_request_id" class="form-panel review-card" :aria-label="`Запрос ${item.review_request_id}`">
      <div class="review-head">
        <p><strong>Запрос:</strong> {{ item.review_request_id }}</p>
        <span class="lab-badge" :class="isResolved(item) ? 'lab-badge--accent' : 'lab-badge--warn'">
          {{ isResolved(item) ? 'Проверка завершена' : 'Ожидает решения' }}
        </span>
      </div>
      <div class="review-meta">
        <p><strong>Клиент:</strong> {{ item.client_id }}</p>
        <p><strong>Причины:</strong> {{ item.reason_codes.map((code) => reasonLabels[code] ?? code).join(' ') }}</p>
        <p v-if="item.item_id"><strong>Заменяемая позиция:</strong> {{ item.item_id }}</p>
        <p><strong>Кандидаты:</strong> {{ item.candidate_iris.join(', ') || 'Нет подходящих кандидатов' }}</p>
        <p><strong>Ограничения:</strong> {{ item.limitation_iris.join(', ') || 'Не указаны' }}</p>
      </div>
      <template v-if="!isResolved(item)">
      <label>Решение
        <select v-model="outcomes[item.review_request_id]" :disabled="!!resolvedReviews[item.review_request_id] || !!decisionSubmitted[item.review_request_id]">
          <option value="changes_required">Нужны изменения в анкете</option>
          <option value="candidate_evidence_confirmed">Подтверждён кандидат и покрытие</option>
        </select>
      </label>
      <template v-if="(outcomes[item.review_request_id] || 'changes_required') === 'candidate_evidence_confirmed'">
        <label>Подтверждённое упражнение
          <select v-model="exercises[item.review_request_id]" :disabled="!!decisionSubmitted[item.review_request_id]" required>
            <option disabled value="">Выберите упражнение</option>
            <option v-for="iri in item.candidate_iris" :key="iri" :value="iri">{{ iri }}</option>
          </select>
        </label>
        <label>Подтверждённые ограничения
          <select v-model="limitations[item.review_request_id]" :disabled="!!decisionSubmitted[item.review_request_id]" multiple>
            <option v-for="iri in item.limitation_iris" :key="iri" :value="iri">{{ iri }}</option>
          </select>
        </label>
      </template>
      <label>Заметка для аудита
        <textarea v-model="notes[item.review_request_id]" rows="3" maxlength="2000" required :disabled="!!resolvedReviews[item.review_request_id] || !!decisionSubmitted[item.review_request_id]" />
      </label>
      </template>
      <div class="form-actions">
        <button v-if="!isResolved(item)" type="button" :disabled="pending || !notes[item.review_request_id]?.trim() || ((outcomes[item.review_request_id] === 'candidate_evidence_confirmed') && (!exercises[item.review_request_id] || !limitations[item.review_request_id]?.length))" @click="saveDecision(item)">Сохранить решение</button>
        <button v-else-if="!recalculated[item.review_request_id] && (item.status === 'resolved' || resolvedReviews[item.review_request_id]?.recalculation_required)" type="button" :disabled="pending" @click="recalculate(item)">Пересчитать для клиента</button>
      </div>
      <section v-if="recalculated[item.review_request_id]" class="request-result lab-row" aria-label="Результат расчёта">
        <h2>Варианты для клиента</h2>
        <p>Запрос {{ recalculated[item.review_request_id].request_id }}</p>
        <p>
          Статус проверки:
          <span
            class="lab-badge"
            :class="recalculated[item.review_request_id].review?.status === 'resolved' ? 'lab-badge--accent' : 'lab-badge--warn'"
          >
            {{ recalculated[item.review_request_id].review?.status === 'resolved' ? 'Проверка завершена' : 'Передано сотруднику для проверки' }}
          </span>
        </p>
        <ul v-if="recalculated[item.review_request_id].options?.length">
          <li v-for="option in recalculated[item.review_request_id].options" :key="option.option_id">Вариант {{ option.option_id }}</li>
        </ul>
        <p>Клиент откроет запрос в своём кабинете по адресу <code>/app/plans/requests/{{ recalculated[item.review_request_id].request_id }}</code>.</p>
        <p class="client-only-note">Подтверждение плана доступно клиенту.</p>
      </section>
    </section>
    <button v-if="hasMore" type="button" :disabled="pending" @click="load(false)">Загрузить ещё</button>
    <nav class="staff-links" aria-label="Разделы сотрудника">
      <RouterLink to="/app/login">К форме входа</RouterLink>
      <RouterLink to="/staff/training/visits">Подтверждённые посещения</RouterLink>
      <RouterLink to="/staff/engagement/campaigns">Кампании</RouterLink>
      <RouterLink to="/staff/engagement/deliveries">История отправок</RouterLink>
    </nav>
  </main>
</template>

<style scoped>
.staff-reviews { width: min(100% - 2rem, 64rem); display: grid; gap: 1.25rem; }
.eyebrow { margin: 0 0 .35rem; color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
.intro, .empty-state { margin: .35rem 0 0; color: var(--text-muted); }
.error-panel { border-color: var(--danger); }
.error-panel p { margin: 0; }
.review-card { margin-block: 0; }
.review-card p { margin: 0; overflow-wrap: anywhere; }
.review-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .75rem; }
.review-meta { display: grid; gap: .35rem; }
.review-card select[multiple] { min-height: 7rem; }
.queue-tabs { display: flex; flex-wrap: wrap; gap: .65rem; }
.queue-tabs button[aria-pressed='true'] { border-color: var(--accent); background: var(--accent-soft); color: var(--accent); font-weight: 600; }
.request-result { display: grid; gap: .5rem; }
.request-result h2 { margin: 0; font-size: 1.1rem; }
.request-result ul { margin: 0; padding-left: 1.25rem; }
.client-only-note { color: var(--text-muted); font-size: .88rem; }
.staff-links { display: flex; flex-wrap: wrap; gap: 1rem; padding-top: .5rem; border-top: 1px solid var(--border); }
</style>
