<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, clearSessionState } from './api/client.js'

const route = useRoute()
const loggingOut = ref(false)
const logoutError = ref('')
const hydratedRole = ref('')
let hydrating = false

const inAppArea = computed(() =>
  route.path !== '/app/login' && /^(\/app\/|\/staff\/|\/admin\/)/.test(route.path)
)

const role = computed(() => {
  void route.path
  return sessionStorage.getItem('sportclubai.role') || hydratedRole.value || ''
})

const showNav = computed(() => inAppArea.value && Boolean(role.value))

watch(
  () => route.path,
  async () => {
    const stored = sessionStorage.getItem('sportclubai.role')
    if (stored) {
      hydratedRole.value = stored
      return
    }
    hydratedRole.value = ''
    if (!inAppArea.value || hydrating) return
    hydrating = true
    try {
      const session = await api('/auth/session')
      if (session?.role) {
        sessionStorage.setItem('sportclubai.role', session.role)
        hydratedRole.value = session.role
      }
    } catch {
      // Unauthenticated or mocked routes without /auth/session stay silent.
    } finally {
      hydrating = false
    }
  },
  { immediate: true },
)

const roleLabels = {
  client: 'Клиент',
  staff: 'Тренер',
  admin: 'Админ',
}

const navLinks = computed(() => {
  if (role.value === 'admin') {
    return [
      { to: '/admin/accounts', label: 'Аккаунты' },
      { to: '/admin/campaigns', label: 'Кампании клуба' },
      { to: '/admin/deliveries', label: 'Доставки' },
    ]
  }
  if (role.value === 'staff') {
    return [
      { to: '/staff/engagement/campaigns', label: 'Кампании' },
      { to: '/staff/training/reviews', label: 'Проверки' },
      { to: '/staff/training/visits', label: 'Посещения' },
      { to: '/staff/engagement/deliveries', label: 'Доставки' },
    ]
  }
  return [
    { to: '/app/plans/current', label: 'Мой план' },
    { to: '/app/workouts', label: 'Журнал' },
    { to: '/app/messages', label: 'Сообщения' },
    { to: '/app/profile', label: 'Профиль' },
  ]
})

const homeRoute = computed(() => {
  if (role.value === 'admin') return '/admin/accounts'
  if (role.value === 'staff') return '/staff/engagement/campaigns'
  return '/app/plans/current'
})

async function logout() {
  loggingOut.value = true
  logoutError.value = ''
  try {
    await api('/auth/logout', { method: 'POST' })
    clearSessionState()
    hydratedRole.value = ''
    window.location.replace('/app/login')
  } catch (failure) {
    logoutError.value = failure.message
    loggingOut.value = false
  }
}
</script>

<template>
  <header v-if="showNav" class="lab-nav">
    <div class="lab-nav-inner">
      <RouterLink :to="homeRoute" class="lab-brand">
        <span class="lab-brand-dot" aria-hidden="true"></span>
        <span>SportClubAI</span>
      </RouterLink>
      <nav class="lab-nav-links" aria-label="Основная навигация">
        <RouterLink
          v-for="item in navLinks"
          :key="item.to"
          :to="item.to"
          class="lab-nav-link"
        >
          {{ item.label }}
        </RouterLink>
      </nav>
      <div class="lab-nav-actions">
        <span v-if="roleLabels[role]" class="lab-role-pill">{{ roleLabels[role] }}</span>
        <button type="button" class="lab-logout-btn" :disabled="loggingOut" @click="logout">
          Выйти
        </button>
      </div>
    </div>
    <p v-if="logoutError" class="lab-logout-error" role="alert">{{ logoutError }}</p>
  </header>
  <RouterView />
</template>
