# Анкета и тренировочный профиль — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Клиент входит в учебный кабинет, сохраняет или завершает анкету и видит сохранённый тренировочный профиль с объяснением.

**Architecture:** Clients владеет сессией, ревизиями и профилем в PostgreSQL. Training выдаёт справочник формы из учебных шаблонов и справочника Catalog, Clients использует тот же внутренний справочник для проверки ответов. Vue обращается к публичному API по относительным URL на одном origin.

**Tech Stack:** Vue 3, JavaScript, Vite, Vue Router, FastAPI, Pydantic, SQLAlchemy, psycopg, Alembic, PostgreSQL, Docker Compose, Nginx, pytest, HTTPX, Chromium.

**Spec:** [Границы функции](../../../AI_Trainer_Implementation_Context_Consolidated/docs/project/FEATURE_SPEC_PLAN_MVP.md), [API и хранение](../../../AI_Trainer_Implementation_Context_Consolidated/docs/project/PLAN_MVP_API_AND_DATA.md), [карта экранов](../../../AI_Trainer_Implementation_Context_Consolidated/docs/project/UX_SCREEN_MAP.md), [фикстуры](../../../AI_Trainer_Implementation_Context_Consolidated/docs/project/PLAN_MVP_TEST_FIXTURES.json).

## Общие ограничения

- Учебный сценарий использует цель `lower_body_strength` и шаблоны для двух занятий. Серверный диапазон частоты — 1–3. ISO-дни 1–7 уникальны, число доступных дней не меньше частоты. Диапазон времени 10–120 минут включительно, предпочтение не выше лимита.
- Публичные клиентские маршруты находятся под `/api/v1`. Идентификатор клиента берётся из серверной сессии, JSON использует `snake_case`, поля ошибок следуют § 2.3 контракта.
- Срез включает вход, справочники, анкету, профиль и внутренний снимок готовности. Подбор, публикация, ручная проверка и вовлечённость запланированы отдельными шагами.
- Учебные данные загружаются явным способом. Перед реализацией определить, как доставить нужные фикстуры в чистый checkout. Сейчас комплект виден Git как неотслеживаемая папка, добавлять её целиком автоматически не следует.
- При запуске зафиксировать текущий diff. В `src/App.vue` и `src/PlanOptions.vue` есть работа предыдущего среза. Сохранить доступ к учебным карточкам при переходе на Vue Router.

## Проверки повышенного внимания

| Ситуация | Ожидаемое поведение | Задача |
|---|---|---|
| Сессия отсутствует или запрос пытается читать чужую анкету | 401 без сессии. Клиентский маршрут возвращает данные владельца сессии | 1, 3 |
| Справочник недоступен | 503 `CATALOG_UNAVAILABLE`, данные формы сохранены в UI | 2, 4 |
| Старый `expected_revision_id` в двух вкладках | Один коммит, второй ответ 409 `QUESTIONNAIRE_REVISION_MISMATCH` | 3 |
| Черновик поверх завершённой анкеты | Прежний профиль доступен, готовность `incomplete`, контекст меняется при сохранении и отмене | 3 |
| Пользователь обновил страницу профиля или ушёл назад | Прямой вход и навигация работают через общий origin, сохранённый профиль читается из API | 4 |

### Task 1: Запуск окружения и учебная сессия

**Файлы:** `compose.yaml`, `infra/nginx/default.conf`, `backend/Dockerfile`, `backend/pyproject.toml`, `backend/clients/main.py`, `backend/clients/auth.py`, `backend/clients/alembic.ini`, `backend/clients/migrations/`, `backend/tests/test_auth.py`.

**Интерфейсы:** `POST /api/v1/auth/login` принимает `username` и `password`, отвечает `200 {"role":"client"}` и устанавливает непрозрачный HttpOnly cookie. `GET /api/v1/auth/session` возвращает роль из сессии. `require_client` возвращает серверный UUID клиента для следующих задач.

- [x] Написать `test_client_session`: до входа session → 401, неверный пароль → 401, корректные учебные данные → 200 с HttpOnly cookie, запрос с cookie → роль `client`. Добавить проверку отклонения запроса изменения состояния с чужим Origin.
- [x] Запустить `pytest backend/tests/test_auth.py -q`; подтвердить, что проверка падает из-за отсутствующей реализации.
- [x] Поднять PostgreSQL и Clients. Создать Alembic-миграции аккаунтов и сессий. Засев демо-аккаунта делать явно через окружение, хранить хеш пароля и проверять срок сессии.
- [x] Настроить маршрутизацию Nginx. HTTP для локальной проверки привязать к loopback, для HTTPS использовать Secure cookie. Внутренние маршруты не публиковать через Nginx.
- [x] Применить миграции в пустой тестовой базе и повторить `pytest backend/tests/test_auth.py -q`. Проверить вход через Nginx и сделать отдельный коммит после зелёной проверки.

### Task 2: Учебный справочник формы

**Файлы:** `backend/catalog/main.py`, `backend/training/main.py`, `backend/tests/test_form_options.py`, `compose.yaml`, `infra/nginx/default.conf`.

**Интерфейсы:** Catalog отдаёт `GET /internal/v1/catalog/form-references` с `catalog_version`, `limitation_iris`, `equipment_ids` и подписями. Training отдаёт `GET /api/v1/plans/form-options` с `form_options_version`, `supported_goal_frequency_pairs`, `equipment` и `limitations`. Последние два массива — объекты `{id, label}`, где id ограничения — полный IRI. Training проверяет сессию через внутренний интерфейс Clients, который принимает cookie и возвращает UUID и роль по доверенному межсервисному запросу.

