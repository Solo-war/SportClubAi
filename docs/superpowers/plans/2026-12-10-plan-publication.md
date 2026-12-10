# Подтверждение и текущий тренировочный план — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:executing-plans or superpowers:subagent-driven-development. Execute tasks in dependency order, preserving RED → GREEN evidence.

**Goal:** Клиент подтверждает один сохранённый вариант, получает текущий план и видит актуальный допуск к выполнению после изменения условий.

**Architecture:** Training владеет публикацией, версиями и проверками в существующей training_db. Clients отдаёт авторизованный снимок контекста, Catalog — факты о точных IRI. Vue использует публичный API через Nginx и текущую cookie-сессию.

**Tech Stack:** FastAPI, Pydantic, SQLAlchemy 2.x, psycopg 3, Alembic, PostgreSQL 16, HTTPX, Vue 3, Vue Router, Docker Compose, pytest, Playwright.

**Spec:** [Публикация F09/F11/F12](../../../AI_Trainer_Implementation_Context_Consolidated/docs/project/FEATURE_SPEC_PLAN_MVP.md), [HTTP и транзакции § 2/4](../../../AI_Trainer_Implementation_Context_Consolidated/docs/project/PLAN_MVP_API_AND_DATA.md), [архитектура](../../../AI_Trainer_Implementation_Context_Consolidated/docs/project/ARCHITECTURE.md), [сценарии S08/S09/S11/S14/S16/S17/S20](../../../AI_Trainer_Implementation_Context_Consolidated/docs/project/PLAN_MVP_TEST_FIXTURES.json).

## Global Constraints

- Начальная точка — ветка feature/plan-generation, коммит 77b3594 или его актуальный потомок. Проверить локальный diff и действующие инструкции перед выполнением. Все пути ниже относительно SportClubAI-plan-generation.
- Срез реализует первичную публикацию, чтение текущего плана и его повторную проверку. Режим replace_item, история через отдельный HTTP endpoint и решение ручных задач имеют собственные следующие срезы. Их связи предусматриваются схемой хранения.
- Исходные границы сохраняются: четыре предметных владельца FastAPI, один Vue SPA, Nginx, один PostgreSQL с раздельными базами и ролями. Этот срез расширяет Training. Catalog остаётся внутренним источником знаний. Engagement подключается в своём срезе.
- Учебный каталог включается явно. OWL/Pellet остаются отдельным контуром проверки знаний. Правила назначения рабочей нагрузки для реальных клиентов этим срезом не устанавливаются.
- Клиент определяется из существующей сессии. Публичный JSON snake_case, UUID приложения, RFC 3339. Ошибки используют существующий error.code/message/field_errors. 401 без сессии, 404 для чужого ресурса.
- Межсервисной атомарной транзакции нет. Публикация сохраняет проверенный снимок. GET текущего плана сравнивает его с актуальными входами, поэтому изменение после проверки приводит к блокировке выполнения. Запрос HTTP не является длительной гарантией допуска после последующего изменения фактов.

## Review Focus

| Случай | Ожидаемое поведение | Проверка |
|---|---|---|
| Повтор успешного подтверждения при изменённой анкете или недоступном Catalog | Возвращаются прежние plan_id/version_id и текущий статус версии после проверки владельца | Task 3 |
| Два запроса публикуют первый план одновременно | Одна версия, один указатель, проигравший получает PLAN_ALREADY_EXISTS | Tasks 2–3 |
| Сохранённый вариант выпал из нового top-3 | Проверяется его собственный состав и параметры, место в рейтинге не используется как допуск | Task 1 |
| Контекст или текущая версия меняется во время проверки | Новый результат не применяется к другой версии; устаревшие входы не дают разрешения при следующем GET | Task 4 |
| Сеть пропала после коммита публикации | UI повторяет ту же попытку, получает ту же версию, не создаёт вторую публикацию | Task 5 |

## Контракты и взаимосвязи

Расширить backend/plan_contract.py. Существующий PlanRequestResult.confirmation: None заменяется на объект либо null; старые расчёты продолжают читаться.

