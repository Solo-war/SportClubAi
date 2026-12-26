<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'
import StaffRetentionPanel from './StaffRetentionPanel.vue'

const props = defineProps({ admin: Boolean })
const router = useRouter()
const owners = ref([])
const legacyOwner = reactive({})
const scopeLabels = { assigned: 'Клиенты назначенного тренера', club: 'Весь клуб', legacy: 'Область не назначена' }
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

const activeCampaignCount = computed(() => campaigns.value.filter((item) => item.status === 'active').length)
const pausedCampaignCount = computed(() => campaigns.value.filter((item) => item.status !== 'active').length)
const legacyCampaignCount = computed(() => campaigns.value.filter((item) => item.scope === 'legacy').length)

function campaignBadgeClass(campaign) {
  if (campaign.status === 'active') return 'lab-badge--accent status-badge--active'
  if (campaign.scope === 'legacy' || campaign.pause_reason === 'LEGACY_SCOPE_UNASSIGNED') {
    return 'lab-badge--warn status-badge--paused'
  }
  return 'status-badge--paused'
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
    const [data, accounts] = await Promise.all([api('/staff/engagement/campaigns'), props.admin ? api('/admin/accounts') : null])
    if (current !== operation) return
    campaigns.value = Array.isArray(data) ? data : (data.items ?? [])
    owners.value = (accounts?.items ?? []).filter(account => !account.disabled_at && ['staff', 'admin'].includes(account.role))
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
        ...(props.admin ? { scope: 'club' } : {}),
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

async function assignLegacy(campaign) {
  const owner = owners.value.find(account => account.id === legacyOwner[campaign.id])
  if (!owner || togglingId.value) return
  togglingId.value = campaign.id
  error.value = null
  try {
    const updated = await api(`/staff/engagement/campaigns/${encodeURIComponent(campaign.id)}`, {
      method: 'PATCH', body: { owner_id: owner.id, scope: owner.role === 'admin' ? 'club' : 'assigned' },
    })
    campaigns.value = campaigns.value.map(item => item.id === campaign.id ? updated : item)
    notice.value = 'Область кампании назначена'
  } catch (failure) {
    if (!(await handleUnauthorized(failure))) {
      error.value = failure
      retryAction.value = () => assignLegacy(campaign)
    }
  } finally { togglingId.value = null }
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
  if (sessionStorage.getItem('sportclubai.role') !== (props.admin ? 'admin' : 'staff')) {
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
      <p class="eyebrow">ИИ-тренер / {{ admin ? 'администратор' : 'сотрудник' }}</p>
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

    <div v-if="!loading && !error" class="lab-kpi-grid" aria-label="Сводка кампаний">
      <div class="lab-kpi">
        <div class="lab-kpi-label">Всего кампаний</div>
        <div class="lab-kpi-value lab-num">{{ campaigns.length }}</div>
      </div>
      <div class="lab-kpi">
        <div class="lab-kpi-label">Активных</div>
        <div class="lab-kpi-value lab-num">{{ activeCampaignCount }}</div>
      </div>
      <div class="lab-kpi">
        <div class="lab-kpi-label">Приостановлено</div>
        <div class="lab-kpi-value lab-num">{{ pausedCampaignCount }}</div>
      </div>
      <div v-if="admin && legacyCampaignCount > 0" class="lab-kpi">
        <div class="lab-kpi-label">Требуют назначения</div>
        <div class="lab-kpi-value lab-num">{{ legacyCampaignCount }}</div>
      </div>
    </div>

    <StaffRetentionPanel v-if="!admin" @apply-draft="applyCampaignDraft" />

    <section aria-labelledby="create-campaign-title">
      <h2 id="create-campaign-title">Новая кампания</h2>
      <p>{{ admin ? 'Область новой кампании — весь клуб.' : 'Область новой кампании — ваши назначенные клиенты.' }}</p>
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
          <span class="status-badge lab-badge" :class="campaignBadgeClass(campaign)">
            {{ campaign.status === 'active' ? 'Активна' : 'Приостановлена' }}
          </span>
        </div>
        <p v-if="campaign.scope"><strong>Область:</strong> {{ scopeLabels[campaign.scope] }}</p>
        <p v-if="campaign.owner_id"><strong>Владелец:</strong> {{ owners.find(owner => owner.id === campaign.owner_id)?.username ?? campaign.owner_id }}</p>
        <p v-if="campaign.pause_reason" role="status" class="legacy-warning">{{ campaign.pause_reason === 'LEGACY_SCOPE_UNASSIGNED' ? 'Требуется назначить владельца и область кампании' : campaign.pause_reason }}</p>
        <p><strong>Порог:</strong> <span class="lab-num">{{ campaign.absence_days_threshold }} дн.</span> · <strong>Каналы:</strong> {{ formatChannels(campaign.channels) }}</p>
        <p><strong>Заголовок:</strong> {{ campaign.subject_template }}</p>
        <p>{{ campaign.body_template }}</p>
        <p v-if="campaign.action_path"><strong>Действие:</strong> <code>{{ campaign.action_path }}</code></p>

        <form v-if="admin && campaign.scope === 'legacy'" class="form-panel" @submit.prevent="assignLegacy(campaign)">
          <label>Владелец прежней кампании
            <select v-model="legacyOwner[campaign.id]" required>
              <option value="" disabled>Выберите владельца</option>
              <option v-for="owner in owners" :key="owner.id" :value="owner.id">{{ owner.username }} — {{ owner.role === 'admin' ? 'весь клуб' : 'назначенные клиенты' }}</option>
            </select>
          </label>
          <button type="submit" :disabled="!legacyOwner[campaign.id] || !!togglingId">Назначить область</button>
        </form>
        <div v-if="campaign.scope !== 'legacy'" class="form-actions">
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
          <div v-else class="lab-table-wrap">
            <table class="audience-table">
              <thead>
                <tr>
                  <th>Клиент</th>
                  <th>Дней без визита</th>
                  <th>Статус</th>
                  <th>Причины</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="candidate in audienceByCampaign[campaign.id]" :key="candidate.client_id">
                  <td><strong>{{ candidate.client_id }}</strong></td>
                  <td class="lab-num">{{ candidate.days_absent }}</td>
                  <td>
                    <div class="candidate-badges">
                      <span
                        class="status-badge lab-badge"
                        :class="candidate.eligible ? 'lab-badge--accent status-badge--active' : 'status-badge--paused'"
                      >
                        {{ candidate.eligible ? 'Подходит под порог' : ((candidate.reason_codes ?? []).includes('BELOW_THRESHOLD') ? 'Порог не достигнут' : 'Не отправляется') }}
                      </span>
                      <span v-if="candidate.early_signal" class="status-badge lab-badge lab-badge--warn status-badge--early">
                        Ранний OWL-сигнал
                      </span>
                    </div>
                  </td>
                  <td class="candidate-reasons">
                    {{ (candidate.reason_codes ?? []).map((code) => reasonLabels[code] ?? code).join(' · ') }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </article>
    </section>

    <nav class="staff-links" aria-label="Разделы сотрудника">
      <RouterLink :to="admin ? '/admin/deliveries' : '/staff/engagement/deliveries'">История отправок</RouterLink>
      <RouterLink v-if="admin" to="/admin/accounts">Учётные записи</RouterLink>
      <RouterLink v-if="!admin" to="/staff/training/visits">Подтверждённые посещения</RouterLink>
      <RouterLink v-if="!admin" to="/staff/training/reviews">Проверка планов</RouterLink>
    </nav>
  </main>
</template>

<style scoped>
.staff-campaigns { width: min(100% - 2rem, 72rem); display: grid; grid-template-columns: minmax(0, 1fr); min-width: 0; gap: 1.5rem; }
.eyebrow { margin: 0 0 .35rem; color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
h1 { margin: 0; font-size: clamp(1.75rem, 4vw, 2.5rem); }
h2 { margin: 0 0 .75rem; font-size: 1.3rem; }
.intro { margin: .5rem 0 0; color: var(--text-muted); }
.error-panel { border-color: var(--danger); }
.error-panel p { margin: 0; }
.campaigns-section { display: grid; grid-template-columns: minmax(0, 1fr); min-width: 0; gap: 1rem; }
.campaign-card p, .campaign-card h3 { margin: 0; overflow-wrap: anywhere; }
.campaign-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .75rem; }
.status-badge--paused { color: var(--text-muted); }
.legacy-warning { padding: .6rem .85rem; border: 1px solid var(--warning); border-radius: var(--radius); background: var(--warning-soft); color: var(--warning); font-size: .9rem; }
.empty-state, .empty-audience { margin: 0; color: var(--text-muted); }
.audience-box { padding-top: .85rem; border-top: 1px solid var(--border); }
.audience-table { min-width: 36rem; }
.candidate-badges { display: flex; flex-wrap: wrap; gap: .35rem; }
.candidate-reasons { color: var(--text-muted); font-size: .85rem; }
.staff-links { display: flex; flex-wrap: wrap; gap: 1rem; padding-top: .5rem; border-top: 1px solid var(--border); }
textarea { font: inherit; padding: .55rem .75rem; border: 1px solid var(--field-border); border-radius: var(--radius); background: var(--surface-elevated); color: var(--text-primary); }
</style>
