import { ownedLiveProject } from './live-project.js'
import { expect, test } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'

const project = process.env.TEST_COMPOSE_PROJECT
const liveProject = project === 'sportclubai-replacement-live' || ownedLiveProject()
const plans = '/api/v1/plans'
const questionnaire = '/api/v1/clients/me/questionnaire'
const staffReviews = '/api/v1/staff/training/reviews'
const owl = 'http://www.example.org/sports-club-ai#'
const limitation = owl + 'KneeInjury'

function compose(...args) {
  return execFileSync('docker', ['compose', '-p', project, ...args], { encoding: 'utf8' })
}

function installReplacementFixtures() {
  const script = `
import json
from pathlib import Path
path = Path("backend/demo/fixtures.json")
data = json.loads(path.read_text())
path.write_text(json.dumps({**data, **data["replacement_demo"]}))
`
  for (const service of ['catalog', 'training']) {
    compose('exec', '-T', service, 'python', '-c', script)
  }
  compose('restart', 'training')
  compose('up', '-d', '--wait', 'training', 'gateway')
}

// This scenario writes fixture files inside the running services. Restore their
// original image afterwards so the next live suite uses the standard catalog.
test.afterEach(() => {
  if (!liveProject) return
  compose('up', '-d', '--no-deps', '--force-recreate', '--wait', 'catalog', 'training')
  compose('restart', 'gateway')
})

function seedActors() {
  const suffix = randomUUID()
  const script = `
import os
import secrets
import sys
from backend.clients.auth import Client, StaffClientAccess, password_hash
from backend.clients.db import Session

with Session.begin() as db:
    users = []
    for username, role in zip(sys.argv[1:], ("client", "staff", "staff"), strict=True):
        salt = secrets.token_hex(16)
        digest = password_hash(os.environ["DEMO_PASSWORD"], salt)
        user = Client(username=username, role=role, password_hash=f"{salt}:{digest}")
        db.add(user)
        users.append(user)
    db.flush()
    db.add(StaffClientAccess(staff_id=users[1].id, client_id=users[0].id))
`
  const actors = ['client', 'staff', 'outsider'].map(role => ({
    username: `${role}-${suffix}`, password: process.env.DEMO_PASSWORD,
  }))
  compose('exec', '-T', '-e', 'DEMO_PASSWORD', 'clients', 'python', '-c', script,
    ...actors.map(actor => actor.username))
  return actors
}

async function reply(response, status) {
  const body = await response.text()
  expect(response.status(), body).toBe(status)
  return JSON.parse(body)
}

async function post(api, path, data, status = 200, key = randomUUID()) {
  return reply(await api.post(path, { data, headers: { 'Idempotency-Key': key } }), status)
}