- ConfirmRequest содержит option_id: UUID. При new_plan поля замены запрещены.
- PublicationResult содержит status='published', plan_id, plan_version_id, version_status.
- RequestConfirmation содержит option_id, plan_id, plan_version_id, version_status и входит в GET расчёта.
- CurrentPlanResult содержит current: CurrentPlan | null. CurrentPlan включает plan_id, plan_version_id, version_no, version_status, execution_allowed, blocked_reason, reason_codes и sessions с параметрами, UUID занятий и позиций. Сохранять названия позиций снимком для отображения без отдельного запроса Catalog на каждую строку.
- RevalidateRequest содержит plan_version_id. RevalidationResult содержит plan_id, plan_version_id, result ('passed'|'conflict'|'not_eligible'), version_status, execution_allowed, blocked_reason, reason_codes.
- validate_saved_plan(context: PlanContext, sessions: list[PlanSession], catalog: CatalogEvaluation) -> PlanValidation в backend/training/validation.py. PlanValidation содержит result и стабильные reason_codes. Проверяет каждую позицию и весь недельный состав.
- load_validation_inputs(actor: UUID, sessions: list[PlanSession]) -> ValidationInputs в том же модуле. ValidationInputs содержит context, catalog и актуальные InputVersions. Вызывает один endpoint Clients и один пакетный endpoint Catalog; версии шаблона и политики берёт из источника Training.

| Задача | Использует | Отдаёт следующей задаче |
|---|---|---|
| 1 | Существующие типы, клиентские и каталоговые API, правила расчёта | Проверку сохранённого состава и версионированный снимок |
| 2 | Таблицы requests/options/operation_keys | Таблицы публикации и одну блокировку клиента для всех локальных операций |
| 3 | 1 + 2 | Подтверждение, confirmation в GET расчёта, guard первичного подбора |
| 4 | 1 + 2 + 3 | Чтение текущего плана и повторную проверку |
| 5 | 3 + 4 | Клиентский путь до «Мой план» |
| 6 | 1–5 | Сквозные результаты, проверку миграции и инструкцию запуска |

Tasks 1 и 2 можно реализовывать независимо после фиксации типов. Task 3 использует обе. Task 4 переиспользует проверку и схему. Vue можно готовить на примерах JSON после фиксации контракта, а подключать после Tasks 3–4. Одному исполнителю оставить миграции и порядок блокировок.

### Task 1: Проверка сохранённого состава без повторного ранжирования

**Files:** создать backend/training/validation.py, backend/tests/test_plan_validation.py; изменить backend/plan_contract.py, backend/training/calculation.py только для выделения общей уже существующей проверки; дополнить backend/demo/fixtures.json сценариями этого среза.

**Interfaces:** validate_saved_plan и load_validation_inputs из раздела контрактов. Calculation продолжает возвращать прежние результаты S01/S02/S04.

- [x] Написать test_saved_option_validation: исходный вариант проходит, известное противопоказание даёт conflict, недостаток покрытия даёт not_eligible. Проверить все позиции двух занятий, цель, оборудование, расписание, число занятий, непустой состав и корректный prescription. Случай конфликт + неизвестные сведения должен возвращать conflict.
- [x] Написать test_saved_option_does_not_depend_on_ranking: изменение предпочтения влияет на актуальность версии перед первой публикацией, но после неё повторная проверка не заменяет состав текущим победителем рейтинга.
- [x] Запустить python -m pytest backend/tests/test_plan_validation.py -q. Ожидать RED до появления проверки.
- [x] Реализовать общую проверку фактов позиции, переиспользуя position_diagnostic, и проверку сохранённых sessions. При первой публикации точные версии шаблона и снимок option уже проверяются отдельно. При revalidate сохранить назначенные sets/reps/duration, а доступность оборудования, противопоказания и полноту сверить заново. Для нового лимита использовать актуальные оценки длительности Catalog плюс сохранённое overhead. Если расчётная длительность изменилась, записать её в результат проверки для отображения, сохранив исходную опубликованную длительность в истории.
- [x] Добавить модели ответов, включая актуальные оценки длительности в PlanValidation/plan_execution_checks и необязательные отображаемые поля, не ломая ранее сохранённые снимки. Отсутствие входов или ошибки зависимости отображать через существующий ApiError.
- [x] Повторить тесты задачи и backend/tests/test_plan_calculation.py. Ожидать GREEN; коммит.

