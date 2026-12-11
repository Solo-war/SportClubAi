<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'
import { weekdays } from './profileLabels.js'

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
const notice = ref('')
const retry = ref(false)
let attempt = null
const selected = computed(() => sessions.value.find(s => s.plan_session_id === selectedId.value))
watch(selected, s => { for (const p of s?.positions ?? []) results.value[p.item_id] ??= { completed_sets: '', reps: '', duration_seconds: '' } })

function localNow() {
  const date = new Date()
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
function isoWithOffset(local) {
  return new Date(local).toISOString()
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
async function run(action) {
  if (pending.value) return
  pending.value = true
  error.value = null
  try { await action() }
  catch (failure) {
    if (failure.status === 401) await router.replace('/app/login')
    else error.value = failure
  } finally { pending.value = false }
}
async function loadSessions(reset = true) {
  await run(async () => {
    const offset = reset ? 0 : sessionsOffset.value
    const page = await api(`/workouts/plan-sessions?limit=20&offset=${offset}`)
    sessions.value = reset ? page.items : [...sessions.value, ...page.items]
    sessionsOffset.value = offset + page.items.length
    sessionsMore.value = page.has_more
  })
}
async function loadWorkouts(reset = true) {
  await run(async () => {
    const offset = reset ? 0 : workoutsOffset.value
    const page = await api(`/workouts?limit=20&offset=${offset}`)
    workouts.value = reset ? page.items : [...workouts.value, ...page.items]
    workoutsOffset.value = offset + page.items.length
    workoutsMore.value = page.has_more
  })
}
function makeBody() {
  const s = selected.value
  if (!s || !startedAt.value) return null
  const completed = s.positions.flatMap(position => {
    const entry = results.value[position.item_id]
    if (!entry?.completed_sets) return []
    return [{ item_id: position.item_id, completed_sets: Number(entry.completed_sets),
      reps: position.prescription.kind === 'timed' ? null : Number(entry.reps) || null,
      duration_seconds: position.prescription.kind === 'timed' ? Number(entry.duration_seconds) || null : null }]
  })
  if (!completed.length) return null
  return { plan_version_id: s.plan_version_id, plan_session_id: s.plan_session_id,
    started_at: isoWithOffset(startedAt.value), rpe: rpe.value === '' ? null : Number(rpe.value),
    high_fatigue: fatigue.value === '' ? null : fatigue.value === 'true', results: completed }
}
async function save() {
  if (pending.value) return
  const body = attempt?.body ?? makeBody()
  if (!body) { error.value = new Error('Укажите время и результат хотя бы одного упражнения.'); return }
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
    } catch (failure) {
      workouts.value = [saved, ...workouts.value.filter(w => w.workout_id !== saved.workout_id)]
        .sort((a, b) => new Date(b.started_at) - new Date(a.started_at) || b.workout_id.localeCompare(a.workout_id))
      workoutsMore.value = false
      error.value = new Error('Тренировка сохранена, но историю не удалось обновить. Перезагрузите страницу.')
    }
    expanded.value[saved.workout_id] = false
  })
  if (error.value && attempt) retry.value = error.value.status === 503 || !error.value.status
}
function changed() { attempt = null; retry.value = false }
onMounted(async () => { startedAt.value = localNow(); await loadSessions(); await loadWorkouts() })
</script>

<template>
  <main class="cabinet workout-journal">
    <header><p class="eyebrow">Персональная программа</p><h1>Журнал тренировок</h1></header>
    <p v-if="error" role="alert">{{ error.message }} <button v-if="retry" type="button" @click="save">Повторить отправку</button></p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <section class="form-panel">
      <h2>Записать тренировку</h2>
      <label>Занятие плана
        <select v-model="selectedId" :disabled="pending" @change="changed">
          <option value="">Выберите занятие</option>
          <option v-for="s in sessions" :key="s.plan_session_id" :value="s.plan_session_id">Версия {{ s.version_no }} · {{ weekdays[s.weekday - 1] }} · {{ s.positions.map(p => p.display_name).join(', ') }}</option>
        </select>
      </label>
      <button v-if="sessionsMore" type="button" :disabled="pending" @click="loadSessions(false)">Загрузить ещё занятия</button>
      <label>Начало тренировки<input v-model="startedAt" type="datetime-local" step="1" :disabled="pending" @input="changed" /></label>
      <label>RPE<input v-model="rpe" type="number" min="0" max="10" :disabled="pending" @input="changed" /></label>
      <label>Сильная усталость
        <select v-model="fatigue" :disabled="pending" @change="changed"><option value="">Не указано</option><option value="false">Нет</option><option value="true">Да</option></select>
      </label>
      <fieldset v-for="position in selected?.positions ?? []" :key="position.item_id">
        <legend>{{ position.display_name }}</legend>
        <p>{{ position.prescription.sets }} подходов · {{ position.prescription.kind === 'timed' ? `${position.prescription.duration_seconds} секунд` : `${position.prescription.reps} повторений` }}</p>
        <label :for="`sets-${position.item_id}`">Подходы — {{ position.display_name }}</label>
        <input :id="`sets-${position.item_id}`" v-model="results[position.item_id].completed_sets" type="number" min="1" :disabled="pending" @input="changed" />
        <template v-if="position.prescription.kind === 'timed'">
          <label :for="`duration-${position.item_id}`">Длительность, секунды — {{ position.display_name }}</label>
          <input :id="`duration-${position.item_id}`" v-model="results[position.item_id].duration_seconds" type="number" min="1" :disabled="pending" @input="changed" />
        </template>
        <template v-else>
          <label :for="`reps-${position.item_id}`">Повторения — {{ position.display_name }}</label>
          <input :id="`reps-${position.item_id}`" v-model="results[position.item_id].reps" type="number" min="1" :disabled="pending" @input="changed" />
        </template>
      </fieldset>
      <button type="button" :disabled="pending || !selected" @click="save">Сохранить тренировку</button>
    </section>
    <section><h2>История</h2>
      <p v-if="!workouts.length && !pending">Здесь появятся записи после первой тренировки</p>
      <article v-for="w in workouts" :key="w.workout_id" class="form-panel workout-entry">
        <h3>Версия {{ w.version_no }} · {{ new Date(w.started_at).toLocaleString('ru-RU') }}</h3>
        <button type="button" @click="expanded[w.workout_id] = !expanded[w.workout_id]">Подробности тренировки</button>
        <div v-if="expanded[w.workout_id]"><p>RPE: {{ w.rpe ?? 'не указано' }} · Сильная усталость: {{ w.high_fatigue === null ? 'не указано' : w.high_fatigue ? 'да' : 'нет' }}</p>
          <ul><li v-for="result in w.results" :key="result.item_id">{{ result.display_name }}: {{ result.completed_sets }} подхода, {{ result.reps === null ? `${result.duration_seconds} секунд` : `${result.reps} повторений` }}</li></ul>
        </div>
      </article>
      <button v-if="workoutsMore" type="button" :disabled="pending" @click="loadWorkouts(false)">Загрузить ещё записи</button>
    </section>
    <p><RouterLink to="/app/plans/current">К текущему плану</RouterLink></p>
  </main>
</template>

<style scoped>
.workout-journal { width: min(100% - 2rem, 58rem); display: grid; gap: 1.5rem; }
.eyebrow { color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
.form-panel { display: grid; gap: 1rem; }
label { display: grid; gap: .35rem; }
fieldset { display: grid; gap: .5rem; border: 1px solid var(--border); border-radius: .5rem; }
.workout-entry { margin-block: 1rem; }
</style>
