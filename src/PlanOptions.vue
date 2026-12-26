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
      <div class="plan-header-row">
        <p class="plan-eyebrow">План тренировок</p>
        <span class="lab-badge lab-badge--warn">Учебный макет</span>
      </div>
      <h1 id="plan-options-title">Варианты плана</h1>
      <p class="plan-intro">Учебный макет: сравните демонстрационные варианты по длительности одного занятия.</p>

      <div class="plan-grid">
        <article
          v-for="option in options"
          :key="option.minutes"
          class="plan-card"
          :class="{ 'plan-card--selected': selectedMinutes === option.minutes }"
        >
          <span class="plan-card-label">Продолжительность занятия</span>
          <h2 class="lab-num">{{ option.minutes }} минут</h2>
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
      <p class="plan-login-link"><RouterLink to="/app/login">Войти в кабинет</RouterLink></p>
    </div>
  </main>
</template>

<style scoped>
.plan-options {
  box-sizing: border-box;
  min-height: 100vh;
  padding: clamp(2rem, 6vw, 4.5rem) 1.25rem;
  background: var(--page-bg);
  color: var(--text-primary);
  line-height: 1.5;
}

.plan-content {
  max-width: 58rem;
  margin-inline: auto;
}

.plan-header-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.65rem;
  margin-bottom: 0.6rem;
}

.plan-eyebrow,
.plan-card-label {
  color: var(--accent);
  font-size: 0.75rem;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
.plan-eyebrow {
  margin: 0;
}

h1 {
  margin: 0;
  font-size: clamp(2rem, 5vw, 3rem);
  line-height: 1.1;
  letter-spacing: -0.03em;
}

.plan-intro {
  margin: 0.65rem 0 1.75rem;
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
  padding: clamp(1.25rem, 3vw, 1.75rem);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--surface);
  box-shadow: 0 0.75rem 2rem rgb(0 0 0 / 28%);
}

.plan-card--selected {
  border-color: var(--accent);
  background: var(--surface-elevated);
}

h2 {
  margin: 0.55rem 0 0;
  color: var(--text-primary);
  font-size: clamp(1.85rem, 3.5vw, 2.6rem);
  line-height: 1.1;
}

.plan-card p {
  margin: 0.65rem 0 1.4rem;
  color: var(--text-muted);
}

button {
  justify-self: start;
  min-height: 2.6rem;
  padding: 0.45rem 1.2rem;
  border: 1px solid var(--accent);
  border-radius: var(--radius);
  background: transparent;
  color: var(--accent);
  font: inherit;
  font-weight: 700;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease, border-color 140ms ease;
}

button:hover,
button[aria-pressed='true'] {
  background: var(--accent);
  color: var(--accent-contrast);
}

button:focus-visible {
  outline: 2px solid var(--focus-ring);
  outline-offset: 2px;
}

.plan-status {
  min-height: 1.5em;
  margin: 1.25rem 0 0;
  color: var(--success);
  font-weight: 600;
}

@media (max-width: 36rem) {
  .plan-grid {
    grid-template-columns: 1fr;
  }
  .plan-card {
    min-width: 0;
  }
  button {
    width: 100%;
    justify-self: stretch;
  }
}
</style>
