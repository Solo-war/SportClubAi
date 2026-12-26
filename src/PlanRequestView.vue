<script setup>
import { onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from './api/client.js'
import DecisionExplanation from './DecisionExplanation.vue'
import { levels, weekdays } from './profileLabels.js'

const route = useRoute()
const router = useRouter()
const endpoint = '/plans/requests'
const attemptStorage = 'sportclubai.pending-plan-request'
const result = ref(null)
const error = ref(null)
const pending = ref(false)
const selectedId = ref(null)
const confirmationError = ref(null)
const replacementContext = ref(null)
const loadContext = ref(null)
const softReturnContext = ref(null)
const softReturnForm = reactive({ break_days: '', rpe: '' })
const terminalLoadCodes = new Set(['STALE_OPTIONS', 'LOAD_ADJUSTMENT_DISABLED', 'OPTION_NOT_ELIGIBLE'])
const terminalSoftReturnCodes = new Set(['STALE_OPTIONS', 'OPTION_NOT_ELIGIBLE'])
let operation = 0

const reasons = {
  HIGH_RPE: 'Высокая оценка усилия в записи тренировки.',
  HIGH_FATIGUE: 'Отмечена сильная усталость после тренировки.',
  WORKOUT_NOT_CURRENT: 'Запись относится к прежней версии плана. Выберите тренировку из актуальной версии.',
  WORKOUT_TOO_OLD: 'Запись тренировки устарела для пересмотра нагрузки.',
  LOAD_SIGNALS_UNKNOWN: 'Недостаточно сведений об усилии и усталости',
  NO_LOAD_SIGNAL: 'Нет сигнала по имеющимся данным.',
  NO_ADJUSTABLE_LOAD: 'Для этой записи не удалось подобрать допустимое изменение нагрузки.',
  SOFT_RETURN_APPLIED: 'Подобран щадящий вариант нагрузки после перерыва по модели Мамдани.',
  BREAK_DAYS_REQUIRED: 'Не удалось автоматически определить длительность перерыва. Укажите количество дней перерыва вручную.',
  NO_SOFT_RETURN_REDUCTION_NEEDED: 'Снижение нагрузки по модели не требуется: коэффициент нагрузки не меньше 1.0.',
  SESSION_TIME_LIMIT_EXCEEDED: 'Варианты превышают лимит длительности занятия.',
  NO_TEMPLATE_FOR_GOAL: 'Для этой цели и числа занятий пока нет шаблона.',
  KNOWN_CONTRAINDICATION: 'Есть конфликт с указанным ограничением.',
  GOAL_MISMATCH: 'Позиция не подходит под цель занятия.',
  EQUIPMENT_UNAVAILABLE: 'Для варианта требуется другое оборудование.',
  LIMITATION_EVIDENCE_MISSING: 'Для проверки ограничений не хватает сведений.',
  CATALOG_NOT_VERIFIED: 'Запись каталога требует проверки.',
  CATALOG_DATA_INCOMPLETE: 'Не хватает сведений о позиции.',
}

const breakDaysSourceLabels = {
  explicit: 'указано вручную',
  confirmed_visits: 'по подтверждённым визитам',
}

const rpeSourceLabels = {
  explicit: 'указан вручную',
  latest_workout: 'по последней тренировке',
  default_neutral: 'нейтральное значение по умолчанию',
}

function softReturnReasonText(code) {
  if (code === 'NO_ADJUSTABLE_LOAD') {
    return 'Для позиций плана не удалось подобрать допустимое снижение нагрузки (уже минимальные значения).'
  }
  return reasons[code] ?? code
}

function optionTitle(option) {
  const minutes = option.sessions.map((session) => session.estimated_total_minutes)
  const min = Math.min(...minutes)
  const max = Math.max(...minutes)
  return `Вариант на ${min === max ? min : `${min}–${max}`} минут`
}

function metricText(value) {
  if (!value) return 'не указано'
  return value.kind === 'timed' ? `${value.duration_seconds} секунд` : `${value.reps} повторений`
}

function prescriptionText(value) {
  if (!value) return 'не указано'
  return `${value.sets} подхода · ${metricText(value)}${value.rest_seconds == null ? '' : ` · отдых ${value.rest_seconds} секунд`}`
}

function limitationLabel(iri) {
  const fragment = iri?.split(/[\/#]/).filter(Boolean).pop() ?? ''
  return fragment.replaceAll('_', ' ').replace(/([a-z])([A-Z])/g, '$1 $2')
}

function diagnosticStatus(status) {
  return status === 'excluded' ? 'Исключено' : 'Нужна проверка'
}

function visibleDiagnostics() {
  return (result.value?.diagnostics ?? []).filter((diagnostic) => (
    result.value.options.length > 0
    || diagnostic.code !== result.value.review?.reason_code
    || (diagnostic.code === 'KNOWN_CONTRAINDICATION' && diagnostic.limitation_iri)
  ))
}

function diagnosticExplanation(diagnostic) {
  if (diagnostic.code === result.value?.review?.reason_code && diagnostic.limitation_iri) {
    return `Совпадение с ограничением ${limitationLabel(diagnostic.limitation_iri)} (${diagnostic.limitation_iri}).`
  }
  return reasons[diagnostic.code] ?? 'Для позиции нужна дополнительная проверка.'
}

function terminalLoadFailure() {
  if (!confirmationError.value) return false
  if (result.value?.mode === 'adjust_load') return terminalLoadCodes.has(confirmationError.value.code)
  if (result.value?.mode === 'soft_return') return terminalSoftReturnCodes.has(confirmationError.value.code)
  return false
}

async function act(action) {
  const current = ++operation
  pending.value = true
  error.value = null
  try {
    await action(() => current === operation)
  } catch (failure) {
    if (current !== operation) return
    if (failure.status === 401) await router.replace('/app/login')
    else error.value = failure
  } finally {
    if (current === operation) pending.value = false
  }
}

function load() {
  const id = route.params.requestId
  return act(async (isCurrent) => {
    const data = await api(`${endpoint}/${encodeURIComponent(id)}`)
    if (isCurrent()) result.value = data
  })
}

function readReplacementContext() {
  const query = route.query
  if (query.mode === 'replace_item' && query.base_plan_version_id && query.item_id) {
    replacementContext.value = { mode: 'replace_item', base_plan_version_id: String(query.base_plan_version_id), item_id: String(query.item_id), item_name: String(query.item_name ?? '') }
  } else replacementContext.value = null
  if (query.mode === 'adjust_load' && query.base_plan_version_id && query.workout_id) {
    loadContext.value = { mode: 'adjust_load', base_plan_version_id: String(query.base_plan_version_id), workout_id: String(query.workout_id) }
  } else loadContext.value = null
  if (query.mode === 'soft_return' && query.base_plan_version_id) {
    softReturnContext.value = { mode: 'soft_return', base_plan_version_id: String(query.base_plan_version_id) }
  } else softReturnContext.value = null
}

function replacementUrl() {
  const context = result.value ?? replacementContext.value ?? softReturnContext.value
  if (context?.mode === 'soft_return') {
    return { path: '/app/plans/new', query: { mode: 'soft_return', base_plan_version_id: context.base_plan_version_id } }
  }
  if (context?.mode !== 'replace_item') return '/app/plans/new'
  return { path: '/app/plans/new', query: { mode: 'replace_item', base_plan_version_id: context.base_plan_version_id, item_id: context.item_id, item_name: context.item_name ?? '' } }
}

function generate() {
  if (pending.value) return
  return act(async (isCurrent) => {
    let requestBody
    if (loadContext.value) {
      requestBody = { ...loadContext.value }
    } else if (softReturnContext.value) {
      requestBody = {
        mode: 'soft_return',
        base_plan_version_id: softReturnContext.value.base_plan_version_id,
      }
      if (softReturnForm.break_days !== '' && softReturnForm.break_days !== null && softReturnForm.break_days !== undefined) {
        requestBody.break_days = Number(softReturnForm.break_days)
      }
      if (softReturnForm.rpe !== '' && softReturnForm.rpe !== null && softReturnForm.rpe !== undefined) {
        requestBody.rpe = Number(softReturnForm.rpe)
      }
    } else if (replacementContext.value) {
      requestBody = { mode: 'replace_item', base_plan_version_id: replacementContext.value.base_plan_version_id, item_id: replacementContext.value.item_id }
    } else {
      requestBody = { mode: 'new_plan' }
    }
    const contextKey = requestBody.item_id
      ?? requestBody.workout_id
      ?? (requestBody.mode === 'soft_return' ? `${requestBody.break_days ?? 'auto'}-${requestBody.rpe ?? 'auto'}` : 'new')
    const storage = `${attemptStorage}:${requestBody.mode}:${requestBody.base_plan_version_id ?? 'new'}:${contextKey}`
    const key = sessionStorage.getItem(storage) ?? crypto.randomUUID()
    sessionStorage.setItem(storage, key)
    const data = await api(endpoint, {
      method: 'POST',
      headers: { 'Idempotency-Key': key },
      body: requestBody,
    })
    if (!isCurrent()) return
    sessionStorage.removeItem(storage)
    const url = `/app/plans/requests/${data.request_id}`
    if (loadContext.value) await router.replace(url)
    else await router.push(url)
  })
}

async function confirmSelection() {
  if (pending.value || !selectedId.value || !result.value || terminalLoadFailure()) return
  const optionId = selectedId.value
  const requestId = result.value.request_id
  confirmationError.value = null
  return act(async (isCurrent) => {
    const storage = `sportclubai.confirm:${requestId}:${optionId}`
    const key = sessionStorage.getItem(storage) ?? crypto.randomUUID()
    sessionStorage.setItem(storage, key)
    try {
      await api(`${endpoint}/${requestId}/confirm`, {
        method: 'POST', headers: { 'Idempotency-Key': key }, body: ['replace_item', 'adjust_load', 'soft_return'].includes(result.value.mode)
          ? { option_id: optionId, base_plan_version_id: result.value.base_plan_version_id }
          : { option_id: optionId },
      })
      sessionStorage.removeItem(storage)
      if (isCurrent()) await router.push('/app/plans/current')
    } catch (failure) {
      if (
        (result.value.mode === 'adjust_load' && terminalLoadCodes.has(failure.code))
        || (result.value.mode === 'soft_return' && terminalSoftReturnCodes.has(failure.code))
      ) {
        sessionStorage.removeItem(storage)
      }
      if (isCurrent()) confirmationError.value = failure
      throw failure
    }
  })
}

onBeforeUnmount(() => { operation += 1 })

watch(() => route.fullPath, () => {
  const id = route.params.requestId;
  operation += 1
  result.value = null
  error.value = null
  selectedId.value = null
  confirmationError.value = null
  pending.value = false
  readReplacementContext()
  if (id) void load()
  else if (loadContext.value) void generate()
}, { immediate: true })
</script>

<template>
  <main class="cabinet request-page">
    <p class="request-eyebrow">План тренировок</p>
    <h1>Варианты плана</h1>
    <p v-if="replacementContext" class="request-intro">Заменить: {{ replacementContext.item_name || replacementContext.item_id }}</p>
    <p v-else-if="loadContext || result?.mode === 'adjust_load'" class="request-intro">Пересмотр нагрузки по записи тренировки.</p>
    <p v-else-if="softReturnContext || result?.mode === 'soft_return'" class="request-intro">Щадящий возврат после перерыва на основе нечёткой модели нагрузки.</p>
    <p v-else class="request-intro">Сравните длительность и состав занятий перед подтверждением.</p>
    <p v-if="pending" role="status">{{ route.params.requestId ? 'Загружаем результат…' : 'Подбираем варианты…' }}</p>
    <div v-if="error" class="form-panel plan-error" role="alert">
      <p>{{ error.message }}</p>
      <RouterLink v-if="error.code === 'PROFILE_INCOMPLETE'" to="/app/questionnaire">Открыть анкету</RouterLink>
      <RouterLink v-else-if="['REQUEST_ALREADY_CONFIRMED', 'PLAN_ALREADY_EXISTS'].includes(error.code)" to="/app/plans/current">Открыть текущий план</RouterLink>
      <RouterLink v-else-if="error.code === 'STALE_OPTIONS' && replacementContext" to="/app/plans/current">Открыть актуальный план и выбрать позицию снова</RouterLink>
      <RouterLink v-else-if="error.code === 'STALE_OPTIONS' && softReturnContext" to="/app/plans/current">Открыть актуальный план и повторить расчёт</RouterLink>
      <RouterLink v-else-if="loadContext && terminalLoadCodes.has(error.code)" to="/app/workouts">Открыть журнал и пересчитать</RouterLink>
      <template v-else-if="confirmationError">
        <RouterLink v-if="error.code === 'STALE_OPTIONS' && result?.mode === 'replace_item'" to="/app/plans/current">Открыть актуальный план и выбрать позицию снова</RouterLink>
        <RouterLink v-else-if="result?.mode === 'soft_return' && terminalSoftReturnCodes.has(error.code)" to="/app/plans/current">Открыть актуальный план</RouterLink>
        <RouterLink v-else-if="terminalLoadFailure()" to="/app/workouts">Открыть журнал и пересчитать</RouterLink>
        <RouterLink v-else-if="error.code === 'STALE_OPTIONS'" to="/app/plans/new">Пересчитать варианты</RouterLink>
        <button v-else type="button" :disabled="pending" @click="confirmSelection">Повторить подтверждение</button>
      </template>
      <button v-else-if="error.status !== 404" type="button" @click="route.params.requestId ? load() : generate()">
        Повторить
      </button>
    </div>

    <form v-if="!route.params.requestId && softReturnContext" class="form-panel soft-return-form" @submit.prevent="generate">
      <label>
        Длительность перерыва (дней, необязательно)
        <input v-model="softReturnForm.break_days" type="number" min="1" max="365" placeholder="Автоматически по визитам" :disabled="pending" />
      </label>
      <label>
        Ощущаемая нагрузка RPE (1–10, необязательно)
        <input v-model="softReturnForm.rpe" type="number" min="1" max="10" placeholder="По последней тренировке или 5" :disabled="pending" />
      </label>
      <div class="form-actions">
        <button type="submit" :disabled="pending">Рассчитать щадящий возврат</button>
      </div>
    </form>
    <button v-else-if="!route.params.requestId && !pending && !error" type="button" class="lab-btn-primary" @click="generate">
      {{ loadContext ? 'Пересмотреть нагрузку' : replacementContext ? 'Подобрать замену' : 'Подобрать варианты' }}
    </button>

    <template v-if="result">
      <p v-if="result.input_versions?.dataset_origin === 'educational_fixture'" class="form-panel educational-notice">Учебные данные каталога: результат требует проверки специалистом.</p>
      <p v-if="result.confirmation"><RouterLink to="/app/plans/current">План подтверждён. Открыть текущий план</RouterLink></p>
      <section v-if="result.mode === 'soft_return' && result.soft_return" class="form-panel diagnostics" aria-label="Расчёт щадящего возврата">
        <h2>Расчёт щадящего возврата</h2>
        <h3 v-if="result.status === 'no_options'">Щадящий возврат недоступен</h3>
        <h3 v-else-if="result.status === 'needs_info'">Уточните длительность перерыва</h3>
        <p>Версия плана {{ result.soft_return.base_version_no }} · Модель {{ result.soft_return.model_version }}</p>
        <p>
          Перерыв: {{ result.soft_return.break_days ?? 'не определено' }}<template v-if="result.soft_return.break_days != null"> дн.</template>
          <template v-if="result.soft_return.break_days_source"> ({{ breakDaysSourceLabels[result.soft_return.break_days_source] ?? result.soft_return.break_days_source }})</template>
          · RPE: {{ result.soft_return.rpe ?? 'не указано' }}
          <template v-if="result.soft_return.rpe_source"> ({{ rpeSourceLabels[result.soft_return.rpe_source] ?? result.soft_return.rpe_source }})</template>
        </p>
        <p v-if="result.soft_return.k_load !== null && result.soft_return.k_load !== undefined">
          Коэффициент нагрузки k_load: <strong>{{ Number(result.soft_return.k_load).toFixed(2) }}</strong>
        </p>
        <ul v-if="result.soft_return.reason_codes?.length">
          <li v-for="code in result.soft_return.reason_codes" :key="code">{{ softReturnReasonText(code) }}</li>
        </ul>
        <ul v-if="result.soft_return.changes?.length">
          <li v-for="change in result.soft_return.changes" :key="change.item_id">
            <strong>{{ change.display_name ?? change.exercise_iri }}</strong>: {{ prescriptionText(change.before) }} → {{ prescriptionText(change.after) }}
          </li>
        </ul>
      </section>
      <section v-if="result.mode === 'adjust_load' && result.load_adjustment" class="form-panel diagnostics" aria-label="Основание пересмотра нагрузки">
        <h2>Основание пересмотра</h2>
        <h3 v-if="result.status === 'no_options'">Нет допустимого изменения нагрузки</h3>
        <h3 v-else-if="result.status === 'needs_info'">Уточните запись тренировки</h3>
        <p>Версия плана {{ result.load_adjustment.base_version_no }} · <time :datetime="result.load_adjustment.started_at">{{ new Date(result.load_adjustment.started_at).toLocaleString('ru-RU') }}</time></p>
        <p>RPE {{ result.load_adjustment.rpe ?? 'не указано' }} · Сильная усталость: {{ result.load_adjustment.high_fatigue === null ? 'не указано' : result.load_adjustment.high_fatigue ? 'да' : 'нет' }}</p>
        <p>Учебная политика {{ result.load_adjustment.policy_version }}</p>
        <ul><li v-for="code in result.load_adjustment.reason_codes" :key="code">{{ reasons[code] ?? code }}</li></ul>
        <ul v-if="result.load_adjustment.changes.length">
          <li v-for="change in result.load_adjustment.changes" :key="change.item_id">
            <strong>{{ change.display_name ?? change.exercise_iri }}</strong>: {{ prescriptionText(change.before) }} → {{ prescriptionText(change.after) }}
          </li>
        </ul>
      </section>
      <section v-if="visibleDiagnostics().length" class="form-panel diagnostics" aria-label="Причины проверки вариантов">
        <h2>Проверка вариантов</h2>
        <ul>
          <li
            v-for="(diagnostic, index) in visibleDiagnostics()"
            :key="`${diagnostic.exercise_iri}-${diagnostic.code}-${index}`"
            :class="diagnostic.status === 'excluded' ? 'diagnostic-excluded' : 'diagnostic-review'"
          >
            <strong>{{ diagnosticStatus(diagnostic.status) }}:</strong>
            {{ diagnosticExplanation(diagnostic) }}
            <span v-if="diagnostic.limitation_iri">
              <template v-if="diagnostic.code !== result.review?.reason_code">
                Ограничение: {{ limitationLabel(diagnostic.limitation_iri) }}
                (<code>{{ diagnostic.limitation_iri }}</code>).
              </template>
            </span>
          </li>
        </ul>
      </section>
      <div v-if="result.options.length" class="result-grid">
        <article
          v-for="option in result.options"
          :key="option.option_id"
          class="form-panel result-option"
          :class="{ 'selected-option': selectedId === option.option_id }"
        >
          <span class="option-label">Продолжительность занятия</span>
          <h2>{{ optionTitle(option) }}</h2>
          <div class="option-level">Уровень шаблона: {{ levels[option.template_level] }}</div>
          <div v-if="option.explanation.preferred_session_minutes !== null">
            Отклонение от предпочтительной длительности за неделю:
            {{ option.explanation.total_preference_distance }} мин.
          </div>
          <DecisionExplanation :explanation="option.explanation" />
          <ul class="sessions">
            <li v-for="session in option.sessions" :key="session.weekday">
              <strong>{{ weekdays[session.weekday - 1] }} · {{ session.estimated_total_minutes }} мин.</strong>
              <ul>
                <li v-for="(position, index) in session.positions" :key="index">
                  {{ position.display_name ?? position.exercise_iri }}
                </li>
              </ul>
            </li>
          </ul>
          <div class="form-actions">
            <button type="button" :disabled="pending || !!result.confirmation" :aria-pressed="selectedId === option.option_id" @click="selectedId = option.option_id">
              Выбрать
            </button>
            <span v-if="selectedId === option.option_id" role="status">Вариант выбран</span>
          </div>
        </article>
      </div>
      <div v-if="result.review" class="form-panel review-panel" :class="result.review.status === 'resolved' ? 'review-resolved' : 'review-open'">
        <p>{{ reasons[result.review.reason_code] ?? 'Подходящие варианты пока недоступны.' }}</p>
        <p>{{ result.review.status === 'resolved' ? 'Проверка завершена' : 'Передано сотруднику для проверки' }}</p>
        <p v-if="result.review.outcome === 'changes_required'">Сотрудник просит уточнить сведения анкеты. После изменения условий запустите расчёт ещё раз.</p>
        <RouterLink to="/app/questionnaire">Изменить условия анкеты</RouterLink>
      </div>
    </template>

    <p v-if="selectedId && !result?.confirmation && !terminalLoadFailure()">
      <button type="button" class="lab-btn-primary" :disabled="pending" @click="confirmSelection">{{ result?.mode === 'adjust_load' ? 'Подтвердить изменение нагрузки' : 'Подтвердить план' }}</button>
    </p>
    <p v-if="route.params.requestId && !result?.confirmation">
      <RouterLink :to="result?.mode === 'adjust_load' ? '/app/workouts' : replacementUrl()">
        {{ result?.mode === 'adjust_load' ? 'Вернуться к журналу' : result?.mode === 'soft_return' ? 'Уточнить параметры и пересчитать' : result?.review?.status === 'resolved' && result?.mode === 'replace_item' ? 'Пересчитать' : 'Новый подбор' }}
      </RouterLink>
    </p>
    <p><RouterLink to="/app/profile">Вернуться к профилю</RouterLink></p>
  </main>
</template>

<style scoped>
.request-page { width: min(100% - 2rem, 68rem); }
.request-eyebrow, .option-label { color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
.request-eyebrow { margin: 0 0 .75rem; }
.request-intro { margin: -.25rem 0 1.75rem; color: var(--text-muted); }
.soft-return-form { max-width: 34rem; margin-bottom: 1.5rem; }
.result-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 24rem), 1fr));
  gap: 1rem;
}

