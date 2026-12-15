# SportClubAI

## Учебные модели машинного обучения

В демонстрации модели обучаются исключительно на синтетических данных. K-Means показывает сотруднику поведенческую группу, логистическая регрессия — оценку риска отсутствия посещения в течение 30 дней, а третья модель сортирует допущенные варианты замены. Это учебные показатели, их качество для настоящих клиентов не проверено. Проверки противопоказаний и остальные обязательные ограничения действуют до и после ранжирования. OWL-каталог и синтетический режим — разные источники; `PLAN_CATALOG_SOURCE=synthetic` не означает использование OWL в рантайме каталога.

После первоначальной настройки `.env` и запуска Compose обучите модели и загрузите их в сервисы:

```sh
docker compose --profile ml-tools run --rm -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 ml-trainer python -m backend.ml.train --output /ml-models --seed 42
docker compose restart training engagement
```

Файлы находятся в именованном томе `ml_models`. Если модель недоступна, замены сортируются прежним способом, группа показывается как недоступная, а риск — по последнему сохранённому значению с источником либо как недоступный. Для обновления моделей повторите команду обучения и перезапустите сервисы. Загружайте только самостоятельно созданные доверенные артефакты.

Чтобы добавить 100 учебных клиентов, сначала создайте сотрудника `coach` по инструкции ниже и убедитесь, что активные кампании остановлены. Используйте отдельный именованный том для манифеста: он нужен для безопасного повторения после прерывания. Пароль задайте самостоятельно в переменной окружения. Сценарий добавляет учебные данные по владельцам баз, не удаляет существующие аккаунты и не включает учебным клиентам каналы сообщений.

```sh
export ML_DEMO_PASSWORD='demo123'
docker volume create sportclubai-ml-seed
docker compose run --rm --no-deps -v sportclubai-ml-seed:/seed -e ML_DEMO_SEED=1 engagement python -m backend.demo.seed_ml_clients --manifest /seed/demo.json --count 100 --seed 20261215
docker compose run --rm --no-deps -v sportclubai-ml-seed:/seed -e ML_DEMO_SEED=1 -e ML_DEMO_PASSWORD clients python -m backend.clients.seed_ml_clients --manifest /seed/demo.json
docker compose run --rm --no-deps -v sportclubai-ml-seed:/seed -e ML_DEMO_SEED=1 -e ML_DEMO_PASSWORD training python -m backend.training.seed_ml_clients --manifest /seed/demo.json
docker compose run --rm --no-deps -v sportclubai-ml-seed:/seed -e ML_DEMO_SEED=1 -e ML_DEMO_PASSWORD engagement python -m backend.engagement.seed_ml_clients --manifest /seed/demo.json
docker compose run --rm --no-deps -v sportclubai-ml-seed:/seed -e ML_DEMO_SEED=1 -e ML_DEMO_PASSWORD training python -m backend.training.seed_ml_clients --manifest /seed/demo.json --ack
unset ML_DEMO_PASSWORD
```

### Быстрый старт учебного демо (одна команда)

Профиль `demo` поднимает весь стек, создаёт сотрудника `coach`, засеивает 100 синтетических клиентов с посещаемостью за 3 месяца, обучает модели (`seed 42`) и пишет артефакты в том `ml_models`. Требуется `ML_DEMO_SEED=1` и `ML_DEMO_PASSWORD`:

```sh
export ML_DEMO_PASSWORD='demo123'
docker compose --profile demo up -d --build --wait
```

После чего пересоздайте `training` и `engagement`, чтобы они подхватили обученные модели:

```sh
docker compose up -d --force-recreate --no-deps training engagement
```

Вход в кабинет сотрудника: `coach` / пароль из `ML_DEMO_PASSWORD`. В разделе `/staff/engagement/campaigns` отобразятся 100 клиентов с учебными группами (`Группа 1/2/3`) и прогнозами ML для клиентов с достаточной историей; у клиентов без недостаточной истории показывается прозрачный статус без выдуманных чисел.

При повторном запуске профиля `demo` сценарий идемпотентен: не дублирует пользователей, клиентов или события.

Если вместо профиля `demo` нужна отдельная модель, используйте профиль `ml-tools`:

```sh
docker compose --profile ml-tools run --rm ml-trainer python -m backend.ml.train --output /ml-models --seed 42
docker compose up -d --force-recreate --no-deps training engagement
```

