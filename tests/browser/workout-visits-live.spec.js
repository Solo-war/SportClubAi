import { ownedLiveProject } from './live-project.js'
import { expect, test } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'

const project = process.env.TEST_COMPOSE_PROJECT
const api = '/api/v1'

function pythonIn(service, script, args = []) {
  return execFileSync('docker', [
    'compose', '-p', project, 'exec', '-T', '-e', 'DEMO_PASSWORD',
    service, 'python', '-c', script, ...args,
  ], { encoding: 'utf8' }).trim()
}

function seedActors() {
  const identities = ['client', 'staff', 'outsider'].map(role => ({ id: randomUUID(), role }))
  pythonIn('clients', `
import os, secrets, sys
from uuid import UUID
from backend.clients.auth import Client, StaffClientAccess, password_hash
from backend.clients.db import Session

client, staff, outsider = map(UUID, sys.argv[1:])
with Session.begin() as db:
    for actor, role in [(client, "client"), (staff, "staff"), (outsider, "staff")]:
        salt = secrets.token_hex(16)
        digest = password_hash(os.environ["DEMO_PASSWORD"], salt)
        db.add(Client(id=actor, username=str(actor), role=role, password_hash=f"{salt}:{digest}"))
    db.flush()
    db.add(StaffClientAccess(staff_id=staff, client_id=client))
`, identities.map(actor => actor.id))
  return identities
}

async function body(response, status) {
  const content = await response.text()
  expect(response.status(), content).toBe(status)
  return JSON.parse(content)
}

async function post(context, path, data, status, key = randomUUID()) {
  return body(await context.post(api + path, { data, headers: { 'Idempotency-Key': key } }), status)
}

async function login(context, actor) {
  await post(context, '/auth/login', { username: actor.id, password: process.env.DEMO_PASSWORD }, 200)
}

function visitEvents(clientId) {
  return JSON.parse(pythonIn('training', `
import json, sys
from sqlalchemy import text
from backend.training.db import Session
with Session() as db:
    rows = db.execute(text("SELECT * FROM outbox_events WHERE payload->>'client_id' = :client"),
                      {"client": sys.argv[1]}).mappings()
    print(json.dumps([dict(row) for row in rows], default=str))
`, [clientId]))
}

