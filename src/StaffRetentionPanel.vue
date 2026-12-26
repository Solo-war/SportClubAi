<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'

const emit = defineEmits(['apply-draft'])

const router = useRouter()
const clients = ref([])
const loading = ref(true)
const error = ref(null)
const search = ref('')
const appliedSearch = ref('')
const offset = ref(0)
const total = ref(0)
const hasMore = ref(false)
const pageSize = 50
let operation = 0

const priorInput = reactive({})
const priorSourceInput = reactive({})
const presetByClient = reactive({})
const evidenceRefByClient = reactive({})
const customPEGivenH = reactive({})
const customPEGivenNotH = reactive({})
const customSource = reactive({})
const riskPending = reactive({})
const riskError = reactive({})
const riskNotice = reactive({})

const weightProfile = reactive({})
const includeDemoChannels = reactive({})
const dssPending = reactive({})
const dssError = reactive({})
const dssResult = reactive({})

const channelLabels = {
  inbox: 'Кабинет',
  email: 'Email',
  push: 'Push',
}

const riskErrorLabels = {
  DUPLICATE_RISK_SIGNAL: 'Этот сигнал уже учтён в оценке риска',
  NO_CONFIRMED_VISIT: 'У клиента нет подтверждённых визитов для оценки риска',
}

const predictionStatus = {
  insufficient_history: 'Недостаточно истории',
  history_unavailable: 'История временно недоступна',
  model_unavailable: 'Модель недоступна',
}
const predictionDate = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' })
const probability = new Intl.NumberFormat('ru-RU', { style: 'percent', maximumFractionDigits: 1 })

const strategyLabels = {
  Strat_SoftReturnLightPlan: 'Щадящий возврат с лёгким планом',
  Strat_PersonalCheckIn: 'Персональная проверка тренера',
  Strat_MiniChallengeBonus: 'Мини-челлендж с бонусом',
  MassPromoPush: 'Массовая push-рассылка',
}

const excludedReasonLabels = {
  CHANNEL_UNAVAILABLE: 'Канал доставки недоступен',
  PARETO_DOMINATED: 'Уступает другим стратегиям по Парето',
}

const criterionLabels = {
  c1_effect: 'Эффект (C1)',
  c2_profile_fit: 'Профиль (C2)',
  c3_cost_efficiency: 'Экономичность (C3)',
  c4_low_annoyance: 'Деликатность (C4)',
}

function initClientControls(client) {
  const id = client.client_id
  if (priorInput[id] === undefined) {
    priorInput[id] = client.risk_score ?? 0.5
  }
  if (priorSourceInput[id] === undefined) {
    priorSourceInput[id] = 'manual_prior'
  }
  if (presetByClient[id] === undefined) {
    presetByClient[id] = 'return_visit_confirmed'
  }
  if (evidenceRefByClient[id] === undefined) {
    evidenceRefByClient[id] = ''
  }
  if (customPEGivenH[id] === undefined) {
    customPEGivenH[id] = 0.65
  }
  if (customPEGivenNotH[id] === undefined) {
    customPEGivenNotH[id] = 0.2
  }
  if (customSource[id] === undefined) {
    customSource[id] = ''
  }
  if (weightProfile[id] === undefined) {
    weightProfile[id] = 'balanced'
  }
  if (includeDemoChannels[id] === undefined) {
    includeDemoChannels[id] = false
  }
}

const activeClientsCount = computed(
  () => clients.value.filter((c) => c.visit_status !== 'no_visits_yet' && c.current_status !== null && c.current_status !== 'sleeping').length,
)
const sleepingClientsCount = computed(
  () => clients.value.filter((c) => c.current_status === 'sleeping').length,
)
const earlySignalCount = computed(
  () => clients.value.filter((c) => Boolean(c.early_signal)).length,
)

function statusMeta(client) {
  if (client.visit_status === 'no_visits_yet' || client.current_status === null) {
    return { label: 'Нет подтверждённых визитов', cls: 'status-badge--paused' }
  }
  if (client.is_returning) {
    return { label: 'Вернулся после перерыва', cls: 'lab-badge--accent status-badge--returning' }
  }
  if (client.current_status === 'sleeping') {
    return { label: 'Спящий', cls: 'lab-badge--warn status-badge--sleeping' }
  }
  return { label: 'Активен', cls: 'lab-badge--accent status-badge--active' }
}

