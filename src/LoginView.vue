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

onMounted(async () => {
  try {
    await openCabinet()
  } catch (failure) {
    if (failure.status !== 401) error.value = failure.message
  } finally {
    pending.value = false
  }
})

async function login() {
  pending.value = true
  error.value = ''
  try {
    await api('/auth/login', { method: 'POST', body: { username: username.value, password: password.value } })
    await openCabinet()
  } catch (failure) {
    error.value = failure.message
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <main class="cabinet">
    <h1>Вход в кабинет</h1>
    <form class="form-panel" @submit.prevent="login">
      <label>Логин <input v-model="username" autocomplete="username" required /></label>
      <label>Пароль <input v-model="password" type="password" autocomplete="current-password" required /></label>
      <p v-if="error" role="alert">{{ error }}</p>
      <button type="submit" :disabled="pending">Войти</button>
    </form>
  </main>
</template>