test('журнал сохраняет версию плана, визит создаёт отдельное событие', async ({ browser, page }) => {
  test.skip(!/^sportclubai-workout-(test|fresh)$/.test(project || '') && !ownedLiveProject(), 'Нужен изолированный Compose-проект для журнала')
  const [client, staff, outsider] = seedActors()
  const staffPage = await browser.newPage()
  const outsiderPage = await browser.newPage()

  try {
    await login(page.request, client)
    await login(outsiderPage.request, outsider)
    await body(await page.request.put(api + '/clients/me/questionnaire', {
      data: { expected_revision_id: null, save_as: 'complete', answers: {
        goal_code: 'lower_body_strength', experience_level: 'beginner', sessions_per_week: 2,
        available_weekdays: [2, 5], max_session_minutes: 35, preferred_session_minutes: 25,
        available_equipment_ids: [], limitations_status: 'none_confirmed', limitation_iris: [],
      } },
    }), 200)
    const selection = await post(page.request, '/plans/requests', { mode: 'new_plan' }, 201)
    const published = await post(page.request, `/plans/requests/${selection.request_id}/confirm`,
      { option_id: selection.options[0].option_id }, 201)

    const { items: sessions } = await body(await page.request.get(api + '/workouts/plan-sessions'), 200)
    const session = sessions.find(item => item.plan_version_id === published.plan_version_id)
    expect(session).toBeDefined()
    await page.goto('/app/workouts')
    await page.getByLabel('Занятие плана').selectOption(session.plan_session_id)
    // Let the browser clock enter a whole second after publication, so datetime-local
    // can represent a fact after publication without sending a future timestamp.
    const nextSecond = Math.ceil(Date.now() / 1000) * 1000
    await expect.poll(() => Date.now()).toBeGreaterThanOrEqual(nextSecond)
    const localStart = await page.evaluate((timestamp) => {
      const local = new Date(timestamp)
      return new Date(timestamp - local.getTimezoneOffset() * 60_000).toISOString().slice(0, 19)
    }, nextSecond)
    await page.getByLabel('Начало тренировки').fill(localStart)
    await page.getByLabel('RPE').fill('8')
    await page.getByLabel(/Подходы —/).fill('1')
    await page.getByLabel(/Длительность, секунды —/).fill('900')
    const saving = page.waitForResponse(response =>
      response.request().method() === 'POST' && response.url().endsWith('/api/v1/workouts'))
    await page.getByRole('button', { name: 'Сохранить тренировку' }).click()
    const saved = await body(await saving, 201)
    expect(saved).toMatchObject({ plan_version_id: published.plan_version_id, rpe: 8 })
    expect(saved.results[0].duration_seconds).toBe(900)
    const startedAt = saved.started_at
    await page.reload()
    await page.getByRole('button', { name: 'Подробности тренировки' }).click()
    await expect(page.getByText(/900/)).toBeVisible()
    const history = await body(await page.request.get(api + '/workouts'), 200)
    expect(history.items).toEqual([saved])

    const visitsPath = `/staff/training/clients/${client.id}/visits`
    await staffPage.goto('/app/login')
    await staffPage.getByLabel('Логин').fill(staff.id)
    await staffPage.getByLabel('Пароль').fill(process.env.DEMO_PASSWORD)
    await staffPage.getByRole('button', { name: 'Войти' }).click()
    await expect(staffPage).toHaveURL(/\/staff\/training\/reviews$/)
    await staffPage.goto('/staff/training/visits')
    await staffPage.getByLabel('UUID клиента').fill(client.id)
    await staffPage.getByRole('button', { name: 'Найти посещения' }).click()
    await expect(staffPage.getByText('У клиента пока нет подтверждённых посещений')).toBeVisible()
    expect(visitEvents(client.id)).toEqual([])
    await body(await outsiderPage.request.get(api + visitsPath), 404)
    await post(outsiderPage.request, visitsPath, { visited_at: startedAt }, 404)

    await staffPage.getByLabel('Дата и время посещения').fill(localStart)
    const confirming = staffPage.waitForResponse(response =>
      response.request().method() === 'POST' && response.url().endsWith(visitsPath))
    await staffPage.getByRole('button', { name: 'Подтвердить посещение' }).click()
    const accepted = await confirming
    const first = await body(accepted, 201)
    expect(await post(staffPage.request, visitsPath, accepted.request().postDataJSON(),
      200, accepted.request().headers()['idempotency-key'])).toEqual(first)
    const earlier = { visited_at: new Date(Date.parse(startedAt) - 60_000).toISOString() }
    const second = await post(staffPage.request, visitsPath, earlier, 201)
    const visits = await body(await staffPage.request.get(api + visitsPath), 200)
    expect(visits.items.map(item => item.visit_id)).toEqual([first.visit_id, second.visit_id])
    expect(Date.parse(visits.last_visited_at)).toBe(Date.parse(first.visited_at))
    const events = visitEvents(client.id)
    expect(events).toHaveLength(2)
    expect(new Set(events.map(event => event.payload.event_id)).size).toBe(2)
    for (const visit of [first, second]) {
      const event = events.find(record => record.payload.visit_id === visit.visit_id)
      expect(event).toMatchObject({ event_type: 'visit.confirmed', visit_id: visit.visit_id })
      expect(event.payload.event_id).toBe(event.id)
      expect(Date.parse(event.payload.occurred_at)).toBe(Date.parse(visit.visited_at))
    }
  } finally {
    await staffPage.close()
    await outsiderPage.close()
  }
})
