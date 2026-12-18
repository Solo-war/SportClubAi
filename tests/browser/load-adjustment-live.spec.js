import { ownedLiveProject } from './live-project.js'
import { randomUUID } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { expect, test } from '@playwright/test'

const project = process.env.TEST_COMPOSE_PROJECT
const api = '/api/v1'
const requests = `${api}/plans/requests`
const workouts = `${api}/workouts`
const questionnaire = `${api}/clients/me/questionnaire`
const answers = {
  goal_code: 'lower_body_strength', experience_level: 'beginner', sessions_per_week: 2,
  available_weekdays: [2, 5], max_session_minutes: 35, preferred_session_minutes: 25,
  available_equipment_ids: [], limitations_status: 'none_confirmed', limitation_iris: [],
}
const dayMs = 24 * 60 * 60 * 1000

test.skip(project !== 'sportclubai-load-test' && !ownedLiveProject(), 'Нужен изолированный Compose-проект sportclubai-load-test')

function compose(...args) {
  return execFileSync('docker', ['compose', '-p', project, ...args], { encoding: 'utf8' })
}

async function reply(response, status) {
  const body = await response.text()
  expect(response.status(), body).toBe(status)
  return JSON.parse(body)
}

async function post(context, path, data, status = 201, key = randomUUID()) {
  return reply(await context.post(path, { data, headers: { 'Idempotency-Key': key } }), status)
}

async function saveAnswers(context, revisionId, submittedAnswers) {
  return reply(await context.put(questionnaire, {
    data: { expected_revision_id: revisionId, save_as: 'complete', answers: submittedAnswers },
  }), 200)
}

async function preparePlan(context) {
  const username = `load-${randomUUID()}`
  compose('exec', '-T', '-e', 'DEMO_PASSWORD', '-e', `DEMO_USERNAME=${username}`,
    'clients', 'python', '-m', 'backend.clients.seed')
  await post(context, `${api}/auth/login`, { username, password: process.env.DEMO_PASSWORD }, 200)
  const profile = await saveAnswers(context, null, answers)
  const original = await post(context, requests, { mode: 'new_plan' })
  const first = await post(context, `${requests}/${original.request_id}/confirm`, {
    option_id: original.options[0].option_id,
  })
  const { items } = await reply(await context.get(`${workouts}/plan-sessions`), 200)
  const session = items.find(item => item.plan_version_id === first.plan_version_id)
  expect(session).toBeDefined()
  return { profile, original, first, session }
}

async function recordWorkout(context, session, startedAt, rpe, highFatigue = false) {
  return post(context, workouts, {
    plan_version_id: session.plan_version_id, plan_session_id: session.plan_session_id,
    started_at: new Date(startedAt).toISOString(), rpe, high_fatigue: highFatigue,
    results: [{ item_id: session.positions[0].item_id, completed_sets: 1, duration_seconds: 900 }],
  })
}

function requestAdjustment(context, workout, status = 201) {
  return post(context, requests, {
    mode: 'adjust_load', workout_id: workout.workout_id, base_plan_version_id: workout.plan_version_id,
  }, status)
}

function confirmAdjustment(context, adjustment, status, key) {
  return post(context, `${requests}/${adjustment.request_id}/confirm`, {
    option_id: adjustment.options[0].option_id, base_plan_version_id: adjustment.base_plan_version_id,
  }, status, key)
}

