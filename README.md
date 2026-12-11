# SportClubAI

Учебный клиентский кабинет на Vue и сервисы FastAPI. Первый серверный сценарий включает вход, черновик анкеты и тренировочный профиль.

## Запуск через Docker Compose

Нужны Docker Engine и Compose plugin. Node.js и локальная сборка фронтенда для запуска не требуются. Команды ниже рассчитаны на Bash или Zsh в корне репозитория. При первом запуске нового проекта создайте файл окружения:

```sh
test -e .env || cp .env.example .env
```

Откройте `.env` и задайте непустые значения `POSTGRES_PASSWORD`, `TRAINING_DB_PASSWORD` и `SERVICE_KEY`. Учебный аккаунт уже указан: `DEMO_USERNAME=demo`, `DEMO_PASSWORD=demo123`. Для **нового** тома сгенерируйте секреты БД и сервисов один раз и сохраните в `.env`. Если база уже запускалась, перенесите её прежние пароли в этот файл: новый `POSTGRES_PASSWORD` не откроет существующий том. Для паролей БД подходят hex-значения без URL-спецсимволов:

```sh
openssl rand -hex 20
openssl rand -hex 20
openssl rand -hex 32
```

Перенесите результаты по порядку в три пустых поля. `PLAN_CATALOG_SOURCE=synthetic` уже задан в примере и включает учебный каталог планов.

Запустите приложение:

```sh
docker compose up -d --build --wait && DEMO_USERNAME="$(sed -n 's/^DEMO_USERNAME=//p' .env | tr -d '\r')" DEMO_PASSWORD="$(sed -n 's/^DEMO_PASSWORD=//p' .env | tr -d '\r')" docker compose exec -T -e DEMO_USERNAME -e DEMO_PASSWORD clients python -m backend.clients.seed
```

