<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, questionnairePath } from './api/client.js'
import { goals, levels, weekdays } from './profileLabels.js'

const router = useRouter()
const state = ref(null)
const currentPlan = ref(null)
const error = ref('')
const pending = ref(false)
const references = ref(null)
const answers = computed(() => state.value?.profile?.answers)
const labels = computed(() => new Map(
  [...(references.value?.equipment ?? []), ...(references.value?.limitations ?? [])]
    .map(({ id, label }) => [id, label]),
))

function names(ids) {
  return ids.map((id) => labels.value.get(id) ?? id).join(', ')
}

async function loadReferences() {
  try {
    references.value = await api('/plans/form-options')
  } catch {
    // The saved profile still contains the original identifiers.
  }
}

async function load() {
  pending.value = true
  error.value = ''
  try {
    state.value = await api(questionnairePath)
    currentPlan.value = state.value.profile ? (await api('/plans/current')).current : null
    if (answers.value?.available_equipment_ids.length || answers.value?.limitation_iris.length) {
      void loadReferences()
    }
  } catch (failure) {
    if (failure.status === 401) await router.replace('/app/login')
    else error.value = failure.message
  } finally {
    pending.value = false
  }
}

onMounted(load)
</script>

<template>
  <main class="cabinet">
    <h1>Тренировочный профиль</h1>
    <p v-if="pending" role="status">Загружаем профиль…</p>
    <div v-else-if="error" role="alert">
      <p>{{ error }}</p>
      <button type="button" @click="load">Повторить</button>
    </div>
    <template v-else-if="state?.profile">
      <section class="form-panel" aria-label="Сведения профиля">
        <div>
          <strong>Тренировочный уровень</strong>
          <div>{{ levels[state.profile.training_level] ?? state.profile.training_level }}</div>
        </div>
        <div>{{ state.profile.explanation }}</div>
        <div>Цель: {{ goals[answers.goal_code] ?? answers.goal_code }}</div>
        <div>Занятий в неделю: {{ answers.sessions_per_week }}</div>
        <div>Дни: {{ answers.available_weekdays.map((day) => weekdays[day - 1]).join(', ') }}</div>
        <div>Максимум на занятие: {{ answers.max_session_minutes }} минут</div>
        <div v-if="answers.preferred_session_minutes">
          Предпочтительная длительность: {{ answers.preferred_session_minutes }} минут
        </div>
        <div>Оборудование: {{ names(answers.available_equipment_ids) || 'нет' }}</div>
        <div>Ограничения: {{ names(answers.limitation_iris) || 'не заявлены' }}</div>
        <p v-if="state.status === 'draft'">Показан профиль по последней завершённой анкете. Сейчас открыт черновик.</p>
      </section>
      <p v-if="state.status === 'completed' && !currentPlan"><RouterLink to="/app/plans/new">Подобрать план</RouterLink></p>
      <p v-if="currentPlan"><RouterLink to="/app/plans/current">Мой план</RouterLink></p>
      <p><RouterLink to="/app/questionnaire">Редактировать анкету</RouterLink></p>
    </template>
    <p v-else-if="state"><RouterLink to="/app/questionnaire">Заполнить анкету</RouterLink></p>
  </main>
</template>
