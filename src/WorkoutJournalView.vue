<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'
import { weekdays } from './profileLabels.js'
import ImportedActivityPanel from './ImportedActivityPanel.vue'

const router = useRouter()
const sessions = ref([])
const sessionsOffset = ref(0)
const sessionsMore = ref(false)
const workouts = ref([])
const workoutsOffset = ref(0)
const workoutsMore = ref(false)
const selectedId = ref('')
const startedAt = ref('')
const rpe = ref('')
const fatigue = ref('')
const results = ref({})
const expanded = ref({})
const pending = ref(false)
const error = ref(null)
const sessionsPending = ref(false)
const workoutsPending = ref(false)
const sessionsError = ref(null)
const workoutsError = ref(null)
const workoutsLoaded = ref(false)
const loadAdjustmentEnabled = ref(false)
const notice = ref('')
const retry = ref(false)
let attempt = null
const selected = computed(() => sessions.value.find(s => s.plan_session_id === selectedId.value))
watch(selected, s => { for (const p of s?.positions ?? []) results.value[p.item_id] ??= { completed_sets: '', reps: '', duration_seconds: '' } })

function localNow() {
  const date = new Date()
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 23)
}
function isoWithOffset(local) {
  const date = new Date(local)
  if (Number.isNaN(date.getTime())) return null
  return date.toISOString()
}
async function operationKey(body) {
  const bytes = new TextEncoder().encode(JSON.stringify(body))
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  const fingerprint = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('')
  const name = `sportclubai.workout:${fingerprint}`
  let key = sessionStorage.getItem(name)
  if (!key) { key = crypto.randomUUID(); sessionStorage.setItem(name, key) }
  return { name, key }
}
async function run(action, busy = pending, failureState = error) {
  if (busy.value) return
  busy.value = true
  failureState.value = null
  try { await action() }
  catch (failure) {
    if (failure.status === 401) await router.replace('/app/login')
    else failureState.value = failure
  } finally { busy.value = false }
}
async function loadSessions(reset = true) {
  await run(async () => {
    const offset = reset ? 0 : sessionsOffset.value
    const page = await api(`/workouts/plan-sessions?limit=20&offset=${offset}`)
    sessions.value = reset ? page.items : [...sessions.value, ...page.items]
    sessionsOffset.value = offset + page.items.length
    sessionsMore.value = page.has_more
  }, sessionsPending, sessionsError)
}
async function loadWorkouts(reset = true) {
  await run(async () => {
    const offset = reset ? 0 : workoutsOffset.value
    const page = await api(`/workouts?limit=20&offset=${offset}`)
    workouts.value = reset ? page.items : [...workouts.value, ...page.items]
    workoutsOffset.value = offset + page.items.length
    workoutsMore.value = page.has_more
    loadAdjustmentEnabled.value = page.load_adjustment_enabled === true
    workoutsLoaded.value = true
  }, workoutsPending, workoutsError)
}
function makeBody() {
  const s = selected.value
  if (!s || !startedAt.value) return null
  const completed = []
  for (const position of s.positions) {
    const entry = results.value[position.item_id]
    const metric = position.prescription.kind === 'timed' ? entry?.duration_seconds : entry?.reps
    if (!entry?.completed_sets && !metric) continue
    if (!Number.isInteger(Number(entry.completed_sets)) || Number(entry.completed_sets) < 1 ||
        !Number.isInteger(Number(metric)) || Number(metric) < 1) return null
    completed.push({ item_id: position.item_id, completed_sets: Number(entry.completed_sets),
      reps: position.prescription.kind === 'timed' ? null : Number(metric),
      duration_seconds: position.prescription.kind === 'timed' ? Number(metric) : null })
  }
  if (!completed.length) return null
  const startedIso = isoWithOffset(startedAt.value)
  if (!startedIso) return null
  return { plan_version_id: s.plan_version_id, plan_session_id: s.plan_session_id,
    started_at: startedIso, rpe: rpe.value === '' ? null : Number(rpe.value),
    high_fatigue: fatigue.value === '' ? null : fatigue.value === 'true', results: completed }
}
async function save() {
  if (pending.value) return
  const body = attempt?.body ?? makeBody()
  if (!body) { error.value = new Error('Заполните подходы и результат для каждого отмеченного упражнения.'); return }
  await run(async () => {
    const { name, key } = await operationKey(body)
    attempt = { body, name, key }
    const saved = await api('/workouts', { method: 'POST', body, headers: { 'Idempotency-Key': key } })
    sessionStorage.removeItem(name)
    attempt = null
    retry.value = false
    notice.value = 'Тренировка сохранена'
    try {
      const page = await api('/workouts?limit=20&offset=0')
      workouts.value = page.items
      workoutsOffset.value = page.items.length
      workoutsMore.value = page.has_more
      loadAdjustmentEnabled.value = page.load_adjustment_enabled === true
      workoutsLoaded.value = true
      workoutsError.value = null
    } catch (failure) {
      workouts.value = [saved, ...workouts.value.filter(w => w.workout_id !== saved.workout_id)]
        .sort((a, b) => new Date(b.started_at) - new Date(a.started_at) || b.workout_id.localeCompare(a.workout_id))
      workoutsMore.value = false
      workoutsError.value = new Error('Тренировка сохранена, но историю не удалось обновить. Повторите загрузку истории.')
    }
    expanded.value[saved.workout_id] = false
  })
  if (error.value && attempt) retry.value = error.value.status === 503 || !error.value.status
}
function changed() { attempt = null; retry.value = false }
onMounted(() => { startedAt.value = localNow(); void loadSessions(); void loadWorkouts() })
</script>

