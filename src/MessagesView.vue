<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'

const router = useRouter()
const items = ref([])
const hasHistory = ref(false)
const serverUnreadCount = ref(0)
const loaded = ref(false)
const pending = ref(true)
const savingPrefs = ref(false)
const markingId = ref(null)
const filter = ref('all')
const error = ref(null)
const prefsError = ref(null)
const prefsNotice = ref('')
const prefs = reactive({
  inbox_enabled: true,
  email_enabled: false,
  email_address: '',
})
let operation = 0

const unreadCount = computed(() =>
  items.value.length
    ? items.value.filter((item) => !item.read_at).length
    : serverUnreadCount.value,
)

const visibleItems = computed(() =>
  filter.value === 'unread'
    ? items.value.filter((item) => !item.read_at)
    : items.value,
)

const reasonLabels = {
  ABSENCE_THRESHOLD_REACHED: 'Напоминание после перерыва в посещениях',
  RETURN_AFTER_BREAK: 'Предложение проверить план после возвращения',
}

function formatDate(iso) {
  return iso ? new Date(iso).toLocaleString('ru-RU') : ''
}

async function handleUnauthorized(failure) {
  if (failure.status === 401) {
    sessionStorage.removeItem('sportclubai.role')
    await router.replace('/app/login')
    return true
  }
  return false
}

async function load() {
  const current = ++operation
  pending.value = true
  error.value = null
  try {
    const [messagesData, prefsData] = await Promise.all([
      api('/messages'),
      api('/messages/preferences'),
    ])
    if (current !== operation) return
    items.value = messagesData.items ?? []
    hasHistory.value = Boolean(messagesData.has_history)
    serverUnreadCount.value = Number(messagesData.unread_count ?? 0)
    prefs.inbox_enabled = prefsData.inbox_enabled ?? true
    prefs.email_enabled = prefsData.email_enabled ?? false
    prefs.email_address = prefsData.email_address ?? ''
    loaded.value = true
  } catch (failure) {
    if (current !== operation) return
    if (!(await handleUnauthorized(failure))) error.value = failure
  } finally {
    if (current === operation) pending.value = false
  }
}

async function markRead(item) {
  if (item.read_at || markingId.value === item.id) return
  markingId.value = item.id
  error.value = null
  try {
    const updated = await api(`/messages/${encodeURIComponent(item.id)}/read`, { method: 'POST' })
    items.value = items.value.map((entry) => (entry.id === item.id ? updated : entry))
    serverUnreadCount.value = Math.max(0, serverUnreadCount.value - 1)
  } catch (failure) {
    if (!(await handleUnauthorized(failure))) error.value = failure
  } finally {
    markingId.value = null
  }
}

