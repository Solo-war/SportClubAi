<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'

const props = defineProps({ admin: Boolean })
const router = useRouter()
const campaigns = ref([])
const deliveries = ref([])
const hasMore = ref(false)
const expanded = ref({})
const loaded = ref(false)
const pending = ref(false)
const error = ref(null)
let operation = 0

const filters = reactive({
  campaign_id: '',
  client_id: '',
  status: '',
})

const statusLabels = {
  queued: 'В очереди',
  sent: 'Отправлено',
  cancelled: 'Отменено',
  failed: 'Ошибка',
  uncertain: 'Статус не подтверждён',
}

const channelLabels = {
  inbox: 'Кабинет',
  email: 'Email',
}

const attemptStatusLabels = {
  succeeded: 'Успешно',
  failed: 'Ошибка',
  uncertain: 'Неопределённый исход',
}

const reasonLabels = {
  ABSENCE_THRESHOLD_REACHED: 'Достигнут порог отсутствия',
  RETURN_AFTER_BREAK: 'Возвращение после перерыва',
}

const cancelLabels = {
  RETURN_VISIT_CONFIRMED: 'Клиент вернулся — визит подтверждён',
  CAMPAIGN_PAUSED: 'Кампания приостановлена до отправки',
  CHANNEL_DISABLED: 'Канал отключён клиентом',
}

const campaignNames = computed(() => new Map(campaigns.value.map((c) => [c.id, c.name])))

function deliveryBadgeClass(status) {
  if (status === 'sent') return 'lab-badge--accent status-badge--sent'
  if (status === 'failed') return 'lab-badge--danger status-badge--failed'
  if (status === 'uncertain') return 'lab-badge--warn status-badge--uncertain'
  return `status-badge--${status}`
}

function campaignLabel(item) {
  if (item.campaign_name) return item.campaign_name
  if (item.campaign_id) return campaignNames.value.get(item.campaign_id) ?? item.campaign_id
  return item.system_kind === 'return_plan_review' ? 'Системное предложение (возвращение)' : 'Системное'
}

function formatDate(iso) {
  return iso ? new Date(iso).toLocaleString('ru-RU') : '—'
}

async function handleUnauthorized(failure) {
  if (failure.status === 401) {
    sessionStorage.removeItem('sportclubai.role')
    await router.replace('/app/login')
    return true
  }
  return false
}

async function loadCampaignOptions() {
  try {
    const data = await api('/staff/engagement/campaigns')
    campaigns.value = Array.isArray(data) ? data : (data.items ?? [])
  } catch (failure) {
    await handleUnauthorized(failure)
  }
}

async function loadDeliveries(reset = true) {
  const current = ++operation
  pending.value = true
  error.value = null
  try {
    const nextOffset = reset ? 0 : deliveries.value.length
    const params = new URLSearchParams()
    if (filters.campaign_id) params.set('campaign_id', filters.campaign_id)
    if (filters.client_id.trim()) params.set('client_id', filters.client_id.trim())
    if (filters.status) params.set('status', filters.status)
    if (nextOffset > 0) params.set('offset', String(nextOffset))
    const query = params.toString()
    const data = await api(`/staff/engagement/deliveries${query ? `?${query}` : ''}`)
    if (current !== operation) return
    const items = Array.isArray(data) ? data : (data.items ?? [])
    deliveries.value = reset ? items : [...deliveries.value, ...items]
    hasMore.value = Array.isArray(data) ? false : Boolean(data.has_more)
    loaded.value = true
  } catch (failure) {
    if (current !== operation) return
    if (!(await handleUnauthorized(failure))) error.value = failure
  } finally {
    if (current === operation) pending.value = false
  }
}

function resetFilters() {
  filters.campaign_id = ''
  filters.client_id = ''
  filters.status = ''
  void loadDeliveries()
}

function toggleDetails(id) {
  expanded.value = { ...expanded.value, [id]: !expanded.value[id] }
}

onMounted(() => {
  if (sessionStorage.getItem('sportclubai.role') !== (props.admin ? 'admin' : 'staff')) {
    router.replace('/app/login')
    return
  }
  void loadCampaignOptions()
  void loadDeliveries()
})

onBeforeUnmount(() => {
  operation += 1
})
</script>

