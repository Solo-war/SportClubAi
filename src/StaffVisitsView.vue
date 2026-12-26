<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'

const router = useRouter()
const clientId = ref('')
const activeClient = ref('')
const showingClient = computed(() => loaded.value && clientId.value.trim() === activeClient.value)
const visitedAt = ref('')
const visits = ref([])
const lastVisitedAt = ref(null)
const offset = ref(0)
const hasMore = ref(false)
const loaded = ref(false)
const pending = ref(false)
const error = ref(null)
const notice = ref('')
let attempt = null

function localNow() {
  const date = new Date()
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19)
}
function changed() { attempt = null }
async function operationKey(client, body) {
  const bytes = new TextEncoder().encode(JSON.stringify({ client, body }))
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  const fingerprint = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('')
  const name = `sportclubai.visit:${fingerprint}`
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
    if (failure.status === 401) { sessionStorage.removeItem('sportclubai.role'); await router.replace('/app/login') }
    else error.value = failure
  } finally { pending.value = false }
}
async function load(reset = true) {
  const client = reset ? clientId.value.trim() : activeClient.value
  if (!client || pending.value) return
  await run(async () => {
    const nextOffset = reset ? 0 : offset.value
    const data = await api(`/staff/training/clients/${encodeURIComponent(client)}/visits?limit=20&offset=${nextOffset}`)
    activeClient.value = client
    visits.value = reset ? data.items : [...visits.value, ...data.items]
    offset.value = nextOffset + data.items.length
    hasMore.value = data.has_more
    lastVisitedAt.value = data.last_visited_at
    loaded.value = true
    if (reset) { attempt = null; notice.value = '' }
  })
  if (error.value && reset) { loaded.value = false; activeClient.value = ''; visits.value = [] }
}
async function confirm() {
  if (pending.value || !showingClient.value) return
  const client = attempt?.client ?? activeClient.value
  let body = attempt?.body
  if (!body) {
    const parsed = new Date(visitedAt.value)
    if (Number.isNaN(parsed.getTime())) {
      error.value = new Error('Укажите корректные дату и время посещения.')
      return
    }
    body = { visited_at: parsed.toISOString() }
  }
  await run(async () => {
    const { name, key } = await operationKey(client, body)
    attempt = { client, body, name, key }
    const saved = await api(`/staff/training/clients/${encodeURIComponent(client)}/visits`, { method: 'POST', body, headers: { 'Idempotency-Key': key } })
    sessionStorage.removeItem(name)
    attempt = null
    notice.value = 'Посещение подтверждено'
    try {
      const page = await api(`/staff/training/clients/${encodeURIComponent(client)}/visits?limit=20&offset=0`)
      visits.value = page.items
      offset.value = page.items.length
      hasMore.value = page.has_more
      lastVisitedAt.value = page.last_visited_at
    } catch (failure) {
      visits.value = [saved, ...visits.value.filter(v => v.visit_id !== saved.visit_id)]
        .sort((a, b) => new Date(b.visited_at) - new Date(a.visited_at) || b.visit_id.localeCompare(a.visit_id))
      hasMore.value = false
      if (!lastVisitedAt.value || new Date(saved.visited_at) > new Date(lastVisitedAt.value)) lastVisitedAt.value = saved.visited_at
      error.value = new Error('Посещение сохранено, но историю не удалось обновить. Повторите поиск.')
    }
  })
}
visitedAt.value = localNow()
</script>

<template>
  <main class="cabinet staff-visits">
    <header><p class="eyebrow">ИИ-тренер / сотрудник</p><h1>Подтверждённые посещения</h1></header>
    <div class="form-panel">
      <label>UUID клиента<input v-model="clientId" type="text" :disabled="pending" /></label>
      <button type="button" :disabled="pending || !clientId.trim()" @click="load()">Найти посещения</button>
    </div>
    <div v-if="error" class="form-panel error-panel" role="alert">
      <p>{{ error.message }}</p>
      <div v-if="attempt && showingClient" class="form-actions">
        <button type="button" :disabled="pending" @click="confirm">Повторить подтверждение</button>
      </div>
    </div>
    <p v-if="notice" role="status">{{ notice }}</p>
    <template v-if="showingClient">
      <div class="lab-row client-summary">
        <p>Клиент: <strong>{{ activeClient }}</strong></p>
        <p>Последнее посещение: <span class="lab-num">{{ lastVisitedAt ? new Date(lastVisitedAt).toLocaleString('ru-RU') : 'пока нет' }}</span></p>
      </div>
      <div class="form-panel">
        <label>Дата и время посещения<input v-model="visitedAt" type="datetime-local" step="1" :disabled="pending" @input="changed" /></label>
        <div class="form-actions">
          <button type="button" class="lab-btn-primary" :disabled="pending || !visitedAt" @click="confirm">Подтвердить посещение</button>
        </div>
      </div>
      <section class="lab-card visits-section">
        <h2>История посещений</h2>
        <p v-if="!visits.length" class="empty-state">У клиента пока нет подтверждённых посещений</p>
        <ul v-else class="visits-list">
          <li v-for="visit in visits" :key="visit.visit_id" class="lab-row lab-num">{{ new Date(visit.visited_at).toLocaleString('ru-RU') }}</li>
        </ul>
        <div v-if="hasMore" class="form-actions">
          <button type="button" :disabled="pending" @click="load(false)">Загрузить ещё</button>
        </div>
      </section>
    </template>
    <nav class="staff-links" aria-label="Разделы сотрудника">
      <RouterLink to="/staff/training/reviews">К проверке планов</RouterLink>
      <RouterLink to="/staff/engagement/campaigns">Кампании</RouterLink>
      <RouterLink to="/staff/engagement/deliveries">История отправок</RouterLink>
    </nav>
  </main>
</template>

<style scoped>
.staff-visits { width: min(100% - 2rem, 64rem); display: grid; gap: 1.25rem; }
.eyebrow { margin: 0 0 .35rem; color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
.error-panel { border-color: var(--danger); }
.error-panel p, .client-summary p, .visits-section h2, .empty-state { margin: 0; }
.client-summary { display: grid; gap: .35rem; overflow-wrap: anywhere; }
.empty-state { color: var(--text-muted); }
.visits-list { list-style: none; margin: 0; padding: 0; display: grid; gap: .5rem; }
.staff-links { display: flex; flex-wrap: wrap; gap: 1rem; padding-top: .5rem; border-top: 1px solid var(--border); }
</style>
