<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client.js'

const router = useRouter()
const accounts = ref([])
const authorized = ref(false)
const loading = ref(true)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const form = reactive({ username: '', password: '', role: 'client' })
const selectedClient = reactive({})
const newPasswords = reactive({})
const clients = computed(() => accounts.value.filter(account => account.role === 'client'))
const staffCount = computed(() => accounts.value.filter(account => account.role === 'staff').length)
const disabledCount = computed(() => accounts.value.filter(account => Boolean(account.disabled_at)).length)
const roleNames = { client: 'Клиент', staff: 'Тренер', admin: 'Администратор' }

function rolePillClass(role) {
  if (role === 'admin') return 'lab-badge--accent role-pill--admin'
  if (role === 'staff') return 'lab-badge--warn role-pill--staff'
  return 'role-pill--client'
}

async function load() {
  accounts.value = (await api('/admin/accounts')).items
  authorized.value = true
}

async function handleError(failure) {
  if (failure.status === 401 || failure.status === 403) {
    accounts.value = []
    authorized.value = false
    if (failure.status === 401) {
      sessionStorage.removeItem('sportclubai.role')
      await router.replace('/app/login')
      return
    }
  }
  error.value = failure.message
}

onMounted(async () => {
  try { await load() }
  catch (failure) { await handleError(failure) }
  finally { loading.value = false }
})

async function change(path, method, body, message, done) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await api(path, { method, body })
    done?.()
    await load()
    notice.value = message
  } catch (failure) { await handleError(failure) }
  finally { busy.value = false }
}

function createAccount() {
  return change('/admin/accounts', 'POST', { ...form }, 'Учётная запись создана', () => {
    form.username = ''
    form.password = ''
  })
}
function setDisabled(account) {
  return change(`/admin/accounts/${account.id}`, 'PATCH', { disabled: !account.disabled_at }, 'Статус обновлён')
}
function resetPassword(account) {
  return change(`/admin/accounts/${account.id}`, 'PATCH', { password: newPasswords[account.id] }, 'Пароль изменён, прежние сессии отозваны', () => {
    newPasswords[account.id] = ''
  })
}
function assignment(staff, clientId, method) {
  return change(`/admin/staff/${staff.id}/clients/${clientId}`, method, undefined,
    method === 'PUT' ? 'Клиент назначен' : 'Назначение отозвано', () => { selectedClient[staff.id] = '' })
}
</script>