test('сотрудник уточняет замену, клиент публикует новую версию', async ({ browser, page }) => {
  test.skip(!liveProject, 'Запускайте на отдельном Compose-проекте sportclubai-replacement-live')
  installReplacementFixtures()
  const [client, staff, outsider] = seedActors()
  const staffTab = await browser.newPage()
  const outsiderTab = await browser.newPage()
  try {
    await post(page.request, '/api/v1/auth/login', client)
    await post(outsiderTab.request, '/api/v1/auth/login', outsider)
    const answers = {
      goal_code: 'lower_body_strength', experience_level: 'beginner', sessions_per_week: 1,
      available_weekdays: [2], max_session_minutes: 35, preferred_session_minutes: 25,
      available_equipment_ids: [], limitations_status: 'none_confirmed', limitation_iris: [],
    }
    const originalAnswers = await reply(await page.request.put(questionnaire, {
      data: { expected_revision_id: null, save_as: 'complete', answers },
    }), 200)
    const original = await post(page.request, plans + '/requests', { mode: 'new_plan' }, 201)
    const squat = original.options.find(option => option.sessions[0].positions[0].exercise_iri === owl + 'squats')
    expect(squat).toBeDefined()
    const first = await post(page.request, `${plans}/requests/${original.request_id}/confirm`,
      { option_id: squat.option_id }, 201)
    await reply(await page.request.put(questionnaire, {
      data: { expected_revision_id: originalAnswers.revision_id, save_as: 'complete',
        answers: { ...answers, limitations_status: 'declared', limitation_iris: [limitation] } },
    }), 200)
    const paused = await post(page.request, plans + '/current/revalidate',
      { plan_version_id: first.plan_version_id })
    expect(paused).toMatchObject({ version_status: 'paused', execution_allowed: false })
    const { current } = await reply(await page.request.get(plans + '/current'), 200)
    const replacement = {
      mode: 'replace_item', base_plan_version_id: first.plan_version_id,
      item_id: current.sessions[0].positions[0].item_id,
    }
    const requested = await post(page.request, plans + '/requests', replacement, 201)
    expect(requested.status).toBe('review_required')
    expect(requested.diagnostics).toContainEqual(expect.objectContaining({
      exercise_iri: owl + 'squats', code: 'KNOWN_CONTRAINDICATION',
    }))
    const duplicate = await post(page.request, plans + '/requests', replacement, 201)
    expect(duplicate.review.review_request_id).toBe(requested.review.review_request_id)
    expect((await reply(await outsiderTab.request.get(staffReviews), 200)).items).toEqual([])
    await staffTab.goto('/app/login')
    await staffTab.getByLabel('Логин').fill(staff.username)
    await staffTab.getByLabel('Пароль').fill(staff.password)
    await staffTab.getByRole('button', { name: 'Войти' }).click()
    await expect(staffTab).toHaveURL(/\/staff\/training\/reviews$/)
    const { items } = await reply(await staffTab.request.get(staffReviews), 200)
    expect(items).toHaveLength(1)
    const task = items[0]
    const resolution = {
      expected_review_revision: task.review_revision, outcome: 'candidate_evidence_confirmed',
      note: 'Проверены тестовые сведения', exercise_iri: owl + 'glute_bridge',
      covered_limitation_iris: [limitation],
    }
    const resolvePath = `${staffReviews}/${task.review_request_id}/resolve`
    await post(outsiderTab.request, resolvePath, resolution, 404)
    await staffTab.getByLabel('Решение').selectOption(resolution.outcome)
    await staffTab.getByLabel('Подтверждённое упражнение').selectOption(resolution.exercise_iri)
    await staffTab.getByLabel('Подтверждённые ограничения').selectOption(resolution.covered_limitation_iris)
    await staffTab.getByLabel('Заметка для аудита').fill(resolution.note)
    const resolving = staffTab.waitForResponse(response =>
      response.request().method() === 'POST' && response.url().endsWith(resolvePath))
    await staffTab.getByRole('button', { name: 'Сохранить решение' }).click()
    const resolved = await reply(await resolving, 200)
    expect(resolved).toMatchObject({ status: 'resolved', outcome: resolution.outcome })
    const requestUrl = `${plans}/requests/${requested.request_id}`
    const checked = await reply(await page.request.get(requestUrl), 200)
    expect(checked.review).toMatchObject({ status: 'resolved', outcome: 'candidate_evidence_confirmed' })
    expect(JSON.stringify(checked)).not.toContain(resolution.note)
    expect(checked.confirmation).toBeNull()

    await page.goto(`/app/plans/requests/${requested.request_id}`)
    await expect(page.getByText('Проверка завершена')).toBeVisible()
    await page.getByRole('link', { name: 'Пересчитать' }).click()
    await page.getByRole('button', { name: 'Подобрать замену' }).click()
    await page.getByRole('button', { name: 'Выбрать', exact: true }).first().click()
    const confirmation = page.waitForResponse(response =>
      response.request().method() === 'POST' && response.url().endsWith('/confirm'))
    await page.getByRole('button', { name: 'Подтвердить план' }).click()
    const accepted = await confirmation
    const second = await reply(accepted, 201)
    expect(second.plan_id).toBe(first.plan_id)
    expect(second.plan_version_id).not.toBe(first.plan_version_id)
    expect(await post(page.request, new URL(accepted.url()).pathname, accepted.request().postDataJSON(),
      200, accepted.request().headers()['idempotency-key'])).toEqual(second)
    await expect(page.getByRole('heading', { name: 'Мой план' })).toBeVisible()
    const latest = (await reply(await page.request.get(plans + '/current'), 200)).current
    expect(latest).toMatchObject({ version_no: 2, execution_allowed: true })
    expect(latest.sessions[0].positions[0].exercise_iri).toBe(owl + 'glute_bridge')
    const originalRead = await reply(await page.request.get(`${plans}/requests/${original.request_id}`), 200)
    expect(originalRead.confirmation).toMatchObject({
      plan_version_id: first.plan_version_id, version_status: 'superseded',
    })
  } finally {
    await staffTab.close()
    await outsiderTab.close()
  }
})
