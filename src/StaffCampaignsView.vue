<script setup>
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'
import StaffRetentionPanel from './StaffRetentionPanel.vue'

const router = useRouter()
const campaigns = ref([])
const loading = ref(true)
const submitting = ref(false)
const togglingId = ref(null)
const error = ref(null)
const retryAction = ref(null)
const notice = ref('')
const audienceByCampaign = ref({})
const audienceLoading = ref({})
const audienceError = ref({})
let operation = 0

const form = reactive({
  name: '',
  absence_days_threshold: 14,
  channels: ['inbox'],
  subject_template: '',
  body_template: '',
  action_path: '',
  status: 'active',
})

const reasonLabels = {
  ABSENCE_THRESHOLD_REACHED: 'Достигнут порог отсутствия',
  THRESHOLD_REACHED: 'Достигнут порог отсутствия',
  EARLY_OWL_SIGNAL: 'Ранний OWL-сигнал (не запускает отправку до порога кампании)',
  BELOW_THRESHOLD: 'Порог кампании ещё не достигнут',
  NO_ENABLED_CHANNELS: 'Нет активных каналов доставки',
  ALREADY_NOTIFIED: 'Напоминание за период уже создано',
}

const channelLabels = {
  inbox: 'Кабинет',
  email: 'Email',
}

function formatChannels(channels) {
  return (channels ?? []).map((channel) => channelLabels[channel] ?? channel).join(', ')
}

function applyCampaignDraft(draft) {
  if (!draft) return
  const validChannels = (draft.channels ?? []).filter((ch) => ch === 'inbox' || ch === 'email')
  form.name = draft.name ?? ''
  form.subject_template = draft.subject_template ?? ''
  form.body_template = draft.body_template ?? ''
  form.channels = validChannels.length ? validChannels : ['inbox']
  form.action_path = draft.action_path ?? ''
  notice.value = 'Черновик кампании подставлен из СППР'
}

async function handleUnauthorized(failure) {
  if (failure.status === 401) {
    sessionStorage.removeItem('sportclubai.role')
    await router.replace('/app/login')
    return true
  }
  return false
}

async function loadCampaigns() {
  const current = ++operation
  loading.value = true
  error.value = null
  retryAction.value = null
  try {
    const data = await api('/staff/engagement/campaigns')
    if (current !== operation) return
    campaigns.value = Array.isArray(data) ? data : (data.items ?? [])
  } catch (failure) {
    if (current !== operation) return
    if (!(await handleUnauthorized(failure))) {
      error.value = failure
      retryAction.value = loadCampaigns
    }
  } finally {
    if (current === operation) loading.value = false
  }
}

async function createCampaign() {
  if (submitting.value) return
  submitting.value = true
  error.value = null
  retryAction.value = null
  notice.value = ''
  try {
    const created = await api('/staff/engagement/campaigns', {
      method: 'POST',
      body: {
        name: form.name.trim(),
        status: form.status,
        absence_days_threshold: Number(form.absence_days_threshold),
        channels: [...form.channels],
        subject_template: form.subject_template.trim(),
        body_template: form.body_template.trim(),
        action_path: form.action_path.trim() || null,
      },
    })
    campaigns.value = [created, ...campaigns.value]
    form.name = ''
    form.absence_days_threshold = 14
    form.channels = ['inbox']
    form.subject_template = ''
    form.body_template = ''
    form.action_path = ''
    form.status = 'active'
    notice.value = 'Кампания создана'
  } catch (failure) {
    if (!(await handleUnauthorized(failure))) {
      error.value = failure
      retryAction.value = createCampaign
    }
  } finally {
    submitting.value = false
  }
}

async function toggleStatus(campaign) {
  if (togglingId.value === campaign.id) return
  const nextStatus = campaign.status === 'active' ? 'paused' : 'active'
  togglingId.value = campaign.id
  error.value = null
  retryAction.value = null
  notice.value = ''
  try {
    const updated = await api(`/staff/engagement/campaigns/${encodeURIComponent(campaign.id)}`, {
      method: 'PATCH',
      body: { status: nextStatus },
    })
    campaigns.value = campaigns.value.map((item) => (item.id === campaign.id ? updated : item))
    notice.value = nextStatus === 'paused' ? 'Кампания приостановлена' : 'Кампания возобновлена'
  } catch (failure) {
    if (!(await handleUnauthorized(failure))) {
      error.value = failure
      retryAction.value = () => toggleStatus(campaign)
    }
  } finally {
    togglingId.value = null
  }
}