function formatScore(value) {
  return value === null || value === undefined ? 'Не задан' : Number(value).toFixed(4)
}

function formatChannels(channels) {
  return (channels ?? []).map((ch) => channelLabels[ch] ?? ch).join(', ') || '—'
}

function strategyTitle(strategyId, label) {
  return label ?? strategyLabels[strategyId] ?? strategyId
}

function tradeOffSummary(topTwo) {
  if (topTwo.length < 2) return ''
  const [first, second] = topTwo
  const firstEff = first.contributions?.c1_effect ?? 0
  const secondEff = second.contributions?.c1_effect ?? 0
  const firstCost = first.contributions?.c3_cost_efficiency ?? 0
  const secondCost = second.contributions?.c3_cost_efficiency ?? 0
  if (firstEff >= secondEff && firstCost < secondCost) {
    return 'Компромисс: лидер сильнее по удержанию (C1), но уступает второй стратегии по экономичности (C3).'
  }
  if (secondEff > firstEff) {
    return 'Компромисс: вторая стратегия сильнее по удержанию (C1), лидер выигрывает за счёт профиля и экономичности.'
  }
  return 'Оценки двух верхних стратегий различаются менее чем на 0.0100 — выберите вариант с учётом контекста клиента.'
}

async function handleUnauthorized(failure) {
  if (failure.status === 401) {
    sessionStorage.removeItem('sportclubai.role')
    await router.replace('/app/login')
    return true
  }
  return false
}

async function loadClients() {
  const current = ++operation
  loading.value = true
  error.value = null
  try {
    const query = new URLSearchParams({ limit: String(pageSize), offset: String(offset.value), q: appliedSearch.value })
    const data = await api('/staff/engagement/clients' + (offset.value || appliedSearch.value ? `?${query}` : ''))
    if (current !== operation) return
    const items = Array.isArray(data) ? data : (data.items ?? [])
    items.forEach(initClientControls)
    clients.value = items
    total.value = data.total ?? items.length
    hasMore.value = Boolean(data.has_more)
  } catch (failure) {
    if (current !== operation) return
    clients.value = []
    if (!(await handleUnauthorized(failure))) {
      error.value = failure
    }
  } finally {
    if (current === operation) loading.value = false
  }
}

function findClients() {
  appliedSearch.value = search.value.trim()
  offset.value = 0
  void loadClients()
}

function changePage(delta) {
  offset.value = Math.max(0, offset.value + delta * pageSize)
  void loadClients()
}

function mergeUpdatedRisk(clientId, data) {
  const payload = data?.summary ?? data
  if (payload && payload.risk_score !== undefined) {
    clients.value = clients.value.map((item) =>
      item.client_id === clientId
        ? {
            ...item,
            risk_score: payload.risk_score,
            risk_source: payload.risk_source ?? item.risk_source,
            risk_model_version: payload.risk_model_version ?? item.risk_model_version,
            risk_updated_at: payload.risk_updated_at ?? item.risk_updated_at,
            early_signal:
              typeof payload.early_signal === 'boolean'
                ? payload.early_signal
                : (item.days_absent ?? 0) >= 7 && Number(payload.risk_score) >= 0.5,
          }
        : item,
    )
    priorInput[clientId] = payload.risk_score
    return true
  }
  return false
}

async function submitSetPrior(client) {
  const id = client.client_id
  if (riskPending[id]) return
  riskPending[id] = true
  riskError[id] = null
  riskNotice[id] = ''
  try {
    const data = await api(`/staff/engagement/clients/${encodeURIComponent(id)}/risk`, {
      method: 'POST',
      body: {
        operation: 'set_prior',
        prior: Number(priorInput[id]),
        risk_source: (priorSourceInput[id] || 'manual_prior').trim(),
      },
    })
    if (!mergeUpdatedRisk(id, data)) {
      await loadClients()
    }
    riskNotice[id] = 'Базовая оценка риска сохранена'
  } catch (failure) {
    if (!(await handleUnauthorized(failure))) {
      riskError[id] = riskErrorLabels[failure.code] ?? failure.message
    }
  } finally {
    riskPending[id] = false
  }
}

