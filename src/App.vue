<script setup>
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from './api/client.js'

const route = useRoute()
const loggingOut = ref(false)
const logoutError = ref('')
const showLogout = computed(() => route.path !== '/app/login' &&
  /^(\/app\/|\/staff\/|\/admin\/)/.test(route.path) && Boolean(sessionStorage.getItem('sportclubai.role')))

async function logout() {
  loggingOut.value = true
  logoutError.value = ''
  try {
    await api('/auth/logout', { method: 'POST' })
    sessionStorage.removeItem('sportclubai.role')
    window.location.replace('/app/login')
  } catch (failure) {
    logoutError.value = failure.message
    loggingOut.value = false
  }
}
</script>

<template>
  <div v-if="showLogout" class="session-actions">
    <button type="button" :disabled="loggingOut" @click="logout">Выйти</button>
    <p v-if="logoutError" role="alert">{{ logoutError }}</p>
  </div>
  <RouterView />
</template>

<style>
:root {
  color-scheme: dark;
  --page-bg: #111410;
  --surface: #1a1e19;
  --surface-elevated: #222820;
  --text-primary: #f4f6f0;
  --text-muted: #a6b09f;
  --accent: #a7bd91;
  --field-border: #87917f;
  --border: #414a3d;
  --danger: #ff938a;
  --success: #a7bd91;
  --radius: 1rem;
  --focus-ring: #b7c9a7;
}

*,
*::before,
*::after {
  box-sizing: border-box;
}

body {
  margin: 0;
  min-width: 320px;
  min-height: 100vh;
  background: var(--page-bg);
  color: var(--text-primary);
  font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  line-height: 1.5;
}

.session-actions {
  width: min(100% - 2rem, 46rem);
  margin: 1rem auto 0;
  text-align: right;
}
.session-actions button { padding: .5rem 1rem; }
.session-actions [role='alert'] { color: var(--danger); }

.cabinet {
  width: min(100% - 2rem, 46rem);
  margin: 0 auto;
  padding: clamp(1.5rem, 6vw, 4rem) 0;
}

.cabinet a {
  color: var(--accent);
  text-underline-offset: 0.18em;
}

.cabinet h1 {
  line-height: 1.15;
  letter-spacing: -0.035em;
}

.form-panel {
  display: grid;
  gap: 1.125rem;
  padding: clamp(1rem, 4vw, 2rem);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--surface);
  box-shadow: 0 1.25rem 3rem rgb(0 0 0 / 18%);
}

.form-panel > label {
  display: grid;
  gap: 0.4rem;
  color: var(--text-primary);
}

.form-panel fieldset {
  min-width: 0;
  margin: 0;
  padding: 1rem;
  border: 1px solid var(--border);
  border-radius: 0.75rem;
}

.form-panel legend {
  padding: 0 0.35rem;
  color: var(--text-muted);
}

.form-panel fieldset label {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  margin: 0.25rem 0.75rem 0.25rem 0;
}

.cabinet input,
.cabinet select,
.cabinet button {
  font: inherit;
}

.cabinet input:not([type='checkbox'], [type='radio']),
.cabinet select,
.cabinet button {
  min-height: 2.75rem;
  padding: 0.4rem 0.75rem;
  border: 1px solid var(--field-border);
  border-radius: 0.65rem;
}

.cabinet input:not([type='checkbox'], [type='radio']),
.cabinet select {
  width: 100%;
  background: var(--surface-elevated);
  color: var(--text-primary);
}

.cabinet input[type='checkbox'],
.cabinet input[type='radio'] {
  accent-color: var(--accent);
}

.cabinet button {
  background: var(--surface-elevated);
  color: var(--text-primary);
  cursor: pointer;
  transition: background-color 140ms ease, border-color 140ms ease, transform 140ms ease;
}

.cabinet button {
  max-width: 100%;
}

.cabinet button[type='submit'] {
  border-color: var(--accent);
  background: var(--accent);
  color: #172019;
  font-weight: 700;
}

.cabinet button:hover:not(:disabled) {
  border-color: var(--accent);
}

.cabinet button[type='submit']:hover:not(:disabled) {
  background: #b8c9a8;
}

.cabinet button:disabled {
  opacity: 0.58;
  cursor: wait;
}

.cabinet :focus-visible {
  outline: 3px solid var(--focus-ring);
  outline-offset: 3px;
}

.form-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem;
}

.form-actions > * {
  max-width: 100%;
}

.cabinet [role='alert'] {
  color: var(--danger);
}

.cabinet [role='status'] {
  color: var(--success);
}

@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    scroll-behavior: auto !important;
    transition-duration: 0.01ms !important;
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
  }
}

@media (max-width: 480px) {
  .cabinet {
    width: min(100% - 1.25rem, 46rem);
    padding-block: 1.25rem;
  }

  .form-actions {
    align-items: stretch;
  }

  .form-actions button {
    flex: 1 1 100%;
  }
}
</style>