<template>
  <main class="cabinet workout-journal">
    <header><p class="eyebrow">Персональная программа</p><h1>Журнал тренировок</h1></header>
    <p v-if="error" role="alert">{{ error.message }} <button v-if="retry" type="button" @click="save">Повторить отправку</button></p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <section class="form-panel">
      <h2>Записать тренировку</h2>
      <p v-if="sessionsError" role="alert">{{ sessionsError.message }} <button type="button" :disabled="sessionsPending" @click="loadSessions()">Повторить загрузку занятий</button></p>
      <label>Занятие плана
        <select v-model="selectedId" :disabled="pending" @change="changed">
          <option value="">Выберите занятие</option>
          <option v-for="s in sessions" :key="s.plan_session_id" :value="s.plan_session_id">Версия {{ s.version_no }} · {{ weekdays[s.weekday - 1] }} · {{ s.positions.map(p => p.display_name).join(', ') }}</option>
        </select>
      </label>
      <button v-if="sessionsMore" type="button" :disabled="sessionsPending" @click="loadSessions(false)">Загрузить ещё занятия</button>
      <label>Начало тренировки<input v-model="startedAt" type="datetime-local" step="0.001" :disabled="pending" @input="changed" /></label>
      <label>RPE<input v-model="rpe" type="number" min="0" max="10" :disabled="pending" @input="changed" /></label>
      <label>Сильная усталость
        <select v-model="fatigue" :disabled="pending" @change="changed"><option value="">Не указано</option><option value="false">Нет</option><option value="true">Да</option></select>
      </label>
      <fieldset v-for="position in selected?.positions ?? []" :key="position.item_id" class="position-fieldset">
        <legend>{{ position.display_name }}</legend>
        <p class="lab-num">{{ position.prescription.sets }} подходов · {{ position.prescription.kind === 'timed' ? `${position.prescription.duration_seconds} секунд` : `${position.prescription.reps} повторений` }}</p>
        <label class="field-label" :for="`sets-${position.item_id}`">Подходы — {{ position.display_name }}</label>
        <input :id="`sets-${position.item_id}`" v-model="results[position.item_id].completed_sets" type="number" min="1" :disabled="pending" @input="changed" />
        <template v-if="position.prescription.kind === 'timed'">
          <label class="field-label" :for="`duration-${position.item_id}`">Длительность, секунды — {{ position.display_name }}</label>
          <input :id="`duration-${position.item_id}`" v-model="results[position.item_id].duration_seconds" type="number" min="1" :disabled="pending" @input="changed" />
        </template>
        <template v-else>
          <label class="field-label" :for="`reps-${position.item_id}`">Повторения — {{ position.display_name }}</label>
          <input :id="`reps-${position.item_id}`" v-model="results[position.item_id].reps" type="number" min="1" :disabled="pending" @input="changed" />
        </template>
      </fieldset>
      <div class="form-actions">
        <button type="button" class="lab-btn-primary" :disabled="pending || !selected" @click="save">Сохранить тренировку</button>
      </div>
    </section>
    <section><h2>История</h2>
      <p v-if="workoutsError" role="alert">{{ workoutsError.message }} <button type="button" :disabled="workoutsPending" @click="loadWorkouts()">Повторить загрузку истории</button></p>
      <p v-if="workoutsLoaded && !workouts.length && !workoutsPending && !workoutsError">Здесь появятся записи после первой тренировки</p>
      <article v-for="w in workouts" :key="w.workout_id" class="form-panel workout-entry">
        <h3 class="lab-num">Версия {{ w.version_no }} · {{ new Date(w.started_at).toLocaleString('ru-RU') }}</h3>
        <div class="form-actions">
          <button v-if="loadAdjustmentEnabled" type="button" @click="router.push({ path: '/app/plans/new', query: { mode: 'adjust_load', workout_id: w.workout_id, base_plan_version_id: w.plan_version_id } })">Пересмотреть нагрузку</button>
          <button type="button" @click="expanded[w.workout_id] = !expanded[w.workout_id]">Подробности тренировки</button>
        </div>
        <div v-if="expanded[w.workout_id]" class="lab-row"><p class="lab-num">RPE: {{ w.rpe ?? 'не указано' }} · Сильная усталость: {{ w.high_fatigue === null ? 'не указано' : w.high_fatigue ? 'да' : 'нет' }}</p>
          <ul class="lab-num"><li v-for="result in w.results" :key="result.item_id">{{ result.display_name }}: {{ result.completed_sets }} подхода, {{ result.reps === null ? `${result.duration_seconds} секунд` : `${result.reps} повторений` }}</li></ul>
        </div>
      </article>
      <button v-if="workoutsMore" type="button" :disabled="workoutsPending" @click="loadWorkouts(false)">Загрузить ещё записи</button>
    </section>
    <p><RouterLink to="/app/plans/current">К текущему плану</RouterLink></p>
    <ImportedActivityPanel />
  </main>
</template>

<style scoped>
.workout-journal { width: min(100% - 2rem, 58rem); display: grid; grid-template-columns: minmax(0, 1fr); gap: 1.5rem; }
.eyebrow { color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
.form-panel { display: grid; grid-template-columns: minmax(0, 1fr); gap: 1rem; }
label { display: grid; gap: .35rem; }
.position-fieldset { display: grid; grid-template-columns: minmax(0, 1fr); gap: .5rem; border: 1px solid var(--border); border-radius: var(--radius); }
.position-fieldset .field-label { display: block; margin: .25rem 0 0; }
.workout-entry { margin-block: 1rem; }
</style>
