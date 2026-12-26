# SportClubAI

## Учебные модели машинного обучения

В демонстрации модели обучаются исключительно на синтетических данных. K-Means показывает сотруднику поведенческую группу, логистическая регрессия — оценку риска отсутствия посещения в течение 30 дней, а третья модель сортирует допущенные варианты замены. Это учебные показатели, их качество для настоящих клиентов не проверено. Проверки противопоказаний и остальные обязательные ограничения действуют до и после ранжирования. OWL-каталог и синтетический режим — разные источники; `PLAN_CATALOG_SOURCE=synthetic` не означает использование OWL в рантайме каталога.

### Запуск учебного стенда

После настройки `.env` задайте отдельный пароль для учебных пользователей и запустите:

```sh
export ML_DEMO_PASSWORD='<задайте пароль>'
./scripts/start-demo.sh
```

Сценарий запускает сервисы, дожидается создания 100 учебных клиентов и моделей, затем перезапускает сервисы с моделями. Если сотрудник `coach` создан сценарием, его пароль — заданный `ML_DEMO_PASSWORD`; у существующего `coach` сохраняется прежний пароль. Список клиентов — `/staff/engagement/campaigns`.

Манифест сохраняется в отдельном томе `demo_manifest`: при повторном запуске используйте те же `.env`, `SERVICE_KEY`, имя Compose-проекта и пароль. Существующие аккаунты и пароли не перезаписываются. Если старый стенд содержит учебный seed без проверяемого манифеста, или подпись и параметры не совпадают, инициализация останавливается; сохраните тома и разберите конфликт, не удаляя данные ради успешного запуска. Пароль в манифест не записывается.

Модели хранятся в томе `ml_models`; при недоступности модели замены сортируются прежним способом, группа показывается как недоступная, а риск — по сохранённому значению либо как недоступный. Для отдельного ручного обучения доверенных артефактов:

```sh
docker compose --profile ml-tools run --rm ml-trainer python -m backend.ml.train --output /ml-models --seed 42
docker compose up -d --force-recreate --no-deps training engagement
```

Синтетический каталог содержит учебные упражнения для целей силы нижней части тела и кардиовыносливости, расписания на 1, 2 и 3 занятия в неделю, три уровня и разные наборы инвентаря и ограничений. При недостаточных данных требуется проверка. Модельный прогноз не запускает кампании: их отправка управляется действующими правилами и настройками. Учебные метрики не подтверждают качество на реальных клиентах. Производственные дополнение OWL-каталога и шаблоны требуют утверждённых источников и экспертной проверки. Синтетический режим сам по себе не использует OWL для каталога.

Отдельный учебный OWL-стенд запускается командой `./scripts/start-owl-demo.sh` и доступен на `http://127.0.0.1:5488`. Он использует настоящую онтологию и учебные шаблоны; при недостающих сведениях требуется проверка специалистом. Это учебная демонстрация, а не утверждённый медицинский каталог.

После запуска создайте клиента именно в этом стенде и войдите с указанными логином и паролем:

```sh
export DEMO_USERNAME=owl-demo
export DEMO_PASSWORD='<задайте пароль>'
docker compose -p sportclubai-owl-demo -f compose.yaml -f compose.owl-demo.yaml exec -T \
  -e DEMO_USERNAME -e DEMO_PASSWORD clients python -m backend.clients.seed
```

Если клиент уже существует, его прежний пароль сохраняется.

Учебные упражнения и разметка замен созданы для демонстрации. Применение внешних данных требует проверки лицензий и источников. Сведения о текущей приёмке, ограничениях Android и измерениях качества приведены в итоговом отчёте аудита.

Учебный прототип ИИ-тренера спортивного клуба. Администратор создаёт и блокирует учётные записи, управляет назначениями тренеров и общеклубными кампаниями. Клиент заполняет анкету, получает и подтверждает план, записывает тренировку, может запросить замену упражнения, управляет настройками доставки и читает входящие сообщения. Сотрудник рассматривает запросы, подтверждает посещения, настраивает кампании вовлечённости и просматривает историю отправок.

Проект использует Vue 3, FastAPI, PostgreSQL, Redis, Celery, Mailpit, Nginx и Docker Compose. Рабочая ветка зависит от используемой рабочей копии.

## Требования

- Git, Docker Engine и Docker Compose с командой `docker compose`.
- Для команд ниже — Bash или Zsh и `openssl`. На Windows можно использовать WSL.
- При запуске через Docker устанавливать Node.js и Python на компьютер не требуется.

## Получение и первый запуск

