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
const roleNames = { client: 'Клиент', staff: 'Тренер', admin: 'Администратор' }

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
  <main class="cabinet">
    <h1>Учётные записи клуба</h1>
    <p v-if="loading" role="status">Загрузка…</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <template v-if="authorized">
      <nav><RouterLink to="/admin/campaigns">Общеклубные кампании</RouterLink></nav>
      <h2>Создание учётной записи</h2>
      <form class="form-panel" @submit.prevent="createAccount">
        <label>Логин новой записи <input v-model="form.username" autocomplete="off" required maxlength="100" /></label>
        <label>Начальный пароль <input v-model="form.password" type="password" autocomplete="new-password" required maxlength="256" /></label>
        <label>Роль новой записи
          <select v-model="form.role"><option value="client">Клиент</option><option value="staff">Тренер</option></select>
        </label>
        <button :disabled="busy" type="submit">Создать учётную запись</button>
      </form>
      <h2>Клиенты и сотрудники</h2>
      <article v-for="account in accounts" :key="account.id" class="form-panel account-card">
        <h3>{{ account.username }}</h3>
        <p>{{ roleNames[account.role] }} · {{ account.disabled_at ? 'Заблокирован' : 'Активен' }}</p>
        <template v-if="account.role !== 'admin'">
          <button type="button" :disabled="busy" @click="setDisabled(account)">{{ account.disabled_at ? 'Разблокировать' : 'Заблокировать' }}</button>
          <form @submit.prevent="resetPassword(account)" class="account-actions">
            <label>Новый пароль <input v-model="newPasswords[account.id]" type="password" autocomplete="new-password" required maxlength="256" /></label>
            <button type="submit" :disabled="busy">Сменить пароль</button>
          </form>
        </template>
        <template v-if="account.role === 'staff'">
          <h4>Назначенные клиенты</h4>
          <p v-if="!account.client_ids.length">Назначений пока нет</p>
          <div v-for="clientId in account.client_ids" :key="clientId" class="assignment">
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
            <button type="submit" :disabled="busy || !selectedClient[account.id]">Назначить</button>
          </form>
        </template>
      </article>
    </template>
  </main>
</template>

<style scoped>
.account-card { margin-bottom: 1rem; }
.account-card h3, .account-card h4, .account-card p { margin: 0; }
.account-actions { display: grid; gap: .75rem; }
.assignment { display: flex; flex-wrap: wrap; align-items: center; gap: .75rem; justify-content: space-between; }
</style>
