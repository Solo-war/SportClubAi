<script setup>
import { ref } from 'vue'

// Учебные данные сценария S01.
const options = [
  { minutes: 25, exercise: 'Учебная позиция A' },
  { minutes: 35, exercise: 'Учебная позиция B' },
]

const selectedMinutes = ref(null)
</script>

<template>
  <main class="plan-options" lang="ru" aria-labelledby="plan-options-title">
    <div class="plan-content">
      <h1 id="plan-options-title">Варианты плана</h1>
      <p class="plan-intro">Сравните учебные варианты по длительности одного занятия.</p>

      <div class="plan-grid">
        <article
          v-for="option in options"
          :key="option.minutes"
          class="plan-card"
          :class="{ 'plan-card--selected': selectedMinutes === option.minutes }"
        >
          <h2>{{ option.minutes }} минут</h2>
          <p>{{ option.exercise }}</p>
          <button
            type="button"
            :aria-label="`Выбрать вариант на ${option.minutes} минут`"
            :aria-pressed="selectedMinutes === option.minutes"
            @click="selectedMinutes = option.minutes"
          >
            Выбрать
          </button>
        </article>
      </div>

      <p class="plan-status" role="status">
        <template v-if="selectedMinutes !== null">
          Выбран вариант на {{ selectedMinutes }} минут
        </template>
      </p>
    </div>
  </main>
</template>

<style scoped>
.plan-options {
  box-sizing: border-box;
  min-height: 100vh;
  padding: clamp(2.5rem, 8vw, 6rem) 1.25rem;
  background: #f3f5ef;
  color: #17241d;
  font-family: system-ui, sans-serif;
  line-height: 1.5;
}

.plan-content {
  max-width: 46rem;
  margin-inline: auto;
}

h1 {
  margin: 0;
  font-size: clamp(2rem, 6vw, 3.25rem);
  line-height: 1.1;
}

.plan-intro {
  margin: 0.75rem 0 2rem;
  color: #46564d;
}

.plan-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1rem;
}

.plan-card {
  padding: 1.5rem;
  border: 2px solid #d5dfd6;
  border-radius: 1rem;
  background: #fff;
}

.plan-card--selected {
  border-color: #1e6347;
  background: #e7f4eb;
}

h2 {
  margin: 0;
  font-size: 1.75rem;
}

.plan-card p {
  margin: 0.5rem 0 1.5rem;
}

button {
  min-height: 2.75rem;
  padding: 0.5rem 1rem;
  border: 1px solid #1e6347;
  border-radius: 0.5rem;
  background: #fff;
  color: #184d38;
  font: inherit;
  font-weight: 650;
  cursor: pointer;
}

button:hover,
button[aria-pressed='true'] {
  background: #1e6347;
  color: #fff;
}

button:focus-visible {
  outline: 2px solid #184d38;
  outline-offset: 3px;
}

.plan-status {
  min-height: 1.5em;
  margin: 1.25rem 0 0;
  color: #184d38;
  font-weight: 650;
}

@media (max-width: 36rem) {
  .plan-grid {
    grid-template-columns: 1fr;
  }
}
</style>