async function submitBayesianUpdate(client) {
  const id = client.client_id
  if (riskPending[id]) return
  riskPending[id] = true
  riskError[id] = null
  riskNotice[id] = ''
  try {
    const preset = presetByClient[id] ?? 'return_visit_confirmed'
    const body = {
      operation: 'bayesian_update',
      preset,
    }
    const refText = (evidenceRefByClient[id] ?? '').trim()
    if (refText) {
      body.evidence_ref = refText
    }
    if (preset === 'custom') {
      body.p_e_given_h = Number(customPEGivenH[id])
      body.p_e_given_not_h = Number(customPEGivenNotH[id])
      body.evidence_source = (customSource[id] ?? '').trim()
    }
    const data = await api(`/staff/engagement/clients/${encodeURIComponent(id)}/risk`, {
      method: 'POST',
      body,
    })
    if (!mergeUpdatedRisk(id, data)) {
      await loadClients()
    }
    riskNotice[id] = 'Риск обновлён по теореме Байеса'
  } catch (failure) {
    if (!(await handleUnauthorized(failure))) {
      riskError[id] = riskErrorLabels[failure.code] ?? failure.message
    }
  } finally {
    riskPending[id] = false
  }
}

async function recommendStrategy(client) {
  const id = client.client_id
  if (dssPending[id]) return
  dssPending[id] = true
  dssError[id] = null
  try {
    const data = await api(`/staff/engagement/clients/${encodeURIComponent(id)}/recommend-strategy`, {
      method: 'POST',
      body: {
        weight_profile: weightProfile[id] ?? 'balanced',
        include_unavailable_demo_channels: Boolean(includeDemoChannels[id]),
      },
    })
    dssResult[id] = data
  } catch (failure) {
    if (!(await handleUnauthorized(failure))) {
      dssError[id] = failure.message
    }
  } finally {
    dssPending[id] = false
  }
}

function onWeightProfileChange(client) {
  if (dssResult[client.client_id]) {
    void recommendStrategy(client)
  }
}

function applyDraft(draft) {
  if (!draft) return
  emit('apply-draft', draft)
}

onMounted(() => {
  void loadClients()
})

onBeforeUnmount(() => {
  operation += 1
})
</script>

