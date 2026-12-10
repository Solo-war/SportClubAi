<template>
  <main class="cabinet welcome-page">
    <section class="welcome-panel">
      <p class="eyebrow">Персональный тренировочный кабинет</p>
      <h1>ИИ-тренер</h1>
      <p class="welcome-copy">Ваш план начинается с целей, возможностей и удобного расписания.</p>
      <div class="welcome-actions">
        <RouterLink class="primary-link" to="/app/login">Войти в кабинет</RouterLink>
        <RouterLink to="/app">Открыть учебные варианты плана</RouterLink>
      </div>
    </section>
  </main>
</template>

<style scoped>
.welcome-page { min-height: 100vh; display: grid; align-items: center; }
.welcome-panel { padding: clamp(2rem, 7vw, 4.5rem); border: 1px solid var(--border); border-radius: 1.5rem; background: radial-gradient(circle at 85% 12%, #344328 0, transparent 38%), var(--surface); }
.eyebrow { color: var(--accent); font-size: .78rem; font-weight: 700; letter-spacing: .13em; text-transform: uppercase; }
h1 { margin: .4rem 0 1rem; font-size: clamp(2.7rem, 9vw, 5rem); }
.welcome-copy { max-width: 32rem; color: var(--text-muted); font-size: clamp(1.05rem, 2.5vw, 1.3rem); }
.welcome-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 1rem 1.5rem; margin-top: 2rem; }
.primary-link { display: inline-flex; min-height: 3rem; align-items: center; padding: .6rem 1.2rem; border-radius: .7rem; background: var(--accent); color: #18200f !important; font-weight: 700; text-decoration: none; }
.welcome-actions a:focus-visible { outline: 3px solid var(--focus-ring); outline-offset: 3px; }
</style>