Откройте [http://127.0.0.1:5186/app/login](http://127.0.0.1:5186/app/login). Логин — `demo`, пароль — `demo123`. Seed создаёт отсутствующий аккаунт; при повторном запуске пароль существующего пользователя сохраняется. Если `demo` уже был создан с другим паролем, пароль `demo123` для него не включится автоматически.

Сборщик `frontend-build` компилирует Vue в именованный том `frontend_dist`, а `gateway` раздаёт его только для чтения. Поэтому чистый первый запуск выполняется одной командой Compose и не зависит от локальных `node_modules` или `dist`.

### Настройки адреса

По умолчанию сайт привязан к `127.0.0.1:5186`. Чтобы изменить порт, задайте `WEB_PORT` и соответствующий `PUBLIC_ORIGIN` в `.env` и открывайте адрес с этим портом. Для локального Vite режима разработки добавьте адрес Vite к списку `PUBLIC_ORIGIN`, например `http://127.0.0.1:5186,http://localhost:5173`. Для HTTPS за внешним прокси задайте точный публичный `PUBLIC_ORIGIN` и `COOKIE_SECURE=true`.

Для отдельного режима разработки Vue установите зависимости на хосте и запустите Vite: `npm ci`, затем `npm run dev`. Этот режим не требуется для запуска через Compose.

На `/app` доступны учебные карточки выбора плана. Подбор из профиля использует фикстуры `backend/demo/fixtures.json`. Без `PLAN_CATALOG_SOURCE=synthetic` API подбора отвечает `503 CATALOG_UNAVAILABLE`.

### Обновление

После изменения Vue приложения пересоберите содержимое `frontend_dist`:

```sh
docker compose run --rm --no-deps --build frontend-build
```

Команда должна завершиться с кодом 0. Nginx сразу раздаёт новую сборку из тома. Проверьте HTML и ссылку на его JavaScript:

```sh
html="$(curl -fsS http://127.0.0.1:5186/app/login)"
asset="$(printf '%s\n' "$html" | sed -n 's/.*src="\(\/assets\/[^\"]*\.js\)".*/\1/p')"
test -n "$asset" && curl -fsSI "http://127.0.0.1:5186$asset" | grep -iq '^content-type: application/javascript'
```

Если вы изменили `WEB_PORT`, подставьте его в адреса проверки. При ошибке сборки прежняя версия сайта остаётся доступной.

После изменения API пересоберите и обновите серверные сервисы; gateway пересоздаётся после готовности сервисов:

```sh
docker compose up -d --build --wait clients catalog training && docker compose up -d --no-deps --force-recreate gateway
```

При обновлениях сохраняйте прежнее имя Compose project, файл `.env` и том PostgreSQL. Для существующего тома обязательно оставьте прежний `POSTGRES_PASSWORD`. `TRAINING_DB_PASSWORD` задайте один раз и сохраните для повторных запусков. Сервис `training-db-init` создаёт отдельную роль и базу `training_db`, а миграции выполняет Training. Том анкет и сохранённые планы сохраняются.

## Проверки

Для интеграционных проверок используйте отдельное имя Compose проекта и порт, чтобы не затронуть обычные данные:

```sh
export TEST_COMPOSE_PROJECT=sportclubai-questionnaire-test
export WEB_PORT=5188
export TEST_ORIGIN=http://127.0.0.1:5188
export PUBLIC_ORIGIN="$TEST_ORIGIN"
export DEMO_PASSWORD="$(sed -n 's/^DEMO_PASSWORD=//p' .env | tr -d '\r')"
docker compose -p "$TEST_COMPOSE_PROJECT" up -d --build --wait
python3 -m venv .venv
. .venv/bin/activate
python -m pip install './backend[test]'
python -m pytest backend/tests -q
npm ci
npx playwright install chromium
npx playwright test
docker compose -p "$TEST_COMPOSE_PROJECT" down
```

Для этих дополнительных проверок на хосте нужны Python 3 с `venv` и Node.js с npm; обычный запуск сайта обходится без них. Compose подхватывает параметры из `.env` и переменные оболочки. Отдельное имя проекта изолирует тестовые тома от обычных данных; пароли остаются из `.env`. `DEMO_PASSWORD` передаётся браузерным сценариям из `.env`. Тесты создают отдельные учётные записи в тестовом томе. Для уже установленного Chromium можно задать `CHROMIUM_PATH`. API-тесты проверяют вход, справочники, валидацию, ревизии и конкурентное сохранение. Браузерный сценарий проходит реальный путь через Nginx, FastAPI и PostgreSQL.

Сценарий подбора проверяет исходный порядок 25/35 минут, смену порядка при предпочтении 35 минут, восстановление результата и одну ручную задачу для двух расчётов с лимитом 20 минут.

## Подтверждение и текущий план

Из завершённого профиля откройте подбор, выберите вариант и нажмите «Подтвердить план». Результат доступен по `/app/plans/current`.

Публикация создаёт первую версию. После изменения анкеты экран сохраняет состав и предлагает повторную проверку перед выполнением. Известный конфликт приостанавливает версию. Для последующей замены предусмотрен следующий срез.

Публичный POST подтверждения поддерживает `Idempotency-Key`; точный повтор возвращает прежнюю версию. Проверки API включают реальные гонки PostgreSQL, откат публикации при ошибке до commit, проверку принадлежности UUID, недоступность зависимостей и защиту от перезаписи новой проверки запоздалым результатом. Playwright проходит путь до опубликованного плана и восстановление допуска после изменения условий.

## Журнал тренировок и посещения

Клиент открывает «Журнал тренировок» из текущего плана или по `/app/workouts`. Запись хранит фактические результаты упражнений, обратную связь и использованную версию плана. Сотрудник работает с назначенными клиентами в `/staff/training/visits`. Подтверждение визита сохраняет событие `visit.confirmed` в той же транзакции. Миграции Training `0005` и `0006` применяются при запуске сервиса.

Для отдельного сквозного прогона установите зависимости и настройте `.env` по инструкциям выше. Используйте отдельный Compose-проект с синтетическими данными:

```sh
export TEST_COMPOSE_PROJECT=sportclubai-workout-test
export WEB_PORT=5191
export TEST_ORIGIN=http://127.0.0.1:5191
export PUBLIC_ORIGIN="$TEST_ORIGIN"
export PLAN_CATALOG_SOURCE=synthetic
export DEMO_PASSWORD="$(sed -n 's/^DEMO_PASSWORD=//p' .env | tr -d '\r')"
docker compose -p "$TEST_COMPOSE_PROJECT" up -d --build --wait
npx playwright test tests/browser/workout-visits-live.spec.js --workers=1
docker compose -p "$TEST_COMPOSE_PROJECT" down
```

Сценарий создаёт отдельные тестовые учётные записи, проверяет сохранение тренировки через браузер, полномочия сотрудника и соответствие визитов исходящим событиям в PostgreSQL. Эффекты рассылок и доставки события проверяются на следующем этапе.

Приёмка среза подтвердила 157 серверных и 46 браузерных проверок, включая сквозной сценарий журнала и визитов. Сквозная замена плана прошла в отдельном Compose-проекте. Три проверки OWL/Pellet прошли в контейнере с JRE. На тестовой БД миграции `0004` → `0006` сохранили идентификаторы и статусы двух версий опубликованного плана.