<template>
  <main class="cabinet staff-deliveries">
    <header>
      <p class="eyebrow">ИИ-тренер / {{ admin ? 'администратор' : 'сотрудник' }}</p>
      <h1>История отправок</h1>
      <p class="intro">Состояние сообщений по кампаниям, клиентам и попыткам доставки.</p>
    </header>

    <form class="form-panel" @submit.prevent="loadDeliveries(true)">
      <label>
        Кампания
        <select v-model="filters.campaign_id" @change="loadDeliveries(true)">
          <option value="">Все кампании</option>
          <option v-for="campaign in campaigns" :key="campaign.id" :value="campaign.id">
            {{ campaign.name }}
          </option>
        </select>
      </label>
      <label>
        UUID клиента
        <input v-model="filters.client_id" type="text" placeholder="Все клиенты" />
      </label>
      <label>
        Статус
        <select v-model="filters.status" @change="loadDeliveries(true)">
          <option value="">Все статусы</option>
          <option value="queued">В очереди</option>
          <option value="sent">Отправлено</option>
          <option value="cancelled">Отменено</option>
          <option value="failed">Ошибка</option>
          <option value="uncertain">Статус не подтверждён</option>
        </select>
      </label>
      <div class="form-actions">
        <button type="submit" :disabled="pending">Применить</button>
        <button type="button" :disabled="pending" @click="resetFilters">Сбросить</button>
      </div>
    </form>

    <p v-if="pending" role="status">Загружаем историю отправок…</p>

    <div v-if="error" class="form-panel error-panel" role="alert">
      <p>{{ error.message }}</p>
      <div class="form-actions">
        <button type="button" :disabled="pending" @click="loadDeliveries(true)">Повторить</button>
      </div>
    </div>

    <p v-if="loaded && !pending && !error && !deliveries.length" class="empty-state">
      По выбранным условиям отправок нет
    </p>

    <section v-if="deliveries.length" class="deliveries-list" aria-label="Отправки">
      <article v-for="item in deliveries" :key="item.id" class="form-panel delivery-card">
        <div class="delivery-head">
          <strong>{{ item.subject }}</strong>
          <span class="status-badge lab-badge" :class="deliveryBadgeClass(item.status)">
            {{ statusLabels[item.status] ?? item.status }}
          </span>
        </div>
        <p><strong>Клиент:</strong> {{ item.client_id }}</p>
        <p>
          <strong>Канал:</strong> {{ channelLabels[item.channel] ?? item.channel }} ·
          <strong>Кампания:</strong> {{ campaignLabel(item) }}
        </p>
        <p>
          <strong>Создано:</strong> <span class="lab-num">{{ formatDate(item.created_at) }}</span> ·
          <strong>Отправлено:</strong> <span class="lab-num">{{ formatDate(item.sent_at) }}</span>
        </p>
        <div class="form-actions">
          <button
            type="button"
            :aria-expanded="Boolean(expanded[item.id])"
            @click="toggleDetails(item.id)"
          >
            {{ expanded[item.id] ? 'Скрыть подробности' : 'Подробности' }}
          </button>
        </div>

        <div v-if="expanded[item.id]" class="delivery-details">
          <p v-if="item.reason_code"><strong>Основание:</strong> {{ reasonLabels[item.reason_code] ?? item.reason_code }}</p>
          <p v-if="item.cancel_reason"><strong>Причина отмены:</strong> {{ cancelLabels[item.cancel_reason] ?? item.cancel_reason }}</p>
          <ul v-if="item.attempts?.length" class="attempt-list">
            <li v-for="attempt in item.attempts" :key="attempt.id" class="lab-row">
              <span class="lab-num">{{ formatDate(attempt.attempted_at) }}</span> · {{ channelLabels[attempt.channel] ?? attempt.channel }} · {{ attemptStatusLabels[attempt.status] ?? attempt.status }}
              <p v-if="attempt.error_message" class="attempt-error">{{ attempt.error_message }}</p>
            </li>
          </ul>
          <p v-else class="empty-attempts">Попыток внешней отправки нет</p>
        </div>
      </article>
      <div v-if="hasMore" class="form-actions">
        <button type="button" :disabled="pending" @click="loadDeliveries(false)">Загрузить ещё</button>
      </div>
    </section>

    <nav class="staff-links" aria-label="Разделы сотрудника">
      <RouterLink :to="admin ? '/admin/campaigns' : '/staff/engagement/campaigns'">Кампании</RouterLink>
      <RouterLink v-if="admin" to="/admin/accounts">Учётные записи</RouterLink>
      <RouterLink v-if="!admin" to="/staff/training/visits">Подтверждённые посещения</RouterLink>
      <RouterLink v-if="!admin" to="/staff/training/reviews">Проверка планов</RouterLink>
    </nav>
  </main>
</template>

<style scoped>
.staff-deliveries { width: min(100% - 2rem, 64rem); display: grid; gap: 1.5rem; }
.eyebrow { margin: 0 0 .35rem; color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
h1 { margin: 0; font-size: clamp(1.75rem, 4vw, 2.5rem); }
.intro { margin: .5rem 0 0; color: var(--text-muted); }
.error-panel { border-color: var(--danger); }
.error-panel p { margin: 0; }
.empty-state, .empty-attempts { margin: 0; color: var(--text-muted); }
.deliveries-list { display: grid; gap: 1rem; }
.delivery-card p { margin: 0; overflow-wrap: anywhere; }
.delivery-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .75rem; }
.status-badge--cancelled, .status-badge--queued { color: var(--text-muted); }
.delivery-details { display: grid; gap: .6rem; padding-top: .85rem; border-top: 1px solid var(--border); }
.attempt-list { list-style: none; display: grid; gap: .5rem; margin: 0; padding: 0; }
.attempt-error { margin: .35rem 0 0; color: var(--danger); font-size: .88rem; }
.staff-links { display: flex; flex-wrap: wrap; gap: 1rem; padding-top: .5rem; border-top: 1px solid var(--border); }
</style>
