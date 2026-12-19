<script setup>
import { computed } from 'vue'

const props = defineProps({ explanation: Object })

const methods = {
  ml: 'Обученная модель ранжирования замен (ML)',
  fallback: 'Резервная сортировка по длительности и уровню',
  dss: 'СППР (МАИ + Парето)',
}

const criteriaNames = {
  duration: 'Отклонение длительности',
  duration_distance: 'Отклонение длительности',
  level: 'Расстояние уровня',
  level_distance: 'Расстояние уровня',
}

const percent = new Intl.NumberFormat('ru-RU', { style: 'percent', maximumFractionDigits: 1 })
const number = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 3 })
const date = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium' })

const decision = computed(() => props.explanation?.decision ?? null)
const isInformationalDecision = computed(() => (
  Boolean(decision.value)
  && (props.explanation?.ranking_source === 'ml' || props.explanation?.ranking_source === 'fallback')
))
const weightEntries = computed(() => Object.entries(decision.value?.weights ?? {}))
const formattedDataAsOf = computed(() => formatDate(props.explanation?.ml_data_as_of))
const paretoLabel = computed(() => {
  if (typeof decision.value?.pareto !== 'boolean') return ''
  if (decision.value.pareto) return 'Парето-оптимальный вариант'
  return props.explanation?.ranking_source === 'dss'
    ? 'Доминируемый по Парето запасной вариант'
    : 'Справочно: вне границы Парето'
})

function formatNumber(value) {
  return typeof value === 'number' && Number.isFinite(value) ? number.format(value) : '—'
}

function formatPercent(value) {
  const numeric = Number(value)
  return value !== null && value !== '' && Number.isFinite(numeric) ? percent.format(numeric) : '—'
}

function barPercent(criterion, weight) {
  const raw = decision.value?.contributions?.[criterion] ?? weight
  const numeric = Number(raw)
  if (raw == null || raw === '' || !Number.isFinite(numeric)) return 0
  return Math.max(0, Math.min(100, Math.round(numeric * 100)))
}

function formatDate(value) {
  if (!value) return ''
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? '' : date.format(parsed)
}
</script>

<template>
  <div v-if="explanation?.ranking_source || decision" class="decision-explanation">
    <p v-if="explanation.ranking_source" class="method-line">
      <strong>Метод:</strong> {{ methods[explanation.ranking_source] ?? explanation.ranking_source }}
    </p>
    <p v-if="explanation.ml_model_version" class="metadata lab-num">Версия модели {{ explanation.ml_model_version }}</p>
    <p v-if="explanation.ml_data_source === 'synthetic_v1'" class="badge-row">
      <span class="lab-badge lab-badge--warn synthetic-origin">
        Обучение на синтетических данных<span v-if="formattedDataAsOf"> · данные до {{ formattedDataAsOf }}</span>
      </span>
    </p>

    <template v-if="decision">
      <p v-if="isInformationalDecision" class="metadata">
        Справочные критерии: порядок вариантов задан методом ранжирования, расчёт не является медицинской рекомендацией.
      </p>
      <p v-if="typeof decision.pareto === 'boolean'" class="badge-row">
        <span
          class="lab-badge pareto-status"
          :class="decision.pareto ? 'lab-badge--accent pareto-optimal' : 'pareto-secondary'"
        >
          {{ paretoLabel }}
        </span>
      </p>
      <p v-if="decision.pareto_excluded_count > 0" class="metadata lab-num">
        Исключено доминируемых вариантов по Парето: {{ decision.pareto_excluded_count }}
      </p>
      <p v-if="decision.leader_changes" class="badge-row">
        <span class="lab-badge lab-badge--warn leader-change-notice">
          При альтернативных весах лидер меняется.
        </span>
      </p>
      <details class="criteria-details">
        <summary>Критерии сравнения и веса</summary>
        <p v-if="decision.policy_version" class="metadata lab-num">Политика {{ decision.policy_version }}</p>
        <dl v-if="weightEntries.length" class="criteria-list">
          <div v-for="[criterion, weight] in weightEntries" :key="criterion" class="criterion-item">
            <dt class="criterion-header">
              <span>{{ criteriaNames[criterion] ?? criterion }}</span>
              <span class="criterion-weight lab-num">Вес {{ formatPercent(weight) }}</span>
            </dt>
            <dd class="criterion-body">
              <div class="lab-progress" aria-hidden="true">
                <div class="lab-progress-bar" :style="{ width: `${barPercent(criterion, weight)}%` }" />
              </div>
              <span class="criterion-metrics lab-num">
                <template v-if="decision.criteria?.[criterion] != null">стоимость {{ formatNumber(decision.criteria[criterion]) }}</template><template v-if="decision.criteria?.[criterion] != null && decision.contributions?.[criterion] != null"> · </template><template v-if="decision.contributions?.[criterion] != null">вклад {{ formatNumber(decision.contributions[criterion]) }}</template>
              </span>
            </dd>
          </div>
        </dl>
        <p v-if="decision.score != null" class="score-line lab-num">
          Оценка {{ formatNumber(decision.score) }} из 1<template v-if="decision.alternate_score != null"> · при других весах {{ formatNumber(decision.alternate_score) }} из 1</template>.
        </p>
        <p v-if="decision.leader_changes === false" class="metadata">При альтернативных весах лидер сохраняется.</p>
      </details>
    </template>
  </div>
</template>

<style scoped>
.decision-explanation {
  display: grid;
  gap: 0.45rem;
  padding: 0.85rem 1rem;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--surface-elevated);
}
.decision-explanation p {
  margin: 0;
  overflow-wrap: anywhere;
}
.method-line {
  font-size: 0.92rem;
}
.badge-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
}
.decision-explanation .lab-badge {
  white-space: normal;
  max-width: 100%;
  line-height: 1.35;
}
.metadata {
  color: var(--text-muted);
  font-size: 0.85rem;
}
.synthetic-origin {
  font-variant-numeric: tabular-nums;
  opacity: 0.92;
}
.pareto-status {
  font-size: 0.78rem;
  font-weight: 600;
}
.pareto-optimal {
  color: var(--accent);
}
.pareto-secondary {
  color: var(--text-muted);
}
.leader-change-notice {
  font-size: 0.78rem;
  font-weight: 600;
}
.criteria-details {
  margin-top: 0.2rem;
  padding-top: 0.55rem;
  border-top: 1px solid var(--border);
}
summary {
  cursor: pointer;
  font-size: 0.88rem;
  font-weight: 600;
  color: var(--text-primary);
}
.criteria-list {
  display: grid;
  gap: 0.7rem;
  margin: 0.75rem 0;
}
.criterion-item {
  display: grid;
  gap: 0.35rem;
}
.criterion-header {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.25rem 0.75rem;
  font-size: 0.86rem;
  font-weight: 600;
}
.criterion-weight {
  color: var(--accent);
  font-size: 0.82rem;
  font-weight: 600;
}
.criterion-body {
  display: grid;
  gap: 0.3rem;
  margin: 0;
}
.criterion-metrics {
  color: var(--text-muted);
  font-size: 0.8rem;
}
.score-line {
  font-size: 0.88rem;
  font-weight: 600;
}
</style>