async function previewAudience(campaign) {
  audienceLoading.value = { ...audienceLoading.value, [campaign.id]: true }
  audienceError.value = { ...audienceError.value, [campaign.id]: null }
  try {
    const data = await api(`/staff/engagement/campaigns/${encodeURIComponent(campaign.id)}/audience`)
    audienceByCampaign.value = {
      ...audienceByCampaign.value,
      [campaign.id]: Array.isArray(data) ? data : (data.items ?? []),
    }
  } catch (failure) {
    if (!(await handleUnauthorized(failure))) {
      audienceError.value = { ...audienceError.value, [campaign.id]: failure }
    }
  } finally {
    audienceLoading.value = { ...audienceLoading.value, [campaign.id]: false }
  }
}

onMounted(() => {
  if (sessionStorage.getItem('sportclubai.role') !== 'staff') {
    router.replace('/app/login')
    return
  }
  void loadCampaigns()
})

onBeforeUnmount(() => {
  operation += 1
})
</script>

<template>
  <main class="cabinet staff-campaigns">
    <header>
      <p class="eyebrow">ИИ-тренер / сотрудник</p>
      <h1>Кампании вовлечённости</h1>
      <p class="intro">Настройка автоматических напоминаний и просмотр расчётной аудитории.</p>
    </header>

    <p v-if="loading" role="status">Загружаем кампании…</p>
    <p v-if="notice" role="status">{{ notice }}</p>

    <div v-if="error" class="form-panel error-panel" role="alert">
      <p>{{ error.message }}</p>
      <div class="form-actions">
        <button type="button" @click="retryAction?.()">Повторить</button>
      </div>
    </div>

    <StaffRetentionPanel @apply-draft="applyCampaignDraft" />

    <section aria-labelledby="create-campaign-title">
      <h2 id="create-campaign-title">Новая кампания</h2>
      <form class="form-panel" @submit.prevent="createCampaign">
        <label>
          Название кампании
          <input v-model="form.name" type="text" maxlength="160" required :disabled="submitting" />
        </label>
        <label>
          Порог отсутствия (дней)
          <input v-model.number="form.absence_days_threshold" type="number" min="1" required :disabled="submitting" />
        </label>
        <fieldset>
          <legend>Каналы доставки</legend>
          <label>
            <input v-model="form.channels" type="checkbox" value="inbox" :disabled="submitting" />
            Кабинет
          </label>
          <label>
            <input v-model="form.channels" type="checkbox" value="email" :disabled="submitting" />
            Email
          </label>
        </fieldset>
        <label>
          Заголовок сообщения
          <input v-model="form.subject_template" type="text" maxlength="200" required :disabled="submitting" />
        </label>
        <label>
          Текст сообщения
          <textarea v-model="form.body_template" rows="3" required :disabled="submitting" />
        </label>
        <label>
          Путь действия (необязательно)
          <input v-model="form.action_path" type="text" maxlength="120" placeholder="/app/plans/current" :disabled="submitting" />
        </label>
        <label>
          Начальный статус
          <select v-model="form.status" :disabled="submitting">
            <option value="active">Активна</option>
            <option value="paused">Приостановлена</option>
          </select>
        </label>
        <div class="form-actions">
          <button
            type="submit"
            :disabled="submitting || !form.name.trim() || !form.channels.length || !form.subject_template.trim() || !form.body_template.trim() || !(Number(form.absence_days_threshold) >= 1)"
          >
            Создать кампанию
          </button>
        </div>
      </form>
    </section>

    <section aria-labelledby="campaign-list-title" class="campaigns-section">
      <h2 id="campaign-list-title">Список кампаний</h2>
      <p v-if="!loading && !error && !campaigns.length" class="empty-state">Кампаний пока нет</p>

      <article v-for="campaign in campaigns" :key="campaign.id" class="form-panel campaign-card">
        <div class="campaign-head">
          <h3>{{ campaign.name }}</h3>
          <span class="status-badge" :class="campaign.status === 'active' ? 'status-badge--active' : 'status-badge--paused'">
            {{ campaign.status === 'active' ? 'Активна' : 'Приостановлена' }}
          </span>
        </div>
        <p><strong>Порог:</strong> {{ campaign.absence_days_threshold }} дн. · <strong>Каналы:</strong> {{ formatChannels(campaign.channels) }}</p>
        <p><strong>Заголовок:</strong> {{ campaign.subject_template }}</p>
        <p>{{ campaign.body_template }}</p>
        <p v-if="campaign.action_path"><strong>Действие:</strong> <code>{{ campaign.action_path }}</code></p>

        <div class="form-actions">
          <button type="button" :disabled="togglingId === campaign.id" @click="toggleStatus(campaign)">
            {{ campaign.status === 'active' ? 'Приостановить' : 'Возобновить' }}
          </button>
          <button type="button" :disabled="!!audienceLoading[campaign.id]" @click="previewAudience(campaign)">
            {{ audienceByCampaign[campaign.id] ? 'Обновить аудиторию' : 'Посмотреть аудиторию' }}
          </button>
        </div>

        <p v-if="audienceLoading[campaign.id]" role="status">Рассчитываем аудиторию</p>
        <p v-if="audienceError[campaign.id]" role="alert">{{ audienceError[campaign.id].message }}</p>

        <div v-if="audienceByCampaign[campaign.id] && !audienceLoading[campaign.id]" class="audience-box">
          <p v-if="!audienceByCampaign[campaign.id].length" class="empty-audience">Подходящих получателей пока нет</p>
          <ul v-else class="audience-list">
            <li v-for="candidate in audienceByCampaign[campaign.id]" :key="candidate.client_id">
              <div class="candidate-row">
                <strong>{{ candidate.client_id }}</strong>
                <span>Дней без визита: {{ candidate.days_absent }}</span>
                <span class="status-badge" :class="candidate.eligible ? 'status-badge--active' : 'status-badge--paused'">
                  {{ candidate.eligible ? 'Подходит под порог' : ((candidate.reason_codes ?? []).includes('BELOW_THRESHOLD') ? 'Порог не достигнут' : 'Не отправляется') }}
                </span>
                <span v-if="candidate.early_signal" class="status-badge status-badge--early">
                  Ранний OWL-сигнал
                </span>
              </div>
              <p class="candidate-reasons">
                {{ (candidate.reason_codes ?? []).map((code) => reasonLabels[code] ?? code).join(' · ') }}
              </p>
            </li>
          </ul>
        </div>
      </article>
    </section>

    <nav class="staff-links" aria-label="Разделы сотрудника">
      <RouterLink to="/staff/engagement/deliveries">История отправок</RouterLink>
      <RouterLink to="/staff/training/visits">Подтверждённые посещения</RouterLink>
      <RouterLink to="/staff/training/reviews">Проверка планов</RouterLink>
    </nav>
  </main>