async function savePreferences() {
  if (savingPrefs.value) return
  savingPrefs.value = true
  prefsError.value = null
  prefsNotice.value = ''
  try {
    const saved = await api('/messages/preferences', {
      method: 'PUT',
      body: {
        inbox_enabled: Boolean(prefs.inbox_enabled),
        email_enabled: Boolean(prefs.email_enabled),
        email_address: prefs.email_address.trim() || null,
      },
    })
    prefs.inbox_enabled = Boolean(saved.inbox_enabled)
    prefs.email_enabled = Boolean(saved.email_enabled)
    prefs.email_address = saved.email_address ?? ''
    prefsNotice.value = 'Настройки доставки сохранены'
  } catch (failure) {
    if (!(await handleUnauthorized(failure))) prefsError.value = failure
  } finally {
    savingPrefs.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => {
  operation += 1
})
</script>

<template>
  <main class="cabinet messages-page">
    <header class="messages-header">
      <p class="eyebrow">Персональная программа</p>
      <h1>Сообщения</h1>
      <p class="intro">Напоминания о посещениях, предложения после перерыва и настройки доставки.</p>
    </header>

    <p v-if="pending" role="status">Загружаем сообщения…</p>

    <div v-if="error" class="form-panel error-panel" role="alert">
      <p>{{ error.message }}</p>
      <div class="form-actions">
        <button type="button" :disabled="pending" @click="load">Повторить</button>
      </div>
    </div>

    <section v-if="loaded" class="messages-section" aria-label="Входящие сообщения">
      <div class="filter-tabs" role="group" aria-label="Фильтр сообщений">
        <button type="button" :aria-pressed="filter === 'all'" @click="filter = 'all'">
          Все ({{ items.length }})
        </button>
        <button type="button" :aria-pressed="filter === 'unread'" @click="filter = 'unread'">
          Непрочитанные ({{ unreadCount }})
        </button>
      </div>

      <p v-if="!hasHistory && !items.length" class="empty-state">У вас пока нет сообщений</p>
      <p v-else-if="hasHistory && unreadCount === 0" class="empty-state">Новых сообщений пока нет</p>

      <div v-if="visibleItems.length" class="messages-list">
        <article
          v-for="item in visibleItems"
          :key="item.id"
          class="form-panel message-card"
          :class="{ 'message-card--unread': !item.read_at }"
        >
          <button
            type="button"
            class="message-trigger"
            :disabled="markingId === item.id"
            @click="markRead(item)"
          >
            <span class="message-title">{{ item.subject }}</span>
            <span class="message-badge" :class="item.read_at ? 'message-badge--read' : 'message-badge--new'">
              {{ item.read_at ? 'Прочитано' : 'Новое' }}
            </span>
          </button>
          <p class="message-body">{{ item.body }}</p>
          <p class="message-meta">
            <span>{{ formatDate(item.sent_at ?? item.created_at) }}</span>
            <span v-if="item.reason_code"> · {{ reasonLabels[item.reason_code] ?? item.reason_code }}</span>
          </p>
          <div v-if="item.action_path" class="form-actions">
            <RouterLink :to="item.action_path" class="action-link">
              {{ item.action_path === '/app/plans/current' ? 'Пересмотреть план' : 'Открыть' }}
            </RouterLink>
          </div>
        </article>
      </div>
    </section>

    <section v-if="loaded" class="preferences-section" aria-labelledby="prefs-title">
      <h2 id="prefs-title">Настройки доставки</h2>
      <form class="form-panel" @submit.prevent="savePreferences">
        <label class="checkbox-row">
          <input v-model="prefs.inbox_enabled" type="checkbox" :disabled="savingPrefs" />
          <span>Уведомления в кабинете</span>
        </label>
        <label class="checkbox-row">
          <input v-model="prefs.email_enabled" type="checkbox" :disabled="savingPrefs" />
          <span>Дублировать на email</span>
        </label>
        <label>
          Email для уведомлений
          <input
            v-model="prefs.email_address"
            type="email"
            autocomplete="email"
            placeholder="client@example.com"
            :disabled="savingPrefs"
          />
        </label>
        <p v-if="prefsError" role="alert">{{ prefsError.message }}</p>
        <p v-if="prefsNotice" role="status">{{ prefsNotice }}</p>
        <div class="form-actions">
          <button type="submit" :disabled="savingPrefs">Сохранить настройки</button>
        </div>
      </form>
    </section>

    <nav class="cabinet-links" aria-label="Разделы кабинета">
      <RouterLink to="/app/plans/current">Мой план</RouterLink>
      <RouterLink to="/app/workouts">Журнал тренировок</RouterLink>
      <RouterLink to="/app/profile">Тренировочный профиль</RouterLink>
    </nav>
  </main>
</template>

<style scoped>
.messages-page { width: min(100% - 2rem, 58rem); display: grid; gap: 1.5rem; }
.eyebrow { margin: 0 0 .35rem; color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
.messages-header h1 { margin: 0; font-size: clamp(2rem, 5vw, 3rem); }
.intro { margin: .5rem 0 0; color: var(--text-muted); }
.error-panel { border-color: var(--danger); }
.error-panel p { margin: 0; }
.messages-section, .preferences-section { display: grid; gap: 1rem; }
.preferences-section h2 { margin: 0; font-size: 1.35rem; }
.filter-tabs { display: flex; flex-wrap: wrap; gap: .75rem; }
.filter-tabs button[aria-pressed='true'] { border-color: var(--accent); color: var(--accent); }
.empty-state { margin: 0; padding: 1rem 1.25rem; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface); color: var(--text-muted); }
.messages-list { display: grid; gap: 1rem; }
.message-card { gap: .75rem; }
.message-card--unread { border-color: var(--accent); }
.message-trigger { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .75rem; width: 100%; text-align: left; font-weight: 700; }
.message-title { overflow-wrap: anywhere; }
.message-badge { font-size: .8rem; font-weight: 700; padding: .2rem .55rem; border-radius: 999px; border: 1px solid var(--border); }
.message-badge--new { border-color: var(--accent); color: var(--accent); }
.message-badge--read { color: var(--text-muted); }
.message-body, .message-meta { margin: 0; overflow-wrap: anywhere; }
.message-meta { color: var(--text-muted); font-size: .875rem; }
.action-link { display: inline-flex; align-items: center; min-height: 2.5rem; padding: .4rem .9rem; border-radius: .65rem; background: var(--accent); color: #172019; font-weight: 700; text-decoration: none; }
.checkbox-row { display: flex; align-items: center; gap: .6rem; }
.cabinet-links { display: flex; flex-wrap: wrap; gap: 1rem; }
</style>
