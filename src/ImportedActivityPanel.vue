<script setup>
import { ref } from 'vue'
import { api } from './api/client.js'

const consentPath = '/clients/me/activity-import/consent'
const importPath = '/workouts/imported-activity'
const consent = ref(null)
const records = ref([])
const hasMore = ref(false)
const busy = ref(false)
const error = ref('')
const confirmDelete = ref(false)
const time = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' })

async function run(action) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await action() }
  catch (failure) { error.value = failure.message; if (failure.status === 401 || failure.status === 403) { consent.value = null; records.value = [] } }
  finally { busy.value = false }
}
async function loadRecords(append = false) {
  const data = await api(`${importPath}?limit=50&offset=${append ? records.value.length : 0}`)
  records.value = append ? [...records.value, ...data.items] : data.items
  hasMore.value = data.has_more
}
function refresh() {
  return run(async () => {
    consent.value = await api(consentPath)
    await loadRecords()
  })
}
function changeConsent(method) {
  return run(async () => { consent.value = await api(consentPath, { method }) })
}
function deleteRecords() {
  return run(async () => {
    await api(importPath, { method: 'DELETE' })
    confirmDelete.value = false
    await loadRecords()
  })
}
</script>

<template>
  <details class="form-panel" @toggle="event => { if (event.target.open) refresh() }">
    <summary>Активность из Health Connect</summary>
    <p>Приложение Android может передавать шаги и записи занятий с вашего согласия. Эти сведения хранятся отдельно от подтверждённых клубных посещений.</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="busy" role="status">Загрузка…</p>
    <template v-if="consent">
      <div class="consent-row">
        <span class="lab-badge" :class="consent.active ? 'lab-badge--accent' : ''">
          Согласие {{ consent.active ? 'действует' : 'не действует' }}
        </span>
        <span v-if="consent.revoked_at" class="metadata lab-num">отозвано {{ time.format(new Date(consent.revoked_at)) }}</span>
      </div>
      <div class="form-actions">
        <button v-if="consent.active" :disabled="busy" type="button" @click="changeConsent('DELETE')">Отозвать согласие</button>
        <button v-else :disabled="busy" type="button" class="lab-btn-primary" @click="changeConsent('POST')">Разрешить импорт шагов и занятий</button>
      </div>
      <p v-if="!records.length && !busy" class="metadata">Импортированных записей пока нет.</p>
      <ul v-else class="activity-list">
        <li v-for="row in records" :key="[row.source_package, row.record_type, row.source_record_id].join(':')" class="lab-row lab-num">
          <strong>{{ row.record_type === 'steps' ? `Шаги — ${row.steps}` : `Занятие (тип ${row.exercise_type})` }}</strong>
          · {{ time.format(new Date(row.start_at)) }} – {{ time.format(new Date(row.end_at)) }}
          <br /><span class="metadata">Health Connect · {{ row.source_package }} · импорт {{ time.format(new Date(row.imported_at)) }}</span>
        </li>
      </ul>
      <div v-if="hasMore || records.length" class="form-actions">
        <button v-if="hasMore" :disabled="busy" type="button" @click="run(() => loadRecords(true))">Показать ещё записи</button>
        <template v-if="records.length">
          <button v-if="!confirmDelete" :disabled="busy" type="button" @click="confirmDelete = true">Удалить импортированные записи</button>
          <template v-else>
            <button :disabled="busy" type="button" class="danger-btn" @click="deleteRecords">Подтвердить удаление импортированных записей</button>
            <button :disabled="busy" type="button" @click="confirmDelete = false">Отмена</button>
          </template>
        </template>
      </div>
    </template>
  </details>
</template>

<style scoped>
summary { cursor: pointer; font-weight: 700; }
.consent-row { display: flex; flex-wrap: wrap; align-items: center; gap: .6rem; }
.activity-list { display: grid; gap: .65rem; padding: 0; margin: 0; list-style: none; overflow-wrap: anywhere; }
.danger-btn { border-color: var(--danger); background: var(--danger-soft); color: var(--danger); }
</style>