- [x] Написать `test_form_options_s18`: загрузить `templates.entries` и `synthetic_catalog.form_references`, ожидать HTTP 200, единственную пару `lower_body_strength / 2` и IRI `http://www.example.org/sports-club-ai#KneeInjury`. Проверить 401 без сессии и 503 `CATALOG_UNAVAILABLE` при недоступности Catalog.
- [x] Запустить `pytest backend/tests/test_form_options.py -q` и подтвердить падение на отсутствующем маршруте.
- [x] Реализовать Catalog и агрегат Training. Убирать дубликаты пар по цели и частоте. Защитить внутренние вызовы сервисной аутентификацией и ограниченным сетевым доступом.
- [x] Повторить `pytest backend/tests/test_form_options.py -q` через реальную топологию Compose, затем сохранить задачу отдельным коммитом.

### Task 3: Ревизии анкеты и профиль

**Файлы:** `backend/clients/questionnaire.py`, `backend/clients/questionnaire_models.py`, `backend/clients/migrations/versions/0002_questionnaire.py`, `backend/clients/main.py`, `backend/tests/test_questionnaire.py`.

**Интерфейсы:** `GET /api/v1/clients/me/questionnaire`, `PUT` того же пути с `{expected_revision_id, save_as, answers}`, `POST /api/v1/clients/me/questionnaire/discard-draft` с `{expected_revision_id}`. Ответы используют `status: missing|draft|completed`, `revision_id`, `answers`, `profile_version` и `profile`. Профиль содержит `training_level`, `profile_rule_version` и `explanation`. Внутренний `GET /internal/v1/clients/{client_id}/plan-context` отдаёт `readiness` и `context_version` по § 3 контракта.

- [x] Написать `test_complete_s01`: взять `clients.demo_client.answers`, ожидать `missing` со значениями идентификаторов `null`, затем HTTP 200, `completed`, уровень `beginner`, правило `profile-mvp-1` и непустое объяснение. Сверить профиль при повторном GET.
- [x] Написать `test_declared_without_limitations_s05`: ожидать 422 `INVALID_INPUT`, поле `limitation_iris`, код `REQUIRED_FOR_DECLARED`, отсутствие новых завершённых ревизий. Добавить случаи повторяющихся ISO-дней, отсутствующего ответа об оборудовании и предпочтения выше лимита.
- [x] Написать `test_draft_preserves_profile_s06`: поверх завершённой анкеты сохранить `unknown`, ожидать прежний `profile_version`, новый `context_version` и `readiness=incomplete`. После отмены ожидать возврат к прежнему профилю и следующую версию контекста. Отдельно проверить отмену первого черновика → `missing`.
- [x] Написать `test_concurrent_saves_reject_stale_revision`: два PUT с одинаковой ревизией → один 200 и один 409 `QUESTIONNAIRE_REVISION_MISMATCH`. Проверить сохранённую ревизию и изоляцию двух клиентских сессий.
- [x] Запустить `pytest backend/tests/test_questionnaire.py -q` и подтвердить падение по отсутствующим операциям.
- [x] Добавить три структуры хранения из § 4.1. Указатели и версию контекста обновлять в одной транзакции с проверкой ожидаемой ревизии под блокировкой строки клиента. Завершение проверяет справочные значения через Catalog. Отмена фиксирует историю и восстанавливает указатель на завершённую ревизию.
- [x] Повторить все тесты задачи на PostgreSQL и сделать отдельный коммит после зелёной проверки.

### Task 4: Путь пользователя в Vue

**Файлы:** `src/router.js`, `src/api/client.js`, `src/LoginView.vue`, `src/QuestionnaireView.vue`, `src/ProfileView.vue`, `src/App.vue`, `src/main.js`, `package.json`, `vite.config.js`, `tests/browser/questionnaire.spec.js`, `README.md`.

**Интерфейсы:** `/app/login`, `/app/questionnaire`, `/app/profile`. Вход ведёт к анкете при `missing` или `draft`, к профилю при `completed`. Сохранение черновика оставляет пользователя в форме, успешное завершение открывает профиль. Существующий учебный экран выбора остаётся на `/app`, а `/` содержит вход в новый сценарий и ссылку на учебный экран.

- [x] Написать браузерный сценарий `questionnaire.spec.js`: открыть кабинет, войти, заполнить и сохранить черновик, обновить вкладку, завершить анкету, увидеть начальный уровень и объяснение, открыть профиль напрямую и вернуться к редактированию. Проверить сохранение полей при 422/503 и сообщение о конфликте ревизии при 409.
- [x] Запустить `npx playwright test tests/browser/questionnaire.spec.js` против запущенного Compose на чистой тестовой базе и подтвердить падение на отсутствующем переходе.
- [x] Подключить Vue Router, формы и чтение API. Передавать `expected_revision_id` из последнего GET или успешного сохранения. Показывать серверные ошибки полей и давать перечитать актуальную анкету при 409. Указать в README команды запуска, адрес и способ создания демо-сессии.
- [x] Повторить браузерный сценарий. Выполнить `npm run build`, `pytest backend/tests -q` и `git diff --check`. Сверить прямые URL через Nginx и остановить только процессы, запущенные для проверки. Сохранить задачу отдельным коммитом.

## Итоговая приёмка

Сдать вывод сборки, прогона PostgreSQL/API и Chromium. Для S01 и S06 указать проверенные шаги анкеты и контекста. Вызовы генерации из этих сценариев проверяются в следующем срезе. Для S05 и S18 приложить фактические коды ответов. Сопоставление с Pellet не входит в эту приёмку.
