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
  <main class="cabinet profile-page">
    <p class="eyebrow">Профиль тренировок</p>
    <h1>Тренировочный профиль</h1>
    <p v-if="pending" role="status">Загружаем профиль…</p>
    <div v-else-if="error" role="alert">
      <p>{{ error }}</p>
      <button type="button" @click="load">Повторить</button>
    </div>
    <template v-else-if="state?.profile">
      <section class="profile-summary" aria-label="Сведения профиля">
        <div class="form-panel profile-level">
          <strong class="profile-label">Тренировочный уровень</strong>
          <div class="profile-highlight">{{ levels[state.profile.training_level] ?? state.profile.training_level }}</div>
          <p>{{ state.profile.explanation }}</p>
        </div>
        <div class="form-panel profile-facts">
          <div><strong>Цель</strong><span>{{ goals[answers.goal_code] ?? answers.goal_code }}</span></div>
          <div><strong>Занятий в неделю</strong><span class="lab-num">{{ answers.sessions_per_week }}</span></div>
          <div><strong>Дни</strong><span>{{ answers.available_weekdays.map((day) => weekdays[day - 1]).join(', ') }}</span></div>
          <div><strong>Максимум на занятие:</strong> <span class="lab-num">{{ answers.max_session_minutes }} минут</span></div>
          <div v-if="answers.preferred_session_minutes"><strong>Предпочтительная длительность</strong><span class="lab-num">{{ answers.preferred_session_minutes }} минут</span></div>
          <div><strong>Оборудование:</strong> <span>{{ names(answers.available_equipment_ids) || 'нет' }}</span></div>
          <div><strong>Ограничения:</strong> <span>{{ names(answers.limitation_iris) || 'не заявлены' }}</span></div>
        </div>
        <p v-if="state.status === 'draft'" class="profile-note">Показан профиль по последней завершённой анкете. Сейчас открыт черновик.</p>
      </section>
      <nav class="profile-actions" aria-label="Действия с профилем">
        <RouterLink v-if="state.status === 'completed' && !currentPlan" class="profile-primary" to="/app/plans/new">Подобрать план</RouterLink>
        <RouterLink v-if="currentPlan" class="profile-primary" to="/app/plans/current">Мой план</RouterLink>
        <RouterLink to="/app/workouts">Журнал тренировок</RouterLink>
        <RouterLink to="/app/messages">Сообщения</RouterLink>
        <RouterLink to="/app/questionnaire">Редактировать анкету</RouterLink>
      </nav>
    </template>
    <p v-else-if="state"><RouterLink to="/app/questionnaire">Заполнить анкету</RouterLink> · <RouterLink to="/app/messages">Сообщения</RouterLink></p>
  </main>
</template>

<style scoped>
.profile-page { width: min(100% - 2rem, 52rem); }
.eyebrow { color: var(--accent); font-size: .75rem; font-weight: 800; letter-spacing: .16em; text-transform: uppercase; }
.profile-summary { display: grid; grid-template-columns: minmax(0, .8fr) minmax(0, 1.2fr); gap: 1rem; }
.profile-level { align-content: start; }
.profile-label, .profile-facts strong { color: var(--text-muted); font-size: .85rem; font-weight: 600; }
.profile-highlight { color: var(--accent); font-size: clamp(1.7rem, 4vw, 2.5rem); font-weight: 800; line-height: 1.1; }
.profile-level p { margin: 0; color: var(--text-muted); }
.profile-facts { gap: 0; }
.profile-facts > div { display: flex; justify-content: space-between; gap: 1rem; padding: .65rem 0; border-bottom: 1px solid var(--border); }
.profile-facts > div:last-child { border-bottom: 0; }
.profile-facts span { text-align: right; overflow-wrap: anywhere; }
.profile-note { grid-column: 1 / -1; margin: 0; padding: .75rem 1rem; border-left: 3px solid var(--accent); color: var(--text-muted); }
.profile-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 1rem; margin-top: 1.5rem; }
.profile-primary { display: inline-flex; align-items: center; min-height: 2.75rem; padding: .6rem 1rem; border-radius: var(--radius); background: var(--accent); color: var(--accent-contrast) !important; font-weight: 700; text-decoration: none; }
.profile-page :focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
@media (max-width: 640px) { .profile-page { width: min(100% - 1.25rem, 52rem); } .profile-summary { grid-template-columns: 1fr; } .profile-facts > div { display: grid; gap: .15rem; } .profile-facts span { text-align: left; } }
</style>
