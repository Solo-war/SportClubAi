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
      <p class="plan-eyebrow">План тренировок</p>
      <h1 id="plan-options-title">Варианты плана</h1>
      <p class="plan-intro">Сравните учебные варианты по длительности одного занятия.</p>

      <div class="plan-grid">
        <article
          v-for="option in options"
          :key="option.minutes"
          class="plan-card"
          :class="{ 'plan-card--selected': selectedMinutes === option.minutes }"
        >
          <span class="plan-card-label">Продолжительность занятия</span>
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
  background: var(--page-bg);
  color: var(--text-primary);
  line-height: 1.5;
}

.plan-content {
  max-width: 58rem;
  margin-inline: auto;
}

.plan-eyebrow, .plan-card-label { color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
.plan-eyebrow { margin: 0 0 .75rem; }

h1 {
  margin: 0;
  font-size: clamp(2rem, 6vw, 3.25rem);
  line-height: 1.1;
}

.plan-intro {
  margin: 0.75rem 0 2rem;
  color: var(--text-muted);
}

.plan-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1rem;
}

.plan-card {
  display: grid;
  align-content: start;
  padding: clamp(1.25rem, 3vw, 2rem);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--surface);
  box-shadow: 0 1.25rem 3rem rgb(0 0 0 / 18%);
}

.plan-card--selected {
  border-color: var(--accent);
  background: var(--surface-elevated);
}

h2 {
  margin: .65rem 0 0;
  color: var(--text-primary);
  font-size: clamp(2rem, 4vw, 3rem);
  line-height: 1.1;
}

.plan-card p {
  margin: 0.75rem 0 1.5rem;
  color: var(--text-muted);
}

button {
  justify-self: start;
  min-height: 2.75rem;
  padding: 0.5rem 1.25rem;
  border: 1px solid var(--accent);
  border-radius: .65rem;
  background: transparent;
  color: var(--accent);
  font: inherit;
  font-weight: 650;
  cursor: pointer;
}

button:hover,
button[aria-pressed='true'] {
  background: var(--accent);
  color: #18200f;
}

button:focus-visible {
  outline: 3px solid var(--focus-ring);
  outline-offset: 3px;
}

.plan-status {
  min-height: 1.5em;
  margin: 1.25rem 0 0;
  color: var(--success);
  font-weight: 650;
}

@media (max-width: 36rem) {
  .plan-grid {
    grid-template-columns: 1fr;
  }
  .plan-card { min-width: 0; }
  button { width: 100%; justify-self: stretch; }
}
</style>