test('клиент записывает RPE 8, просматривает предложение и подтверждает новую версию', async ({ page }) => {
  const { original, first, session } = await preparePlan(page.request)
  await page.goto('/app/workouts')
  await page.getByLabel('Занятие плана').selectOption(session.plan_session_id)
  const wholeSecond = Math.ceil(Date.now() / 1000) * 1000
  await expect.poll(() => Date.now()).toBeGreaterThanOrEqual(wholeSecond)
  const localStart = await page.evaluate(timestamp => {
    const date = new Date(timestamp)
    return new Date(timestamp - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 19)
  }, wholeSecond)
  await page.getByLabel('Начало тренировки').fill(localStart)
  await page.getByLabel('RPE').fill('8')
  await page.getByLabel('Сильная усталость').selectOption('false')
  await page.getByLabel(/Подходы —/).fill('1')
  await page.getByLabel(/Длительность, секунды —/).fill('900')
  const saving = page.waitForResponse(response =>
    response.request().method() === 'POST' && response.url().endsWith(workouts))
  await page.getByRole('button', { name: 'Сохранить тренировку' }).click()
  const workout = await reply(await saving, 201)
  expect(workout).toMatchObject({ plan_version_id: first.plan_version_id, rpe: 8, high_fatigue: false })
  expect((await reply(await page.request.get(workouts), 200)).load_adjustment_enabled).toBe(true)

  const calculating = page.waitForResponse(response =>
    response.request().method() === 'POST' && response.url().endsWith(requests))
  await page.getByRole('button', { name: 'Пересмотреть нагрузку' }).click()
  const adjustment = await reply(await calculating, 201)
  const before = session.positions[0].prescription
  expect(before).toMatchObject({ kind: 'timed', duration_seconds: 1320 })
  const after = { ...before, duration_seconds: 1056 }
  expect(adjustment).toMatchObject({
    mode: 'adjust_load', status: 'options_ready', base_plan_version_id: first.plan_version_id,
    confirmation: null, review: null, load_adjustment: {
      policy_version: 'demo-1', base_version_no: 1, workout_id: workout.workout_id, started_at: workout.started_at,
      rpe: 8, high_fatigue: false, reason_codes: ['HIGH_RPE'],
      changes: [{ item_id: session.positions[0].item_id, before, after }],
    },
  })
  await expect(page).toHaveURL(new RegExp(`/app/plans/requests/${adjustment.request_id}$`))
  const explanation = page.getByRole('region', { name: 'Основание пересмотра нагрузки' })
  await expect(explanation.getByText('RPE 8 · Сильная усталость: нет')).toBeVisible()
  await expect(explanation.getByText('Высокая оценка усилия в записи тренировки.')).toBeVisible()
  await expect(explanation.getByText('Версия плана 1', { exact: false })).toBeVisible()
  await expect(explanation.locator('time')).toBeVisible()
  await expect(explanation.locator('time')).toHaveAttribute('datetime', workout.started_at)
  await expect(explanation.getByText('Учебная политика demo-1')).toBeVisible()
  await expect(explanation.getByText(/подхода.*1320.*→.*подхода.*1056/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Подтвердить изменение нагрузки' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Выбрать', exact: true }).click()

  const confirming = page.waitForResponse(response =>
    response.request().method() === 'POST' && response.url().endsWith(`/requests/${adjustment.request_id}/confirm`))
  await page.getByRole('button', { name: 'Подтвердить изменение нагрузки' }).click()
  const accepted = await confirming
  const second = await reply(accepted, 201)
  expect(second.plan_id).toBe(first.plan_id)
  expect(second.plan_version_id).not.toBe(first.plan_version_id)
  expect(await confirmAdjustment(page.request, adjustment, 200,
    accepted.request().headers()['idempotency-key'])).toEqual(second)

  await expect(page).toHaveURL(/\/app\/plans\/current$/)
  const { current } = await reply(await page.request.get(`${api}/plans/current`), 200)
  expect(current).toMatchObject({
    plan_id: first.plan_id, plan_version_id: second.plan_version_id,
    version_no: 2, version_status: 'active', execution_allowed: true,
  })
  expect(current.sessions.map(updated => updated.weekday)).toEqual(original.options[0].sessions.map(initial => initial.weekday))
  for (const updated of current.sessions) {
    expect(updated.positions[0].prescription).toEqual(updated.weekday === session.weekday ? after : before)
  }
  const previous = await reply(await page.request.get(`${requests}/${original.request_id}`), 200)
  expect(previous.confirmation).toMatchObject({ plan_version_id: first.plan_version_id, version_status: 'superseded' })
  const journal = await reply(await page.request.get(workouts), 200)
  expect(journal.items).toEqual([workout])
  const oldSessions = await reply(await page.request.get(`${workouts}/plan-sessions`), 200)
  expect(oldSessions.items).toContainEqual(session)
})

