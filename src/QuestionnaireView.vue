<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, questionnairePath } from './api/client.js'
import { goals, levels, weekdays } from './profileLabels.js'

const router = useRouter()
const state = ref(null)
const options = ref(null)
const answers = ref({})
const pending = ref(false)
const error = ref(null)
const status = ref('')
const equipmentConfirmed = ref(false)
const goalOptions = computed(() => [...new Set(
  options.value?.supported_goal_frequency_pairs.map(({ goal_code }) => goal_code) ?? [],
)])
const frequencies = computed(() => options.value?.supported_goal_frequency_pairs
  .filter(({ goal_code }) => goal_code === answers.value.goal_code)
  .map(({ sessions_per_week }) => sessions_per_week) ?? [])
const fieldLabels = {
  goal_code: 'Цель',
  experience_level: 'Тренировочный опыт',
  sessions_per_week: 'Занятий в неделю',
  available_weekdays: 'Дни занятий',
  max_session_minutes: 'Максимум минут на занятие',
  preferred_session_minutes: 'Предпочтительная длительность',
  available_equipment_ids: 'Оборудование',
  limitations_status: 'Ограничения',
  limitation_iris: 'Список ограничений',
}
const fieldMessages = {
  REQUIRED_FOR_DECLARED: 'Укажите хотя бы одно ограничение',
  INVALID_SCHEDULE: 'Выберите достаточно дней для указанного числа занятий',
  ABOVE_MAXIMUM: 'Предпочтительная длительность не должна превышать максимум',
}

function fill(data) {
  state.value = data
  answers.value = {
    goal_code: null, experience_level: null, sessions_per_week: null,
    available_weekdays: [], max_session_minutes: null, preferred_session_minutes: null,
    available_equipment_ids: [], limitations_status: 'unknown', limitation_iris: [],
    ...data.answers,
  }
  answers.value.available_weekdays ??= []
  answers.value.available_equipment_ids ??= []
  answers.value.limitation_iris ??= []
  equipmentConfirmed.value = Array.isArray(data.answers?.available_equipment_ids)
    && data.answers.available_equipment_ids.length === 0
}

async function run(action) {
  pending.value = true
  error.value = null
  status.value = ''
  try {
    await action()
  } catch (failure) {
    if (failure.status === 401) await router.replace('/app/login')
    else error.value = failure
  } finally {
    pending.value = false
  }
}

function load() {
  return run(async () => {
    const [current, formOptions] = await Promise.all([
      api(questionnairePath), api('/plans/form-options'),
    ])
    fill(current)
    options.value = formOptions
  })
}

onMounted(load)

function save(mode) {
  return run(async () => {
    const data = { ...answers.value }
    for (const key of ['max_session_minutes', 'preferred_session_minutes']) {
      if (data[key] === '') data[key] = null
    }
    if (!equipmentConfirmed.value && !data.available_equipment_ids.length) {
      delete data.available_equipment_ids
    }
    if (data.limitations_status !== 'declared') data.limitation_iris = []
    const result = await api(questionnairePath, {
      method: 'PUT',
      body: { expected_revision_id: state.value.revision_id, save_as: mode, answers: data },
    })
    if (mode === 'complete') await router.push('/app/profile')
    else {
      fill(result)
      status.value = 'Черновик сохранён'
    }
  })
}

function discard() {
  return run(async () => {
    const result = await api(questionnairePath + '/discard-draft', {
      method: 'POST', body: { expected_revision_id: state.value.revision_id },
    })
    fill(result)
    if (result.profile) await router.push('/app/profile')
    else status.value = 'Черновик отменён'
  })
}
</script>