При прерывании повторите все пять команд с тем же томом и паролем. На момент этой версии анкета поддерживает одну цель, `lower_body_strength`; учебные клиенты различаются по опыту, расписанию, длительности, ограничениям и истории. Часть учебных планов приостановлена, если сведения об ограничениях недостаточны. Вход сотрудника и его раздел кампаний описаны ниже.

### Сквозная приемка учебных ML-моделей

1. Обучите модели (`seed 42`) и пересоздайте `training` и `engagement`, чтобы они подхватили артефакты из тома `ml_models`:
   ```sh
   docker compose --profile ml-tools run --rm ml-trainer python -m backend.ml.train --output /ml-models --seed 42
   docker compose up -d --force-recreate --no-deps training engagement
   ```
2. Создайте сотрудника `coach` (пароль из `DEMO_PASSWORD`) и выполните seed 100 учебных клиентов командами выше (с `ML_DEMO_SEED=1`).
3. Проверьте через раздел сотрудника `/staff/engagement/campaigns`: в списке 100 клиентов, часть из них отображает учебную группу (`Группа 1/2/3`) и прогноз ML с датой и маркировкой «синтетических данных», а Clients без достаточной истории показывают `Недостаточно истории` без выдуманных чисел. Сохранённая ручная/байесова оценка риска и её источник/дата остаются отдельно от ML-прогноза.
4. Проверьте fallback: удалите любую модель из тома `ml_models`, пересоздайте `engagement` (сброс кэша загрузки моделей) — соответствующий статус становится `model_unavailable`, а вторая исправная модель продолжает работать; замены сортируются прежним способом. Восстановите модели повторным обучением и пересозданием сервисов.

Измерения на демонстрационной выборке (учебные, не претендуют на качество для реальных клиентов, `PLAN_CATALOG_SOURCE=synthetic`):
- обучение `seed 42`: silhouette ≈ 0.35, risk PR-AUC ≈ 0.76, risk Brier ≈ 0.17, replacement Hit@3 = 1.0 / NDCG@3 = 1.0;
- seed 100 клиентов: 2111 событий (посещения, тренировки, сессии, планы);
- выдача списка 100 клиентов: 87 с готовой группой и риском, 14 с недостаточной историей, 0 с `model_unavailable` при доступных моделях; один батч `history-features` на ≤100 клиентов;
- фронтенд: `npm run build` ≈ 0.35 с; браузерный тест `tests/browser/ml-demo.spec.js` — 2 сценария.

Учебный прототип ИИ-тренера спортивного клуба. Клиент заполняет анкету, получает и подтверждает план, записывает тренировку, может запросить замену упражнения, управляет настройками доставки и читает входящие сообщения. Сотрудник рассматривает запросы, подтверждает посещения, настраивает кампании вовлечённости и просматривает историю отправок.

Проект использует Vue 3, FastAPI, PostgreSQL, Redis, Celery, Mailpit, Nginx и Docker Compose. Рабочая ветка проекта — `feature/ontology-core`.

## Требования

- Git, Docker Engine и Docker Compose с командой `docker compose`.
- Для команд ниже — Bash или Zsh и `openssl`. На Windows можно использовать WSL.
- При запуске через Docker устанавливать Node.js и Python на компьютер не требуется.

## Получение и первый запуск

1. Склонируйте репозиторий и перейдите в рабочую ветку.

   ```sh
   git clone https://github.com/Solo-war/SportClubAi.git
   cd SportClubAi
   git switch feature/ontology-core
   ```

2. Создайте файл настроек.

   ```sh
   cp -n .env.example .env
   ```

   Откройте `.env` и заполните `POSTGRES_PASSWORD`, `TRAINING_DB_PASSWORD`, `ENGAGEMENT_DB_PASSWORD` и `SERVICE_KEY`. Для новой локальной базы можно получить четыре значения командами ниже и по порядку вставить их в файл.

   ```sh
   openssl rand -hex 20
   openssl rand -hex 20
   openssl rand -hex 20
   openssl rand -hex 32
   ```

   В примере уже включён учебный каталог `PLAN_CATALOG_SOURCE=synthetic`. Для демонстрации пересмотра нагрузки укажите `LOAD_ADJUSTMENT_POLICY=demo`. Вариант по умолчанию оставляет эту функцию выключенной. Для сервиса вовлечённости в `.env.example` также заданы `MAILPIT_PORT=8025`, `CLUB_TIMEZONE=Asia/Novosibirsk`, `ENGAGEMENT_BEAT_INTERVAL_SECONDS=60` и `ENGAGEMENT_RELAY_INTERVAL_SECONDS=2`.