test('давняя запись и RPE 7 не дают варианта, новая запись делает предложение устаревшим', async ({ request }) => {
  const { first, session } = await preparePlan(request)
  compose('exec', '-T', 'training', 'python', '-c', `
import sys
from uuid import UUID
from sqlalchemy import text
from backend.training.db import Session

with Session().begin() as transaction:
    transaction.session.execute(text("""
        UPDATE plan_versions SET published_at = now() - interval '9 days'
        WHERE id = :version_id
    """), {"version_id": UUID(sys.argv[1])})
`, first.plan_version_id)
  const now = Date.now()
  const old = await recordWorkout(request, session, now - 8 * dayMs, 8)
  const aged = await requestAdjustment(request, old)
  expect(aged).toMatchObject({ status: 'no_options', options: [],
    load_adjustment: { reason_codes: ['WORKOUT_TOO_OLD'] } })
  const moderate = await recordWorkout(request, session, now - 3000, 7)
  const noSignal = await requestAdjustment(request, moderate)
  expect(noSignal).toMatchObject({ status: 'no_options', options: [],
    load_adjustment: { reason_codes: ['NO_LOAD_SIGNAL'] } })
  const high = await recordWorkout(request, session, now - 2000, 8)
  const adjustment = await requestAdjustment(request, high)
  expect(adjustment.status).toBe('options_ready')
  await recordWorkout(request, session, now - 1000, 7)
  await expect(confirmAdjustment(request, adjustment, 409)).resolves.toMatchObject({
    error: { code: 'STALE_OPTIONS' },
  })
  const { current } = await reply(await request.get(`${api}/plans/current`), 200)
  expect(current.plan_version_id).toBe(first.plan_version_id)
})

test('проверяет весь план и повторяет подтверждение после восстановления каталога', async ({ request }) => {
  const { profile, first, session } = await preparePlan(request)
  const workout = await recordWorkout(request, session, Date.now(), 8)
  const proposal = await requestAdjustment(request, workout)
  expect(proposal.status).toBe('options_ready')
  // Keep the logged weekday available and remove the other session's weekday.
  const conflicting = await saveAnswers(request, profile.revision_id, {
    ...answers, available_weekdays: [session.weekday, 7],
  })
  await expect(confirmAdjustment(request, proposal, 409)).resolves.toMatchObject({
    error: { code: 'STALE_OPTIONS' },
  })
  const conflict = await requestAdjustment(request, workout)
  expect(conflict).toMatchObject({ status: 'no_options', options: [],
    load_adjustment: { reason_codes: expect.arrayContaining(['INVALID_SCHEDULE']) } })

  await saveAnswers(request, conflicting.revision_id, answers)
  const retryable = await requestAdjustment(request, workout)
  expect(retryable.status).toBe('options_ready')
  const key = randomUUID()
  compose('stop', '--timeout', '1', 'catalog')
  try {
    await expect(confirmAdjustment(request, retryable, 503, key)).resolves.toMatchObject({
      error: { code: 'CATALOG_UNAVAILABLE' },
    })
    const unchanged = await reply(await request.get(`${requests}/${retryable.request_id}`), 200)
    expect(unchanged.confirmation).toBeNull()
    const { current } = await reply(await request.get(`${api}/plans/current`), 200)
    expect(current.plan_version_id).toBe(first.plan_version_id)
  } finally {
    compose('start', 'catalog')
  }
  await expect.poll(() => compose('exec', '-T', 'training', 'python', '-c', `
from urllib.request import urlopen

try:
    with urlopen('http://catalog:8000/health/ready', timeout=1) as response:
        print(response.status)
except OSError:
    print(0)
`).trim()).toBe('200')
  const recovered = await confirmAdjustment(request, retryable, 201, key)
  expect(recovered.plan_id).toBe(first.plan_id)
  expect(recovered.plan_version_id).not.toBe(first.plan_version_id)
})