<template>
  <main class="cabinet questionnaire-page">
    <p class="eyebrow">Профиль тренировок</p>
    <h1>Анкета</h1>
    <p class="page-intro">Расскажите о своих целях и возможностях, чтобы подобрать подходящий план.</p>
    <p v-if="state?.status === 'draft'">Открыт черновик анкеты.</p>
    <p v-if="pending && !options" role="status">Загружаем анкету…</p>
    <div v-if="error" class="form-alert" role="alert">
      <p>{{ error.message }}</p>
      <ul v-if="error.fields?.length">
        <li v-for="{ field, code } in error.fields" :key="field + code">
          {{ fieldMessages[code] ?? `Проверьте поле «${fieldLabels[field] ?? field}»` }}
        </li>
      </ul>
      <button v-if="!options || error.code === 'QUESTIONNAIRE_REVISION_MISMATCH'" type="button" @click="load">
        {{ options ? 'Загрузить текущую анкету' : 'Повторить' }}
      </button>
    </div>

    <form v-if="options" class="form-panel" novalidate @submit.prevent="save('complete')">
      <section class="questionnaire-section">
      <h2>Цель и опыт</h2>
      <label>
        Цель
        <select v-model="answers.goal_code" @change="answers.sessions_per_week = null">
          <option :value="null" disabled>Выберите цель</option>
          <option v-for="goal in goalOptions" :key="goal" :value="goal">{{ goals[goal] ?? goal }}</option>
        </select>
      </label>
      <label>
        Тренировочный опыт
        <select v-model="answers.experience_level">
          <option :value="null" disabled>Выберите уровень</option>
          <option v-for="(label, value) in levels" :key="value" :value="value">{{ label }}</option>
        </select>
      </label>
      <label>
        Занятий в неделю
        <select v-model="answers.sessions_per_week" :disabled="!frequencies.length">
          <option :value="null" disabled>Выберите число занятий</option>
          <option v-for="count in frequencies" :key="count" :value="count">{{ count }}</option>
        </select>
      </label>
      </section>
      <section class="questionnaire-section">
      <h2>Расписание</h2>
      <fieldset>
        <legend>Доступные дни</legend>
        <label v-for="(day, index) in weekdays" :key="day">
          <input v-model="answers.available_weekdays" type="checkbox" :value="index + 1" /> {{ day }}
        </label>
      </fieldset>
      <label>Максимум минут на занятие <input v-model="answers.max_session_minutes" type="number" min="10" max="120" /></label>
      <label>Предпочтительная длительность, минут <input v-model="answers.preferred_session_minutes" type="number" min="10" max="120" /></label>
      </section>
      <section class="questionnaire-section">
      <h2>Условия тренировок</h2>
      <fieldset>
        <legend>Оборудование</legend>
        <label>
          <input v-model="equipmentConfirmed" type="checkbox" @change="answers.available_equipment_ids = []" />
          Оборудования нет
        </label>
        <label v-for="{ id, label } in options.equipment" :key="id">
          <input v-model="answers.available_equipment_ids" type="checkbox" :value="id" @change="equipmentConfirmed = false" />
          {{ label }}
        </label>
      </fieldset>
      <fieldset>
        <legend>Ограничения</legend>
        <label><input v-model="answers.limitations_status" type="radio" value="unknown" /> Требуется уточнение</label>
        <label><input v-model="answers.limitations_status" type="radio" value="none_confirmed" /> Известных ограничений нет</label>
        <label><input v-model="answers.limitations_status" type="radio" value="declared" /> Есть ограничения</label>
        <div v-if="answers.limitations_status === 'declared'">
          <label v-for="{ id, label } in options.limitations" :key="id">
            <input v-model="answers.limitation_iris" type="checkbox" :value="id" /> {{ label }}
          </label>
        </div>
      </fieldset>
      </section>
      <div class="form-actions">
        <button type="submit" :disabled="pending">Завершить анкету</button>
        <button type="button" :disabled="pending" @click="save('draft')">Сохранить черновик</button>
        <button v-if="state.status === 'draft'" type="button" :disabled="pending" @click="discard">Отменить черновик</button>
      </div>
      <p v-if="status" role="status">{{ status }}</p>
    </form>
    <p v-if="state?.profile"><RouterLink to="/app/profile">Посмотреть профиль</RouterLink></p>
  </main>
</template>

<style scoped>
.questionnaire-page { width: min(100% - 2rem, 52rem); }
.eyebrow { margin: 0 0 .35rem; color: var(--accent); font-size: .78rem; font-weight: 700; letter-spacing: .13em; text-transform: uppercase; }
h1 { margin: 0; font-size: clamp(2.2rem, 6vw, 3.4rem); }
.page-intro { max-width: 39rem; margin: .75rem 0 1.75rem; color: var(--text-muted); }
.questionnaire-section { display: grid; gap: 1rem; min-width: 0; padding-bottom: 1.5rem; border-bottom: 1px solid var(--border); }
.questionnaire-section:last-of-type { border-bottom: 0; padding-bottom: 0; }
.questionnaire-section h2 { margin: 0; color: var(--accent); font-size: 1.12rem; }
.questionnaire-section > label { display: grid; gap: .4rem; }
.questionnaire-section fieldset { display: flex; flex-wrap: wrap; gap: .5rem; }
.questionnaire-section legend { margin-bottom: .35rem; }
.questionnaire-section fieldset label { display: inline-flex; min-width: 0; min-height: 2.5rem; align-items: center; gap: .5rem; max-width: 100%; margin: 0; padding: .45rem .75rem; border: 1px solid var(--border); border-radius: .65rem; background: var(--surface-elevated); cursor: pointer; overflow-wrap: anywhere; }
.questionnaire-section fieldset label:has(input:checked) { border-color: var(--accent); background: var(--accent-soft); color: var(--text-primary); }
.questionnaire-section fieldset label:focus-within { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.questionnaire-section fieldset > div { display: flex; min-width: 0; flex-wrap: wrap; gap: .5rem; flex-basis: 100%; }
.form-alert { margin: 0 0 1rem; padding: 1rem 1.25rem; border: 1px solid var(--danger); border-radius: var(--radius); background: var(--danger-soft); }
.form-alert p { margin: 0; }
.form-alert ul { margin-bottom: 0; padding-left: 1.3rem; }
.form-alert button { margin-top: .75rem; }
.form-actions { padding-top: .25rem; }
@media (max-width: 480px) {
  .questionnaire-page { width: min(100% - 1.25rem, 52rem); }
  .questionnaire-section fieldset label { width: 100%; margin: 0; }
}
</style>
