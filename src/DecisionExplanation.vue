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

function formatNumber(value) {
  return typeof value === 'number' && Number.isFinite(value) ? number.format(value) : '—'
}

function formatDate(value) {
  if (!value) return ''
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? '' : date.format(parsed)
}
</script>

<template>
  <div v-if="explanation?.ranking_source || decision" class="decision-explanation">
    <p v-if="explanation.ranking_source">
      <strong>Метод:</strong> {{ methods[explanation.ranking_source] ?? explanation.ranking_source }}
    </p>
    <p v-if="explanation.ml_model_version" class="metadata">Версия модели {{ explanation.ml_model_version }}</p>
    <p v-if="explanation.ml_data_source === 'synthetic_v1'" class="metadata synthetic-origin">
      Обучение на синтетических данных<span v-if="formatDate(explanation.ml_data_as_of)"> · данные до {{ formatDate(explanation.ml_data_as_of) }}</span>
    </p>

    <template v-if="decision">
      <p v-if="isInformationalDecision" class="metadata">
        Справочные критерии: порядок вариантов задан методом ранжирования, расчёт не является медицинской рекомендацией.
      </p>
      <p
        v-if="typeof decision.pareto === 'boolean'"
        class="pareto-status"
        :class="decision.pareto ? 'pareto-optimal' : 'pareto-secondary'"
      >
        {{ decision.pareto ? 'Парето-оптимальный вариант' : 'Доминируемый по Парето запасной вариант' }}
      </p>
      <p v-if="decision.pareto_excluded_count > 0" class="metadata">
        Исключено доминируемых вариантов по Парето: {{ decision.pareto_excluded_count }}
      </p>
      <p v-if="decision.leader_changes" class="leader-change-notice">
        При альтернативных весах лидер меняется.
      </p>
      <details>
        <summary>Критерии сравнения и веса</summary>
        <p v-if="decision.policy_version" class="metadata">Политика {{ decision.policy_version }}</p>
        <dl v-if="weightEntries.length">
          <template v-for="[criterion, weight] in weightEntries" :key="criterion">
            <dt>{{ criteriaNames[criterion] ?? criterion }}</dt>
            <dd>
              Вес {{ percent.format(weight) }}<template v-if="decision.criteria?.[criterion] != null"> · стоимость {{ formatNumber(decision.criteria[criterion]) }}</template><template v-if="decision.contributions?.[criterion] != null"> · вклад {{ formatNumber(decision.contributions[criterion]) }}</template>
            </dd>
          </template>
        </dl>
        <p v-if="decision.score != null">
          Оценка {{ formatNumber(decision.score) }} из 1<template v-if="decision.alternate_score != null"> · при других весах {{ formatNumber(decision.alternate_score) }} из 1</template>.
        </p>
        <p v-if="decision.leader_changes === false" class="metadata">При альтернативных весах лидер сохраняется.</p>
      </details>
    </template>
  </div>
</template>

<style scoped>
.decision-explanation p { margin: .4rem 0; overflow-wrap: anywhere; }
.metadata { color: var(--text-muted); font-size: .9rem; }
.pareto-status { font-size: .9rem; font-weight: 600; }
.pareto-optimal { color: var(--accent); }
.pareto-secondary { color: var(--text-muted); }
.leader-change-notice { color: var(--accent); font-size: .92rem; font-weight: 600; }
summary { cursor: pointer; }
dl { margin: .75rem 0; }
dt { font-weight: 600; }
dd { margin: 0 0 .5rem; }
</style>