<template>
  <main class="cabinet admin-accounts">
    <header>
      <p class="eyebrow">ИИ-тренер / администратор</p>
      <h1>Учётные записи клуба</h1>
    </header>
    <p v-if="loading" role="status">Загрузка…</p>
    <div v-if="error" class="form-panel error-panel" role="alert"><p>{{ error }}</p></div>
    <p v-if="notice" role="status">{{ notice }}</p>
    <template v-if="authorized">
      <div class="lab-kpi-grid" aria-label="Сводка учётных записей">
        <div class="lab-kpi">
          <div class="lab-kpi-label">Всего записей</div>
          <div class="lab-kpi-value lab-num">{{ accounts.length }}</div>
        </div>
        <div class="lab-kpi">
          <div class="lab-kpi-label">Клиентов</div>
          <div class="lab-kpi-value lab-num">{{ clients.length }}</div>
        </div>
        <div class="lab-kpi">
          <div class="lab-kpi-label">Тренеров</div>
          <div class="lab-kpi-value lab-num">{{ staffCount }}</div>
        </div>
        <div class="lab-kpi">
          <div class="lab-kpi-label">Заблокировано</div>
          <div class="lab-kpi-value lab-num">{{ disabledCount }}</div>
        </div>
      </div>

      <nav class="admin-links"><RouterLink to="/admin/campaigns">Общеклубные кампании</RouterLink></nav>

      <section class="admin-section">
        <h2>Создание учётной записи</h2>
        <form class="form-panel" @submit.prevent="createAccount">
          <label>Логин новой записи <input v-model="form.username" autocomplete="off" required maxlength="100" /></label>
          <label>Начальный пароль <input v-model="form.password" type="password" autocomplete="new-password" required maxlength="256" /></label>
          <label>Роль новой записи
            <select v-model="form.role"><option value="client">Клиент</option><option value="staff">Тренер</option></select>
          </label>
          <div class="form-actions">
            <button :disabled="busy" type="submit">Создать учётную запись</button>
          </div>
        </form>
      </section>

      <section class="admin-section">
        <h2>Клиенты и сотрудники</h2>
        <article v-for="account in accounts" :key="account.id" class="form-panel account-card">
          <div class="account-head">
            <h3>{{ account.username }}</h3>
            <div class="account-badges">
              <span class="lab-badge" :class="rolePillClass(account.role)">{{ roleNames[account.role] }}</span>
              <span class="lab-badge" :class="account.disabled_at ? 'lab-badge--danger' : 'lab-badge--accent'">
                {{ account.disabled_at ? 'Заблокирован' : 'Активен' }}
              </span>
            </div>
          </div>
          <template v-if="account.role !== 'admin'">
            <div class="form-actions">
              <button type="button" :disabled="busy" @click="setDisabled(account)">{{ account.disabled_at ? 'Разблокировать' : 'Заблокировать' }}</button>
            </div>
            <form @submit.prevent="resetPassword(account)" class="account-actions">
              <label>Новый пароль <input v-model="newPasswords[account.id]" type="password" autocomplete="new-password" required maxlength="256" /></label>
              <div class="form-actions">
                <button type="submit" :disabled="busy">Сменить пароль</button>
              </div>
            </form>
          </template>
          <template v-if="account.role === 'staff'">
            <div class="assignments-block">
              <h4>Назначенные клиенты</h4>
              <p v-if="!account.client_ids.length" class="empty-state">Назначений пока нет</p>
              <div v-for="clientId in account.client_ids" :key="clientId" class="assignment lab-row">
                <span>{{ clients.find(client => client.id === clientId)?.username ?? clientId }}</span>
                <button type="button" :disabled="busy" @click="assignment(account, clientId, 'DELETE')">Отозвать {{ clients.find(client => client.id === clientId)?.username ?? clientId }}</button>
              </div>
              <form class="account-actions" @submit.prevent="assignment(account, selectedClient[account.id], 'PUT')">
                <label>Клиент для назначения
                  <select v-model="selectedClient[account.id]" required>
                    <option value="" disabled>Выберите клиента</option>
                    <option v-for="client in clients.filter(client => !account.client_ids.includes(client.id))" :key="client.id" :value="client.id">{{ client.username }}</option>
                  </select>
                </label>
                <div class="form-actions">
                  <button type="submit" :disabled="busy || !selectedClient[account.id]">Назначить</button>
                </div>
              </form>
            </div>
          </template>
        </article>
      </section>
    </template>
  </main>
</template>

<style scoped>
.admin-accounts { width: min(100% - 2rem, 64rem); display: grid; gap: 1.5rem; }
.eyebrow { margin: 0 0 .35rem; color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .14em; text-transform: uppercase; }
.error-panel { border-color: var(--danger); }
.error-panel p { margin: 0; }
.admin-links { display: flex; flex-wrap: wrap; gap: 1rem; }
.admin-section { display: grid; gap: 1rem; }
.admin-section h2 { margin: 0; }
.account-card h3, .account-card h4, .account-card p { margin: 0; overflow-wrap: anywhere; }
.account-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .75rem; }
.account-badges { display: flex; flex-wrap: wrap; gap: .45rem; }
.role-pill--client { color: var(--text-muted); }
.account-actions { display: grid; gap: .75rem; }
.account-actions label { display: grid; gap: .35rem; font-size: .88rem; }
.assignments-block { display: grid; gap: .75rem; padding-top: .85rem; border-top: 1px solid var(--border); }
.assignments-block h4 { font-size: .95rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: .04em; }
.empty-state { color: var(--text-muted); }
.assignment { display: flex; flex-wrap: wrap; align-items: center; gap: .75rem; justify-content: space-between; }
</style>