.result-option { min-width: 0; align-content: start; }
.result-option h2 { color: var(--text-primary); font-size: clamp(1.7rem, 3vw, 2.4rem); line-height: 1.12; }
.option-level { color: var(--text-muted); }
.result-option > div:not(.form-actions) { overflow-wrap: anywhere; }
.result-option .form-actions { align-items: center; margin-top: auto; }
.result-option button[aria-pressed='true'] { border-color: var(--accent); background: var(--accent); color: var(--accent-contrast); font-weight: 700; }
.result-option button[aria-pressed='false'] { border-color: var(--accent); color: var(--accent); }
.result-option .sessions { display: grid; min-width: 0; gap: .75rem; margin-block: .25rem; }
.sessions li { min-width: 0; overflow-wrap: anywhere; }
.sessions > li { padding: .8rem 1rem; border: 1px solid var(--border); border-radius: .75rem; background: var(--surface-elevated); }
.sessions ul { margin-top: .35rem; }
.diagnostics { margin-block: 1rem; }
.plan-error { margin-block: 1rem; border-color: var(--danger); background: var(--danger-soft); }
.educational-notice { margin-block: 1rem; border-color: var(--warning); border-left: 4px solid var(--warning); background: var(--warning-soft); color: var(--text-primary); font-weight: 600; }
.diagnostics ul { display: grid; gap: .65rem; margin: 0; padding: 0; list-style: none; }
.diagnostics li { padding: .75rem 1rem; border: 1px solid var(--border); border-left-width: 4px; border-radius: .65rem; background: var(--surface-elevated); overflow-wrap: anywhere; }
.diagnostics code { white-space: normal; overflow-wrap: anywhere; }
.diagnostic-excluded { border-color: var(--danger) !important; }
.diagnostic-review { border-color: var(--accent) !important; }
.review-panel { margin-block: 1rem; border-left: 4px solid var(--accent); }
.review-panel p:nth-child(2) { color: var(--accent); font-weight: 700; }
.review-resolved { border-left-color: var(--success); }

.result-grid h2,
.result-grid ul,
.form-panel > p {
  margin: 0;
}

.sessions,
.sessions ul {
  padding-inline-start: 1.15rem;
}

.selected-option {
  border-color: var(--accent);
  background: var(--surface-elevated);
}
@media (max-width: 640px) { .request-page { width: min(100% - 1.25rem, 68rem); } .result-grid { grid-template-columns: 1fr; } }
</style>