### Task 2: Схема версий и общий порядок блокировок

**Files:** backend/training/models.py, backend/training/migrations/versions/0002_plan_publication.py; создать backend/training/locking.py и backend/tests/test_plan_storage.py.

**Interfaces:** модели Plan, PlanVersion, PlanSessionRow, PlanItem, PlanExecutionCheck. Функция lock_client(db: Session, client_id: UUID) -> None использует transaction-level advisory lock с устойчивым ключом, отличным от ключей идемпотентности генератора.

- [x] Написать PostgreSQL-тест test_upgrade_preserves_generated_requests. Применить первую миграцию, создать старый расчёт и опции, применить вторую. Старый GET остаётся options_ready с confirmation=null.
- [x] Написать test_publication_storage_constraints: дубликат plans.client_id, version_no внутри плана, source_option_id, weekday внутри версии и position_no внутри занятия отклоняются. current_version_id другой plan и confirmed_option_id другого request также отклоняются.
- [x] Запустить python -m pytest backend/tests/test_plan_storage.py -q. Ожидать RED до миграции.
- [x] Добавить таблицы plans, plan_versions, plan_sessions, plan_items, plan_execution_checks из § 4.2. Добавить nullable confirmed_option_id в plan_requests и поля связей замены base_plan_version_id/item_id без включения режима замены в API. Исторические ссылки previous_version_id и replaces_item_id nullable. Циклические FK создавать после таблиц.
- [x] Обеспечить принадлежность указателей составным FK (current_version_id + plan_id, confirmed_option_id + request_id) либо проверкой под общей блокировкой с прямым тестом инварианта. Выбрать составные FK для двух текущих указателей; добавить требуемые UNIQUE(id, owner_id). Остальные связи принадлежат локальной training_db. Межбазовых FK нет.
- [x] Зафиксировать единый порядок мутаций Training: lock_client → перечитать request/plan/operation key → запись. После внешних проверок использовать новую короткую транзакцию; ORM-объекты, прочитанные до блокировки, перечитывать с populate_existing или новой Session. Существующую отдельную блокировку ключа генерации заменить клиентской, чтобы сохранить один порядок и исключить гонку генерация/публикация.
- [x] Проверить миграцию на чистой и существующей БД, повторить тесты задачи. Ожидать GREEN; коммит.

### Task 3: Атомарное подтверждение и защита первичного подбора

**Files:** создать backend/training/publication.py, backend/tests/test_plan_publication.py; изменить backend/training/plan_requests.py, backend/training/main.py, backend/plan_contract.py, infra/nginx/default.conf.

**Interfaces:** POST /api/v1/plans/requests/{request_id}/confirm с Idempotency-Key и ConfirmRequest. Создание 201, повтор уже принятого выбора 200. GET расчёта возвращает RequestConfirmation.