3. Соберите и запустите сервисы.

   ```sh
   docker compose up -d --build --wait
   ```

4. Создайте учебную учётную запись клиента. Команда берёт логин и пароль из `.env`.

   ```sh
   DEMO_USERNAME="$(sed -n 's/^DEMO_USERNAME=//p' .env | tr -d '\r')" \
   DEMO_PASSWORD="$(sed -n 's/^DEMO_PASSWORD=//p' .env | tr -d '\r')" \
   docker compose exec -T -e DEMO_USERNAME -e DEMO_PASSWORD clients python -m backend.clients.seed
   ```

5. Откройте [http://127.0.0.1:5186/app/login](http://127.0.0.1:5186/app/login). В `.env.example` указаны логин `demo` и пароль `demo123`. Локальный интерфейс Mailpit для просмотра писем доступен по адресу [http://127.0.0.1:8025](http://127.0.0.1:8025).

Seed создаёт отсутствующего пользователя. Если пользователь уже существует, его пароль сохраняется. Данные PostgreSQL находятся в именованном томе Compose и сохраняются после обычной остановки.

## Работа с приложением

1. Войдите в клиентский кабинет и заполните анкету. Сохраните её как завершённую.
2. На экране профиля выберите подбор плана. Выберите вариант и подтвердите его. Действующий план доступен в «Мой план».
3. В журнале тренировок укажите фактически выполненные упражнения, дату, RPE и усталость. Запись сохраняется со ссылкой на использованную версию плана.
4. Если условия изменились, откройте текущий план и выполните повторную проверку. Для позиции можно запросить замену. При недостатке данных запрос поступает в очередь сотрудника.
5. Если включена учебная политика (`LOAD_ADJUSTMENT_POLICY=demo`), используйте в журнале кнопку «Пересмотреть нагрузку». Для актуальной записи с RPE от 8 или высокой усталостью приложение покажет учебное предложение, которое клиент подтверждает отдельно.
6. Для активного плана по умолчанию (без флага `LOAD_ADJUSTMENT_POLICY=demo` и для обоих источников каталога) доступен «Щадящий возврат после перерыва» на `/app/plans/current` → `/app/plans/new?mode=soft_return&base_plan_version_id=...` (режим `mode="soft_return"`, нечёткая модель Мамдани `mamdani_v1_rule_based`). Сервер определяет длительность перерыва по подтверждённым визитам (или запрашивает её при `needs_info` / `BREAK_DAYS_REQUIRED`), берёт недавний RPE (либо нейтральное значение `5`), масштабирует только повторения или длительность (подходы сохраняются) и проводит полную проверку ограничений и времени перед подтверждением новой версии.
7. В разделе «Сообщения» (`/app/messages`) клиент читает входящие напоминания, отмечает их прочитанными, переходит к текущему плану по кнопке действия (`Пересмотреть план`) и настраивает доставку (кабинет и email).

Вход сотрудника использует отдельную учётную запись и назначение клиента. Разделы доступны по `/staff/training/reviews`, `/staff/training/visits`, `/staff/engagement/campaigns` и `/staff/engagement/deliveries`. В интерфейсе посещений сотрудник указывает UUID назначенного клиента. При подтверждении посещения сервер сохраняет факт и событие `visit.confirmed`, а фоновый outbox-релей в `Training` доставляет его в `Engagement`. В кампаниях вовлечённости (`/staff/engagement/campaigns`) сотрудник:
- настраивает порог отсутствия (например, 14 дней), каналы (`inbox`, `email`), тексты уведомлений и просматривает аудиторию с отдельным признаком раннего OWL-сигнала (7+ дней и риск >= 0,50, не запускающего отправку до порога кампании);
- просматривает сводку назначенных клиентов через `GET /api/v1/staff/engagement/clients` (включая клиентов со статусом `no_visits_yet`, а также `active`, `sleeping` и `is_returning`, `risk_score`, `early_signal` и активные каналы);
- задаёт исходный риск (`set_prior`) и выполняет байесовское обновление риска (`bayesian_update` — `return_visit_confirmed`, `contraindication_complaint`, `custom`) через `POST /api/v1/staff/engagement/clients/{client_id}/risk` с защитой от повторного учёта одного сигнала (`409 DUPLICATE_RISK_SIGNAL`) и без изменения статуса посещаемости;
- запускает СППР подбора стратегии удержания (`POST /api/v1/staff/engagement/clients/{client_id}/recommend-strategy`) с профилями весов `balanced`, `retention_priority` и `custom` (фильтрация по доступным каналам → отсев доминируемых по Парето → взвешенная сумма → проверка чувствительности и предупреждение `close_call`), просматривает историю снимков решений (`GET /api/v1/staff/engagement/clients/{client_id}/decisions`) и подставляет предложенный черновик в форму создания кампании.

Автоматический запуск кампаний выполняют `celery-beat`, `celery-worker` и `redis`, а исходящие письма попадают в Mailpit ([http://127.0.0.1:8025](http://127.0.0.1:8025)).

Для локального демонстрационного стенда сотрудника и его назначение можно создать командой ниже после создания клиента `demo`. Она создаёт нового сотрудника `coach` с паролем из `DEMO_PASSWORD` и назначает ему клиента `demo`. В существующий аккаунт или назначения команда изменений не вносит.

```sh
DEMO_PASSWORD="$(sed -n 's/^DEMO_PASSWORD=//p' .env | tr -d '\r')" \
docker compose exec -T -e DEMO_PASSWORD clients python - <<'PY'
import os
import secrets
from sqlalchemy import select
from backend.clients.auth import Client, StaffClientAccess, password_hash
from backend.clients.db import Session

with Session.begin() as db:
    client = db.scalar(select(Client).where(Client.username == "demo", Client.role == "client"))
    if client is None:
        raise SystemExit("Сначала создайте клиента demo по инструкции выше")
    staff = db.scalar(select(Client).where(Client.username == "coach"))
    if staff is None:
        salt = secrets.token_hex(16)
        digest = password_hash(os.environ["DEMO_PASSWORD"], salt)
        staff = Client(username="coach", role="staff", password_hash=f"{salt}:{digest}")
        db.add(staff)
        db.flush()
    if staff.role != "staff":
        raise SystemExit("Учётная запись coach уже существует с другой ролью")
    if db.get(StaffClientAccess, (staff.id, client.id)) is None:
        db.add(StaffClientAccess(staff_id=staff.id, client_id=client.id))
    print(f"Сотрудник coach назначен клиенту demo. UUID клиента: {client.id}")
PY
```

Откройте форму входа и войдите как `coach`. Если сотрудник уже существовал, используется его прежний пароль.

Учебная политика пересмотра анализирует последнюю запись текущей версии за семь дней. Она предлагает уменьшить длительность или число повторений записанных упражнений на 20% с округлением вниз и минимумом 1. Эти параметры предназначены для учебного сценария и ожидают утверждения предметным экспертом для рабочих данных.

## Остановка и обновление

Остановить контейнеры с сохранением данных можно командой:

```sh
docker compose down
```

Чтобы получить обновления текущей ветки и пересобрать проект:

```sh
git pull --ff-only
docker compose up -d --build --wait
docker compose up -d --no-deps --force-recreate gateway
```

Сохраняйте имя Compose-проекта, файл `.env` и том PostgreSQL. Пароли существующей базы должны совпадать с первоначальными. Команды, удаляющие тома, стирают локальные данные. Миграции выполняются при запуске сервисов: Training `0007` сохраняет прежнюю историю (возврат к `0006` блокируется при наличии сохранённых расчётов пересмотра нагрузки), `0008` добавляет состояние доставки `outbox_events`, `0009` добавляет `soft_return_snapshot` и ограничения режима `soft_return` в `plan_requests` (возврат к `0008` блокируется при наличии запросов `soft_return`), а Engagement применяет миграции `0001` и `0002` (статусы и метаданные риска в `activity_summaries`, таблицы `risk_updates` и `retention_decisions`) в базе `engagement_db`.

Если требуется пересобрать только Vue:

```sh
docker compose run --rm --no-deps --build frontend-build
```

После изменения `LOAD_ADJUSTMENT_POLICY` пересоздайте Training и шлюз:

```sh
docker compose up -d --build --wait training
docker compose up -d --no-deps --force-recreate gateway
```

По умолчанию приложение слушает только `127.0.0.1:5186`. Для другого локального порта задайте `WEB_PORT` и соответствующий `PUBLIC_ORIGIN` в `.env`. Для HTTPS за внешним прокси задайте публичный origin и `COOKIE_SECURE=true`.

## Проверки

Для тестов на компьютере дополнительно нужны Python 3.12 и Node.js версии, указанной в `package.json`. Создайте отдельный тестовый Compose-проект и порт. Переменные паролей берутся из `.env`.

```sh
export TEST_COMPOSE_PROJECT=sportclubai-questionnaire-test
export WEB_PORT=5188
export TEST_ORIGIN=http://127.0.0.1:5188
export PUBLIC_ORIGIN="$TEST_ORIGIN"
export DEMO_PASSWORD="$(sed -n 's/^DEMO_PASSWORD=//p' .env | tr -d '\r')"
docker compose -p "$TEST_COMPOSE_PROJECT" up -d --build --wait
python3 -m venv .venv
. .venv/bin/activate
python -m pip install './backend[test,catalog,engagement]'
python -m pytest backend/tests -q -rs
npm ci
npx playwright install chromium
npx playwright test
npm run build
docker compose -p "$TEST_COMPOSE_PROJECT" down
```

Для специального сквозного теста пересмотра нагрузки используйте отдельное имя проекта `sportclubai-load-test`, порт `5193`, `PLAN_CATALOG_SOURCE=synthetic` и `LOAD_ADJUSTMENT_POLICY=demo`, затем запустите `npx playwright test tests/browser/load-adjustment-live.spec.js --workers=1`. Для теста журнала и посещений предусмотрен проект `sportclubai-workout-test` и файл `tests/browser/workout-visits-live.spec.js`.

Для сквозной проверки сервиса вовлечённости (`A09`–`A11`), интеллектуального удержания, СППР и `soft_return` (срез 3.5), outbox-релея, Celery Beat/Worker, Redis и Mailpit используйте отдельный проект `sportclubai-engagement-test`, порт `5194` и порт Mailpit `8026` (без переменной `MAILPIT_ORIGIN` модульные проверки `test_engagement_*.py`, `test_mamdani_and_soft_return.py` и `test_slice35_contracts.py` работают автономно, а `test_engagement_live.py`, `test_retention_intelligence_live.py` и `engagement-live.spec.js` пропускаются; браузерные тесты с моками для СППР и щадящего возврата — `tests/browser/retention-dss.spec.js` и `tests/browser/soft-return.spec.js`):

```sh
export TEST_COMPOSE_PROJECT=sportclubai-engagement-test
export WEB_PORT=5194
export TEST_ORIGIN=http://127.0.0.1:5194
export PUBLIC_ORIGIN="$TEST_ORIGIN"
export MAILPIT_PORT=8026
export MAILPIT_ORIGIN=http://127.0.0.1:8026
export PLAN_CATALOG_SOURCE=synthetic
export DEMO_PASSWORD="$(sed -n 's/^DEMO_PASSWORD=//p' .env | tr -d '\r')"
docker compose -p "$TEST_COMPOSE_PROJECT" up -d --build --wait
python -m pytest backend/tests/test_engagement_live.py backend/tests/test_retention_intelligence_live.py -v -rs
npx playwright test tests/browser/engagement-live.spec.js --workers=1
npm run build
docker compose -p "$TEST_COMPOSE_PROJECT" down -v
```

Полный вывод OWL через Pellet проверяется отдельно в образе с JRE:

```sh
docker build --target ontology-verifier -f backend/Dockerfile -t sportclubai-ontology-verifier .
docker run --rm sportclubai-ontology-verifier python -m pytest -p no:cacheprovider backend/tests/test_ontology_reasoning.py -q -rs
```

## Документы проекта

- [Архитектура и границы сервисов](AI_Trainer_Implementation_Context_Consolidated/docs/project/ARCHITECTURE.md)
- [Продуктовые сценарии](AI_Trainer_Implementation_Context_Consolidated/docs/project/PRODUCT.md)
- [Состояние проекта на 11 декабря 2026 года](docs/project/2026-12-11-project-status.md)
- [Академический отчёт СПИИ 2.2](AI_Trainer_Implementation_Context_Consolidated/docs/reference/SPII_Unified_Report_and_Concept_v2_2.md)
- [Правила для разработчиков и агентов](AI_Trainer_Implementation_Context_Consolidated/AGENTS.md)
