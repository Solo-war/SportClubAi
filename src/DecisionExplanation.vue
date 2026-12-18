<script setup>
defineProps({ explanation: Object })
const methods = {
  ml: 'Обученная модель ранжирования замен (ML)',
  fallback: 'Резервная сортировка по длительности и уровню',
  dss: 'Многокритериальный выбор (Парето, МАИ, взвешенная сумма)',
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
</script>

<template>
  <div v-if="explanation?.ranking_source || explanation?.decision" class="decision-explanation">
    <p v-if="explanation.ranking_source"><strong>Метод:</strong> {{ methods[explanation.ranking_source] ?? explanation.ranking_source }}</p>
    <p v-if="explanation.ml_model_version" class="metadata">Версия модели {{ explanation.ml_model_version }}</p>
    <p v-if="explanation.ml_data_source === 'synthetic_v1'" class="metadata">Обучение на синтетических данных<span v-if="explanation.ml_data_as_of"> · данные до {{ date.format(new Date(explanation.ml_data_as_of)) }}</span></p>
    <details v-if="explanation.decision">
      <summary>Критерии сравнения и веса</summary>
      <p v-if="explanation.decision.policy_version" class="metadata">Политика {{ explanation.decision.policy_version }}</p>
      <dl>
        <template v-for="(weight, criterion) in explanation.decision.weights" :key="criterion">
          <dt>{{ criteriaNames[criterion] ?? criterion }}</dt>
          <dd>Вес {{ percent.format(weight) }} · стоимость {{ number.format(explanation.decision.criteria[criterion]) }} · вклад {{ number.format(explanation.decision.contributions[criterion]) }}</dd>
        </template>
      </dl>
      <p>Оценка {{ number.format(explanation.decision.score) }} из 1 · при других весах {{ number.format(explanation.decision.alternate_score) }} из 1.</p>
      <p v-if="explanation.decision.leader_changes">При других весах меняется лидер.</p>
      <p v-else>При других весах лидер сохраняется.</p>
    </details>
  </div>
</template>

<style scoped>
.decision-explanation p { margin: .4rem 0; overflow-wrap: anywhere; }
.metadata { color: var(--text-muted); font-size: .9rem; }
summary { cursor: pointer; }
dl { margin: .75rem 0; }
dt { font-weight: 600; }
dd { margin: 0 0 .5rem; }
</style>
