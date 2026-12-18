<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, questionnairePath } from './api/client.js'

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
    if (failure.status === 401) sessionStorage.removeItem('sportclubai.role')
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
    <p class="eyebrow">ИИ-тренер / кабинет</p>
    <h1>Вход в кабинет</h1>
    <p class="auth-intro">Продолжите работу над своей программой тренировок.</p>
    <form class="form-panel auth-panel" @submit.prevent="login">
      <label>Логин <input v-model="username" autocomplete="username" required /></label>
      <label>Пароль <input v-model="password" type="password" autocomplete="current-password" required /></label>
      <p v-if="error" role="alert">{{ error }}</p>
      <button type="submit" :disabled="pending">Войти</button>
    </form>
  </main>
</template>

<style scoped>
.auth-page { max-width: 30rem; min-height: 100vh; display: flex; flex-direction: column; justify-content: center; }
.eyebrow { margin-bottom: .35rem; color: var(--accent); font-size: .78rem; font-weight: 700; letter-spacing: .13em; text-transform: uppercase; }
h1 { margin: 0; font-size: clamp(2rem, 7vw, 3rem); }
.auth-intro { margin: .75rem 0 1.5rem; color: var(--text-muted); }
.auth-panel { padding: clamp(1.25rem, 5vw, 2rem); }
.auth-panel button { margin-top: .5rem; }
.auth-panel [role='alert'] { margin: 0; padding: .75rem 1rem; border: 1px solid #9c554d; border-radius: .65rem; background: #3b2322; }
</style>