</template>

<style scoped>
.staff-campaigns { width: min(100% - 2rem, 58rem); display: grid; gap: 1.5rem; }
.eyebrow { margin: 0 0 .35rem; color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
h1 { margin: 0; font-size: clamp(2rem, 5vw, 3rem); }
h2 { margin: 0 0 .75rem; font-size: 1.35rem; }
.intro { margin: .5rem 0 0; color: var(--text-muted); }
.error-panel { border-color: var(--danger); }
.error-panel p { margin: 0; }
.campaigns-section { display: grid; gap: 1rem; }
.campaign-card p, .campaign-card h3 { margin: 0; overflow-wrap: anywhere; }
.campaign-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .75rem; }
.status-badge { font-size: .8rem; font-weight: 700; padding: .2rem .6rem; border-radius: 999px; border: 1px solid var(--border); }
.status-badge--active { border-color: var(--accent); color: var(--accent); }
.status-badge--paused { color: var(--text-muted); }
.status-badge--early { border-color: #d7b46a; color: #f1d48a; }
.empty-state, .empty-audience { margin: 0; color: var(--text-muted); }
.audience-box { padding-top: .75rem; border-top: 1px solid var(--border); }
.audience-list { display: grid; gap: .75rem; margin: 0; padding-left: 1.25rem; }
.candidate-row { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem .75rem; }
.candidate-reasons { margin: .25rem 0 0; color: var(--text-muted); font-size: .9rem; }
.staff-links { display: flex; flex-wrap: wrap; gap: 1rem; }
textarea { font: inherit; padding: .55rem .75rem; border: 1px solid var(--field-border); border-radius: .65rem; background: var(--surface-elevated); color: var(--text-primary); }
</style>