- [x] Написать test_s09_publish_replay_and_second_option, test_s11_foreign_confirmation, test_s08_stale_context. Ожидать одну active-версию, повтор с прежними ID, другой option того же request → 409 REQUEST_ALREADY_CONFIRMED, чужой request/option → 404, изменившиеся версии → 409 STALE_OPTIONS без записи.
- [x] Написать test_s14_same_request_race и test_s20_different_request_race на реальном PostgreSQL, с отдельной Session и HTTP-попыткой для каждого потока. Ожидать соответственно REQUEST_ALREADY_CONFIRMED и PLAN_ALREADY_EXISTS у проигравшего, одну версию и один текущий план.
- [x] Написать test_replay_precedes_dependencies: повтор принятого option с прежним и новым ключом возвращает 200 после изменения анкеты, при недоступном Catalog и для версии paused. Тот же ключ с другим request_id/option_id → 409 IDEMPOTENCY_KEY_REUSED. Проверить смену Catalog/шаблона, недостаток сведений, неверный option_id, отсутствующий ключ, 503 и повтор после восстановления.
- [x] Запустить python -m pytest backend/tests/test_plan_publication.py -q. Ожидать RED до маршрута.
- [x] После авторизации и проверки принадлежности читать операцию и победивший выбор до вызова зависимостей. Scope='confirm', fingerprint включает request_id и option_id, чтобы UUID результата операции однозначно восстанавливался как plan_version_id. Повтор того же option на новом ключе тоже привязать к прежней версии. Результат повторного подтверждения показывает текущий status этой версии.
- [x] Для нового подтверждения загрузить Task 1 inputs. Изменение любой InputVersions и incomplete-контекст после выдачи вариантов дают STALE_OPTIONS. Сбой зависимости даёт 503. При совпавших версиях перепроверить сохранённый состав, отказ → OPTION_NOT_ELIGIBLE. Превышение лимита либо неизвестные сведения не создают новую версию.
- [x] В одной транзакции под lock_client перечитать победителя и наличие current_version. Для проигрыша в одном request приоритет REQUEST_ALREADY_CONFIRMED. Между разными requests — PLAN_ALREADY_EXISTS. Записать Plan, первую active PlanVersion, занятия, позиции, успешный execution check, confirmed_option_id и ключ операции, затем commit. Проверить rollback тестом с ошибкой между вставками.
- [x] В генерации new_plan перед внешним расчётом проверить текущий active/paused план, а под той же lock_client повторить проверку перед записью. Прежний точный replay генерации остаётся доступен. Тест test_generation_after_publication включает гонку медленного расчёта с подтверждением.
- [x] Добавить маршрут Nginx, сохранив закрытый /internal/. Повторить API-тесты нового и предыдущего срезов. Ожидать GREEN; коммит.

### Task 4: Текущий план и повторная проверка

**Files:** создать backend/training/current_plan.py, backend/tests/test_current_plan.py; изменить backend/training/main.py, backend/plan_contract.py, infra/nginx/default.conf.

**Interfaces:** GET /api/v1/plans/current → CurrentPlanResult; POST /api/v1/plans/current/revalidate с RevalidateRequest → RevalidationResult. Обе операции используют session actor.

- [x] Написать test_s16_changed_context_revalidate: после смены предпочтения GET блокирует выполнение с REVALIDATION_REQUIRED; revalidate → passed, та же active-версия и одна публикация; следующий GET разрешает выполнение.
- [x] Написать test_s17_conflict_pauses_current_version, test_paused_stays_paused_after_pass, test_revalidation_of_old_version. Проверить conflict/PLAN_PAUSED, отсутствие автоматической активации paused, 409 STALE_OPTIONS при несовпавшем plan_version_id.
- [x] Написать test_current_read_is_side_effect_free и test_current_empty_or_unavailable. Без плана current=null; при черновике PROFILE_INCOMPLETE; при недоступности подтверждающей зависимости CHECK_UNAVAILABLE; опубликованный состав остаётся виден. Ни один GET не меняет БД. POST при 503 не меняет последнюю проверку.
- [x] Запустить python -m pytest backend/tests/test_current_plan.py -q. Ожидать RED до маршрутов.
- [x] Читать агрегат ограниченным числом SELECT для plan/version, sessions, items и check. Для GET сопоставлять версии с последним успешным check или снимком публикации, учитывая результат более поздней неуспешной проверки. Если check.result=not_eligible и входы совпадают, всё равно execution_allowed=false, blocked_reason=REVALIDATION_REQUIRED, с reason_codes. Приоритет PLAN_PAUSED → PROFILE_INCOMPLETE → CHECK_UNAVAILABLE → REVALIDATION_REQUIRED. Активная версия с успешной актуальной проверкой получает execution_allowed=true.
- [x] POST проверяет точный текущий UUID, readiness и факты всего плана. При incomplete → 409 PROFILE_INCOMPLETE, при недоступности → 503. После сетевых обращений lock_client, повторное чтение указателя и проверенного статуса. Новая current-версия → 409 STALE_OPTIONS без применения проверки. Upsert execution_check по plan_version_id, конфликт приостанавливает только проверенную текущую версию. Прошедшая проверку paused остаётся paused.
- [x] Проверить гонку двух revalidate с разными контекстами. У более старого вычисления при повторном локальном чтении изменившейся записи check результат не перезаписывает новый; вернуть STALE_OPTIONS и дать повтор. Сохранять start-check token из исходной строки check и сравнивать его под блокировкой. Для изменённого внешнего контекста следующий GET обязательно перепроверяет версии.
- [x] Повторить тесты Task 3–4 и сохранить коммит.