<template>
  <section aria-labelledby="retention-dss-title" class="retention-section">
    <div class="section-head">
      <h2 id="retention-dss-title">Клиенты, оценка риска и СППР удержания</h2>
      <button type="button" :disabled="loading" @click="loadClients">Обновить список</button>
    </div>

    <form class="form-panel" @submit.prevent="findClients">
      <label>Поиск по клиентам <input v-model="search" maxlength="100" placeholder="Логин или идентификатор" /></label>
      <button type="submit" :disabled="loading">Найти</button>
    </form>
    <div v-if="!loading && !error" class="lab-kpi-grid" aria-label="Сводка по клиентам">
      <div class="lab-kpi">
        <div class="lab-kpi-label">Всего клиентов</div>
        <div class="lab-kpi-value lab-num">{{ total }}</div>
      </div>
      <div class="lab-kpi">
        <div class="lab-kpi-label">{{ offset || hasMore ? 'Активных на странице' : 'Активных' }}</div>
        <div class="lab-kpi-value lab-num">{{ activeClientsCount }}</div>
      </div>
      <div class="lab-kpi">
        <div class="lab-kpi-label">{{ offset || hasMore ? 'Спящих на странице' : 'Спящих' }}</div>
        <div class="lab-kpi-value lab-num">{{ sleepingClientsCount }}</div>
      </div>
      <div class="lab-kpi">
        <div class="lab-kpi-label">{{ offset || hasMore ? 'OWL-сигналов на странице' : 'Ранний OWL-сигнал' }}</div>
        <div class="lab-kpi-value lab-num">{{ earlySignalCount }}</div>
      </div>
    </div>

    <p v-if="loading" role="status">Загружаем статусы клиентов…</p>
    <div v-else-if="error" class="form-panel error-panel" role="alert">
      <p>{{ error.message }}</p>
      <div class="form-actions">
        <button type="button" @click="loadClients">Повторить</button>
      </div>
    </div>
    <p v-else-if="!clients.length" class="empty-state">{{ appliedSearch ? 'По запросу клиенты не найдены' : 'Назначенных клиентов пока нет' }}</p>
    <nav v-if="!loading && !error && (offset || hasMore)" class="form-actions pagination-bar" aria-label="Страницы клиентов">
      <button type="button" :disabled="offset === 0" @click="changePage(-1)">Предыдущая</button>
      <span class="lab-num pagination-info">{{ offset + 1 }}–{{ offset + clients.length }} из {{ total }}</span>
      <button type="button" :disabled="!hasMore" @click="changePage(1)">Следующая</button>
    </nav>

    <article v-for="client in (!loading && !error ? clients : [])" :key="client.client_id" class="form-panel client-card">
      <div class="client-head">
        <div>
          <h3>{{ client.username ?? client.client_id }}</h3>
          <p v-if="client.username" class="risk-meta">{{ client.client_id }}</p>
        </div>
        <div class="badge-group">
          <span v-if="client.data_origin === 'synthetic_v1'" class="status-badge lab-badge">Учебный клиент</span>
          <span class="status-badge lab-badge" :class="statusMeta(client).cls">
            {{ statusMeta(client).label }}
          </span>
          <span v-if="client.early_signal" class="status-badge lab-badge lab-badge--warn status-badge--early">
            Ранний OWL-сигнал
          </span>
        </div>
      </div>

      <div class="client-metrics">
        <p>
          <strong>Отсутствие:</strong>
          <span class="lab-num">{{ client.days_absent === null || client.days_absent === undefined ? 'Визитов ещё не было' : `${client.days_absent} дн.` }}</span>
        </p>
        <p>
          <strong>{{ client.ml_prediction ? 'Сохранённая оценка риска ухода' : 'Риск ухода' }}:</strong>
          <span v-if="client.ml_prediction && client.risk_score == null" class="risk-value">Оценка недоступна</span>
          <span v-else class="risk-value lab-num">{{ formatScore(client.risk_score) }}</span>
          <span v-if="client.risk_source" class="risk-meta"> ({{ client.risk_source }})</span>
          <time v-if="client.risk_updated_at" class="risk-meta lab-num" :datetime="client.risk_updated_at">
            · {{ predictionDate.format(new Date(client.risk_updated_at)) }}
          </time>
        </p>
        <p><strong>Каналы:</strong> {{ formatChannels(client.enabled_channels) }}</p>
      </div>

      <div v-if="client.ml_prediction" class="ml-prediction">
        <div class="client-head">
          <h4>Учебный прогноз ML</h4>
          <time class="risk-meta lab-num" :datetime="client.ml_prediction.risk.as_of">
            {{ predictionDate.format(new Date(client.ml_prediction.risk.as_of)) }}
          </time>
        </div>
        <div class="client-metrics">
          <strong v-if="client.ml_prediction.cluster.status === 'ready'" class="lab-badge lab-badge--accent">
            Группа {{ client.ml_prediction.cluster.value + 1 }}
          </strong>
          <p v-else>Группа · {{ predictionStatus[client.ml_prediction.cluster.status] }}</p>
          <p>
            Риск отсутствия визитов в ближайшие 30 дней ·
            <strong v-if="client.ml_prediction.risk.status === 'ready'" class="lab-num">
              {{ probability.format(client.ml_prediction.risk.value) }}
            </strong>
            <span v-else>{{ predictionStatus[client.ml_prediction.risk.status] }}</span>
          </p>
        </div>
        <p class="risk-meta">Модели обучены на синтетических данных.</p>
        <p v-for="kind in ['cluster', 'risk']" :key="kind" v-show="client.ml_prediction[kind].model_version" class="risk-meta">
          {{ kind === 'cluster' ? 'Группы' : 'Риск' }} · {{ client.ml_prediction[kind].model_version }}
          <span v-if="client.ml_prediction[kind].data_as_of" class="lab-num"> · данные до {{ predictionDate.format(new Date(client.ml_prediction[kind].data_as_of)) }}</span>
        </p>
      </div>

      <div class="client-subsection">
        <h4>Оценка риска</h4>
        <div class="risk-grid">
          <div class="risk-block">
            <label>
              Начальный риск (prior, 0.01–0.99)
              <input
                v-model.number="priorInput[client.client_id]"
                type="number"
                min="0.01"
                max="0.99"
                step="0.01"
                :disabled="!!riskPending[client.client_id]"
              />
            </label>
            <button
              type="button"
              :disabled="!!riskPending[client.client_id]"
              @click="submitSetPrior(client)"
            >
              Задать prior
            </button>
          </div>

          <div class="risk-block">
            <label>
              Сигнал обновления риска
              <select
                v-model="presetByClient[client.client_id]"
                :disabled="!!riskPending[client.client_id]"
              >
                <option value="return_visit_confirmed">Подтверждённый визит возврата</option>
                <option value="contraindication_complaint">Жалоба / ограничение</option>
                <option value="custom">Пользовательский сигнал</option>
              </select>
            </label>
            <label>
              {{ presetByClient[client.client_id] === 'return_visit_confirmed' ? 'Код события (необязательно для возврата)' : 'Код события (обязательно)' }}
              <input
                v-model="evidenceRefByClient[client.client_id]"
                type="text"
                placeholder="например, complaint-1"
                :disabled="!!riskPending[client.client_id]"
              />
            </label>
            <template v-if="presetByClient[client.client_id] === 'custom'">
              <label>
                P(E|H)
                <input
                  v-model.number="customPEGivenH[client.client_id]"
                  type="number"
                  min="0"
                  max="1"
                  step="0.01"
                  :disabled="!!riskPending[client.client_id]"
                />
              </label>
              <label>
                P(E|¬H)
                <input
                  v-model.number="customPEGivenNotH[client.client_id]"
                  type="number"
                  min="0"
                  max="1"
                  step="0.01"
                  :disabled="!!riskPending[client.client_id]"
                />
              </label>
              <label>
                Источник сигнала
                <input
                  v-model="customSource[client.client_id]"
                  type="text"
                  :disabled="!!riskPending[client.client_id]"
                />
              </label>
            </template>
            <button
              type="button"
              :disabled="!!riskPending[client.client_id]"
              @click="submitBayesianUpdate(client)"
            >
              Обновить риск (Байес)
            </button>
          </div>
        </div>
        <p v-if="riskNotice[client.client_id]" role="status">{{ riskNotice[client.client_id] }}</p>
        <p v-if="riskError[client.client_id]" role="alert">{{ riskError[client.client_id] }}</p>
      </div>

      <div class="client-subsection">
        <h4>СППР подбора стратегии</h4>
        <div class="dss-controls">
          <label>
            Профиль весов СППР
            <select
              v-model="weightProfile[client.client_id]"
              :disabled="!!dssPending[client.client_id]"
              @change="onWeightProfileChange(client)"
            >
              <option value="balanced">Базовый баланс</option>
              <option value="retention_priority">Приоритет удержания</option>
            </select>
          </label>
          <label class="checkbox-inline">
            <input
              v-model="includeDemoChannels[client.client_id]"
              type="checkbox"
              :disabled="!!dssPending[client.client_id]"
            />
            Показать демо-канал push для сравнения
          </label>
          <button
            type="button"
            :disabled="!!dssPending[client.client_id]"
            @click="recommendStrategy(client)"
          >
            Подобрать стратегию (СППР)
          </button>
        </div>

        <p v-if="dssPending[client.client_id]" role="status">Рассчитываем стратегии СППР…</p>
        <p v-if="dssError[client.client_id]" role="alert">{{ dssError[client.client_id] }}</p>

        <div v-if="dssResult[client.client_id]" class="dss-result">
          <p class="dss-leader">
            <strong>Рекомендуемая стратегия:</strong>
            {{ strategyTitle(dssResult[client.client_id].recommended_strategy) }}
            (<code>{{ dssResult[client.client_id].recommended_strategy }}</code>)
          </p>

          <div
            v-if="dssResult[client.client_id].close_call"
            class="close-call-banner"
            role="status"
          >
            <p>
              <strong>Близкая оценка стратегий (close call):</strong>
              <span v-if="dssResult[client.client_id].leader_changes_under_alt_weights">
                Лидер меняется при переключении профиля весов.
              </span>
            </p>
            <ul class="close-call-list">
              <li
                v-for="item in (dssResult[client.client_id].ranked ?? []).slice(0, 2)"
                :key="item.strategy_id"
              >
                <strong>{{ strategyTitle(item.strategy_id, item.title ?? item.label) }}</strong>
                (<code>{{ item.strategy_id }}</code>) —
                <span class="lab-num">{{ formatScore(item.score) }}</span>
              </li>
            </ul>
            <p class="tradeoff-note">{{ tradeOffSummary((dssResult[client.client_id].ranked ?? []).slice(0, 2)) }}</p>
          </div>

          <div v-if="(dssResult[client.client_id].ranked ?? []).length" class="lab-table-wrap">
            <table class="dss-table">
              <thead>
                <tr>
                  <th>Стратегия</th>
                  <th>Оценка</th>
                  <th>Статус</th>
                  <th>Вклад критериев</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in dssResult[client.client_id].ranked ?? []" :key="item.strategy_id">
                  <td>
                    <div class="strategy-cell">
                      <strong>{{ strategyTitle(item.strategy_id, item.title ?? item.label) }}</strong>
                      <code>{{ item.strategy_id }}</code>
                    </div>
                  </td>
                  <td><span class="score-pill lab-num">{{ formatScore(item.score) }}</span></td>
                  <td>
                    <span v-if="item.pareto !== false" class="status-badge lab-badge lab-badge--accent status-badge--active">
                      Парето-оптимальна
                    </span>
                  </td>
                  <td>
                    <p v-if="item.contributions" class="contributions-line">
                      <span
                        v-for="(val, key) in item.contributions"
                        :key="key"
                        class="contribution-chip lab-num"
                      >
                        {{ criterionLabels[key] ?? key }}: {{ Number(val).toFixed(4) }}
                      </span>
                    </p>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div v-if="(dssResult[client.client_id].excluded ?? []).length" class="dss-excluded">
            <p><strong>Исключённые альтернативы:</strong></p>
            <ul>
              <li v-for="item in dssResult[client.client_id].excluded" :key="item.strategy_id">
                <code>{{ item.strategy_id }}</code> —
                {{ excludedReasonLabels[item.reason_code] ?? item.reason_code }}
              </li>
            </ul>
          </div>

          <div v-if="dssResult[client.client_id].suggested_campaign_draft" class="form-actions">
            <button
              type="button"
              @click="applyDraft(dssResult[client.client_id].suggested_campaign_draft)"
            >
              Подставить в форму кампании
            </button>
          </div>
        </div>
      </div>
    </article>
  </section>
