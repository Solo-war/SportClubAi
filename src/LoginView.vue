<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, clearSessionState, questionnairePath } from './api/client.js'

const router = useRouter()
const username = ref('')
const password = ref('')
const pending = ref(true)
const error = ref('')

async function openCabinet() {
  const state = await api(questionnairePath)
  if (state.status !== 'completed') await router.replace('/app/questionnaire')
  else {
    const { current } = await api('/plans/current')
    await router.replace(current ? '/app/plans/current' : '/app/profile')
  }
}

async function openRole(session) {
  sessionStorage.setItem('sportclubai.role', session.role)
  if (session.role === 'staff') await router.replace('/staff/training/reviews')
  else if (session.role === 'admin') await router.replace('/admin/accounts')
  else await openCabinet()
}

onMounted(async () => {
  try {
    await openRole(await api('/auth/session'))
  } catch (failure) {
    if (failure.status === 401) clearSessionState()
    else error.value = failure.message
  } finally {
    pending.value = false
  }
})

async function login() {
  pending.value = true
  error.value = ''
  try {
    const session = await api('/auth/login', { method: 'POST', body: { username: username.value, password: password.value } })
    password.value = ''
    await openRole(session)
  } catch (failure) {
    error.value = failure.message
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <main class="cabinet auth-page">
    <section class="auth-card">
      <header class="auth-header">
        <p class="eyebrow">ИИ-тренер / кабинет</p>
        <h1>Вход в кабинет</h1>
        <p class="auth-intro">Продолжите работу над своей программой тренировок.</p>
      </header>
      <form class="form-panel auth-panel" @submit.prevent="login">
        <label>Логин <input v-model="username" autocomplete="username" required /></label>
        <label>Пароль <input v-model="password" type="password" autocomplete="current-password" required /></label>
        <p v-if="error" role="alert">{{ error }}</p>
        <button type="submit" class="lab-btn-primary" :disabled="pending">Войти</button>
      </form>
    </section>
  </main>
</template>

<style scoped>
.auth-page {
  max-width: 28rem;
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  justify-content: center;
}
.auth-card {
  display: grid;
  gap: 1.25rem;
}
.auth-header {
  display: grid;
  gap: 0.35rem;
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
  margin: 0;
  font-size: clamp(1.85rem, 6vw, 2.5rem);
}
.auth-intro {
  margin: 0.15rem 0 0;
  color: var(--text-muted);
}
.auth-panel {
  padding: clamp(1.25rem, 4vw, 1.75rem);
  border-radius: var(--radius-lg);
  background: var(--surface);
  border: 1px solid var(--border);
}
.auth-panel button {
  width: 100%;
  margin-top: 0.35rem;
}
.auth-panel [role='alert'] {
  margin: 0;
  padding: 0.75rem 1rem;
  border: 1px solid var(--danger);
  border-radius: var(--radius);
  background: var(--danger-soft);
  color: var(--danger);
  font-size: 0.88rem;
}
</style>