### Task 5: Vue от подтверждения до «Мой план»

**Files:** src/PlanRequestView.vue, src/ProfileView.vue, src/router.js, src/api/client.js; создать src/CurrentPlanView.vue, tests/browser/plan-publication.spec.js.

**Interfaces:** /app/plans/current. Использует подтверждение Task 3 и чтение/проверку Task 4. Ключ попытки подтверждения привязан к session tab, request_id и option_id.

- [x] Написать Playwright-тесты успешного подтверждения и перехода к плану; потерянного ответа после commit и повтора тем же ключом; двойного клика; STALE_OPTIONS с пересчётом; REQUEST_ALREADY_CONFIRMED/PLAN_ALREADY_EXISTS с переходом к текущему плану; проверки после изменения анкеты. Сохранить mock HTTP-примеры в tests/fixtures/plan-publication-responses.json.
- [x] Запустить npx playwright test tests/browser/plan-publication.spec.js. Ожидать RED до экранов.
- [x] Добавить отдельную кнопку «Подтвердить план» для выбранного option. Блокировать повторный клик во время операции, сохранять ключ при неопределённом исходе. Для уже подтверждённого request по GET показывать переход к плану; не отправлять новый подбор по умолчанию.
- [x] Показать дни, позиции, параметры, номер версии и статус. При execution_allowed=false показать reason и подходящее действие. У PROFILE_INCOMPLETE есть переход к анкете; у CHECK_UNAVAILABLE повтор GET; у REVALIDATION_REQUIRED команда проверки; у PLAN_PAUSED объяснение и ссылка к уточнению данных. Переход к замене появится вместе с реализацией replace_item.
- [x] На ProfileView добавить переход «Мой план» и выбор действия по реальному GET current. Для начального кабинета использовать тот же серверный статус, сохранив существующий доступ к учебному /app. Защитить переходы от запоздалых ответов и очистить отображаемые приватные данные при 401.
- [x] Повторить браузерные тесты, предыдущие сценарии и npm run build. Ожидать GREEN; коммит.

### Task 6: Проверка архитектуры и сквозная приёмка

**Files:** backend/tests/test_plan_publication.py, backend/tests/test_current_plan.py, tests/browser/plan-publication-live.spec.js, README.md, этот план.

- [x] Дополнить fixture projection каноническими S08/S09/S11/S14/S16/S17/S20, проверить совпадение исходных ожидаемых значений. Тестовый каталог S17 менять через отдельную временную fixture и подмену источника изолированного окружения, сохраняя исходный каталог для остальных тестов. Для revalidate проверять фактическое количество планов/версий/ключей в training_db.
- [x] Пройти на реальном Compose путь анкета → профиль → подбор → подтверждение → текущий план → перезагрузка → изменение анкеты → запрет выполнения → revalidate → восстановление допуска. Отдельно выполнить конкурентные S14/S20 и конфликт S17.
- [x] Проверить миграции на чистой базе и с сохранёнными старыми расчётами, включая строки предыдущих снимков без новых необязательных полей. После ошибочного подтверждения и отключения зависимости проверить отсутствие частичных строк.
- [x] Выполнить python -m pytest backend/tests -q, npm run build, npx playwright test, docker compose config --quiet и git diff --check. Все команды должны завершиться с 0. Приложить результаты API/БД и Chromium отдельно от прежних проверок OWL.
- [x] Провести ревью всего диапазона и закрыть важные находки тестами. Обновить README с точной папкой/веткой запуска, маршрутом текущего плана и настройкой тестового каталога. Остановить только свои проверочные процессы. Итоговый коммит.