</template>

<style scoped>
.retention-section { display: grid; grid-template-columns: minmax(0, 1fr); min-width: 0; gap: 1rem; }
.section-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .75rem; }
.section-head h2 { margin: 0; font-size: 1.3rem; }
.error-panel { border-color: var(--danger); }
.error-panel p { margin: 0; }
.empty-state { margin: 0; color: var(--text-muted); }
.pagination-bar { align-items: center; }
.pagination-info { color: var(--text-muted); font-size: .88rem; }
.client-card { gap: 1rem; }
.client-card h3, .client-card h4, .client-card p { margin: 0; overflow-wrap: anywhere; }
.client-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .75rem; }
.badge-group { display: flex; flex-wrap: wrap; gap: .45rem; }
.status-badge--paused { color: var(--text-muted); }
.client-metrics { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem 1.5rem; }
.risk-meta { color: var(--text-muted); font-size: .88rem; }
.client-subsection { display: grid; grid-template-columns: minmax(0, 1fr); min-width: 0; gap: .75rem; padding-top: .85rem; border-top: 1px solid var(--border); }
.client-subsection h4 { font-size: .95rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: .04em; }
.risk-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr)); gap: 1rem; align-items: end; }
.risk-block { display: grid; gap: .5rem; align-content: start; }
.risk-block label, .dss-controls label { display: grid; gap: .35rem; font-size: .88rem; }
.dss-controls { display: flex; flex-wrap: wrap; align-items: end; gap: .75rem 1rem; }
.checkbox-inline { display: inline-flex !important; align-items: center; gap: .4rem; min-height: 2.6rem; }
.ml-prediction, .dss-result { display: grid; grid-template-columns: minmax(0, 1fr); min-width: 0; gap: .75rem; padding: .9rem 1rem; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface-elevated); }
.close-call-banner { display: grid; gap: .4rem; padding: .75rem 1rem; border: 1px solid var(--warning); border-left-width: 4px; border-radius: var(--radius); background: var(--warning-soft); color: var(--text-primary); }
.close-call-list { margin: 0; padding-left: 1.25rem; }
.tradeoff-note { font-size: .88rem; color: var(--text-muted); }
.dss-table { min-width: 38rem; }
.strategy-cell { display: grid; gap: .2rem; }
.strategy-cell code { font-size: .78rem; color: var(--text-muted); }
.score-pill { font-weight: 700; color: var(--accent); }
.contributions-line { display: flex; flex-wrap: wrap; gap: .3rem .65rem; font-size: .84rem; color: var(--text-muted); }
.dss-excluded { font-size: .88rem; color: var(--text-muted); }
.dss-excluded ul { margin: .25rem 0 0; padding-left: 1.25rem; }
</style>
