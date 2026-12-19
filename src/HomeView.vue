<template>
  <main class="cabinet welcome-page">
    <section class="welcome-panel">
      <p class="eyebrow">Персональный тренировочный кабинет</p>
      <h1>ИИ-тренер</h1>
      <p class="welcome-copy">Ваш план начинается с целей, возможностей и удобного расписания.</p>
      <div class="welcome-actions">
        <RouterLink class="lab-btn-primary primary-link" to="/app/login">Войти в кабинет</RouterLink>
        <RouterLink class="secondary-link" to="/app">Открыть учебные варианты плана</RouterLink>
      </div>
    </section>
  </main>
</template>

<style scoped>
.welcome-page {
  min-height: 100vh;
  display: grid;
  align-items: center;
}
.welcome-panel {
  padding: clamp(2rem, 6vw, 4rem);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: radial-gradient(circle at 85% 12%, var(--accent-soft) 0, transparent 42%), var(--surface);
  box-shadow: 0 1rem 2.5rem rgb(0 0 0 / 32%);
}
.eyebrow {
  margin: 0;
  color: var(--accent);
  font-size: 0.76rem;
  font-weight: 700;
  letter-spacing: 0.13em;
  text-transform: uppercase;
}
h1 {
  margin: 0.5rem 0 1rem;
  font-size: clamp(2.5rem, 8vw, 4.5rem);
  letter-spacing: -0.03em;
}
.welcome-copy {
  max-width: 34rem;
  margin: 0;
  color: var(--text-muted);
  font-size: clamp(1rem, 2.2vw, 1.2rem);
}
.welcome-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.9rem 1.4rem;
  margin-top: 2rem;
}
.primary-link {
  display: inline-flex;
  min-height: 2.85rem;
  align-items: center;
  justify-content: center;
  padding: 0.55rem 1.25rem;
  border: 1px solid var(--accent);
  border-radius: var(--radius);
  background: var(--accent);
  color: var(--accent-contrast) !important;
  font-weight: 700;
  text-decoration: none;
}
.primary-link:hover {
  background: var(--accent-hover);
  border-color: var(--accent-hover);
}
.secondary-link {
  color: var(--accent);
  font-weight: 500;
}
.welcome-actions a:focus-visible {
  outline: 2px solid var(--focus-ring);
  outline-offset: 2px;
}
</style>