## Проверка полноты, эффективности и архитектуры

| Пункт | Итог сверки |
|---|---|
| Публикация, повтор, смена выбора | Task 3, S09. Успешный replay обходится локальным чтением после авторизации. |
| Конкурентность и guard new_plan | Tasks 2–3, S14/S20 и отдельная гонка генерации. Один порядок блокировок, ограничение UNIQUE(client_id) поддерживает инвариант БД. |
| Устаревание и чужие UUID | Tasks 1/3, S08/S11, 404 до чтения чужого результата. |
| Допуск после изменения условий | Task 4, S16/S17. Состояние исполнения хранится отдельно от истории публикации. |
| Старые данные | Миграция 0002, nullable confirmation, сохранение прежних ID и snapshot. Task 2 и 6. |
| Отказ посередине и ошибки связи | Rollback Task 3, 503 Task 4, неопределённый HTTP-исход Task 5. |
| Нагрузка API/БД | Один пакет Catalog на точные IRI вместо запроса на каждую позицию; фиксированное число чтений состава; короткие транзакции без HTTP под блокировкой. |
| Сложность кода | Общая проверка фактов переиспользуется из calculation, новый рейтинг при revalidate не рассчитывается. Существующие Session, модели, HTTPX и envelope ошибок сохраняются. Новые файлы разделены по трём операциям и одному валидатору. |
| Технологии | Существующий синхронный SQLAlchemy 2.x select/Session и HTTPX соответствуют этому FastAPI-проекту. Async-переписывание и новые инфраструктурные компоненты для этого среза не нужны. |
| Границы владельцев | Все записи публикации в training_db, Clients/Catalog читаются через внутренние API. Рассылка и журнал не добавляются. |
| Мобильный клиент | Публичный JSON пригоден для будущего Capacitor. Отдельный мобильный план меняет упаковку интерфейса по решению владельца. Текущий серверный срез сохраняет исходные сервисные границы. |

Практики сверены с [SQLAlchemy Session](https://docs.sqlalchemy.org/en/20/orm/session_basics.html), [refresh/populate_existing](https://docs.sqlalchemy.org/en/20/orm/session_api.html) и [блокировками PostgreSQL 16](https://www.postgresql.org/docs/16/explicit-locking.html). Версии пакетов в lock/dependencies не обновлять ради этого функционала.

## Решения для проверки владельцем

- Включить в приёмку и чтение, и revalidate вместе с публикацией; так завершённый путь содержит актуальный допуск.
- При изменении оценки длительности показывать актуальную оценку проверки и сохранять исходную длительность публикации для истории.
- Известный конфликт ставит paused; для возвращения к выполнению используется будущий путь замены. Кнопка автоматического возобновления paused в этот срез не входит.

Полнота здесь относится к подтверждению первичного плана и текущему допуску. Оставшиеся S03/S10/S12/S13/S15 по замене и ручным решениям сохраняют следующий срез первого MVP.

## Результаты выполнения

Реализовано в ветке feature/plan-publication в существующем worktree SportClubAI-plan-generation. Проверены обновление базы с сохранёнными расчётами и чистая база. Итоговый прогон дал 58 тестов pytest и 10 сценариев Playwright без ошибок, сборка Vite и проверка Compose завершились успешно.

Независимое ревью выявило два важных случая, закрытых тестами RED → GREEN. Повтор принятого выбора теперь имеет приоритет над запоздалой ошибкой зависимости. После PLAN_ALREADY_EXISTS экран нового подбора даёт переход к текущему плану. Сквозной тест дополнительно проверяет потерю HTTP-ответа после реального коммита и подавление второго клика.

Отложенное небольшое замечание ревью — константа версии политики пока определена отдельно в генерации и валидации. При изменении политики нужно обновить оба значения.