1. Склонируйте репозиторий и перейдите в рабочую ветку.

   ```sh
   git clone https://github.com/Solo-war/SportClubAi.git
   cd SportClubAi
   # Перейдите в согласованную ветку проекта.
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
- запускает СППР подбора стратегии удержания (`POST /api/v1/staff/engagement/clients/{client_id}/recommend-strategy`): в интерфейсе доступны профили весов `balanced` и `retention_priority` (фильтрация по доступным каналам → отсев доминируемых по Парето → взвешенная сумма → проверка чувствительности и предупреждение `close_call`) и подстановка предложенного черновика в форму создания кампании; произвольные веса (`custom`) и просмотр истории снимков решений (`GET /api/v1/staff/engagement/clients/{client_id}/decisions`) доступны через API.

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

Для локальной приёмки нужны Python 3.12, Node.js версии из `package.json`, Docker Compose и Chromium для Playwright. Установите зависимости в рабочей копии.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install './backend[test,catalog,engagement,ml]'
npm ci
npx playwright install chromium
```

Сценарий `check-isolated-stack.sh` создаёт новый синтетический Compose-проект с уникальными портами и секретами, проверяет метки томов, передаёт одинаковые настройки проверкам и после завершения удаляет созданные ресурсы. Имя уже существующего проекта отклоняется. Проверки можно запускать по одному файлу или целым набором.

```sh
./scripts/check-isolated-stack.sh .venv/bin/python -m pytest backend/tests -q -rs
./scripts/check-isolated-stack.sh npx playwright test --workers=1
npm run build
```

Долгие проверки инициализации учебного набора создают собственные изолированные проекты. Запустите их отдельно.

```sh
RUN_ML_SEED_TEST=1 .venv/bin/python -m pytest backend/tests/test_ml_demo_seed.py -q -rs
./scripts/check-isolated-stack.sh sh -ec './scripts/start-demo.sh; ./scripts/start-demo.sh'
RUN_LOGIN_RATE_LIMIT_TEST=1 ./scripts/check-isolated-stack.sh .venv/bin/python -m pytest backend/tests/test_auth.py -k login_rate_limit -q
```

Полный вывод OWL через Pellet проверяется в образе с JRE.

```sh
docker build --build-arg INSTALL_ONTOLOGY=true --target ontology-verifier -f backend/Dockerfile -t sportclubai-ontology-verifier .
docker run --rm sportclubai-ontology-verifier python -m pytest -p no:cacheprovider backend/tests/test_ontology_reasoning.py -q -rs
```

## Учётные записи и Android

Администратор создаётся отдельной командой после запуска локального стенда. Используйте уникальный пароль, переданный через окружение.

```sh
export ADMIN_USERNAME=admin
read -rs ADMIN_PASSWORD
export ADMIN_PASSWORD
docker compose exec -T -e ADMIN_USERNAME -e ADMIN_PASSWORD clients python -m backend.clients.admin_api
unset ADMIN_PASSWORD
```

Вход выполняется через `/app/login`. Кабинет администратора `/admin/accounts` позволяет создавать и блокировать клиентов и тренеров, менять пароли и назначать клиентов. Общеклубные кампании доступны в `/admin/campaigns`, тренеры видят свои кампании и назначенных клиентов. Старые кампании с неизвестным владельцем приостанавливаются до явного назначения области администратором.

Инструкции по [Android WebView и Health Connect](docs/deploy/android.md) описывают локальную сборку и необходимый HTTPS-адрес. Клиент видит свои импортированные записи, может дать и отозвать согласие и удалить записи в журнале тренировок. Внешняя активность хранится отдельно от клубных визитов и выполненных назначений.

## Документы проекта

- [Статус завершения аудита и матрица приёмки (19 декабря 2026)](docs/project/2026-12-18-audit-completion-status.md)
- [Отчёт оценки учебных ML-моделей, Мамдани и Байеса](docs/project/ml-evaluation.md)
- [Замеры производительности удержания (100 и 1 000 клиентов)](docs/project/performance.md)
- [Комплект передачи и отложенные этапы](docs/project/release-checklist.md)
- [Архитектура и границы сервисов](AI_Trainer_Implementation_Context_Consolidated/docs/project/ARCHITECTURE.md)
- [Продуктовые сценарии](AI_Trainer_Implementation_Context_Consolidated/docs/project/PRODUCT.md)
- [Состояние проекта на 11 декабря 2026 года](docs/project/2026-12-11-project-status.md)
- [Академический отчёт СПИИ 2.2](AI_Trainer_Implementation_Context_Consolidated/docs/reference/SPII_Unified_Report_and_Concept_v2_2.md)
- [Правила для разработчиков и агентов](AI_Trainer_Implementation_Context_Consolidated/AGENTS.md)
