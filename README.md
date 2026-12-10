# SportClubAI

Учебный клиентский кабинет на Vue и сервисы FastAPI. Первый серверный сценарий включает вход, черновик анкеты и тренировочный профиль.

## Локальный запуск

Из корня репозитория выполните:

```sh
npm ci
npm run build
export POSTGRES_PASSWORD="$(openssl rand -hex 20)"
export SERVICE_KEY="$(openssl rand -hex 32)"
export TRAINING_DB_PASSWORD="$(openssl rand -hex 20)"
export PLAN_CATALOG_SOURCE=synthetic
export DEMO_PASSWORD="$(openssl rand -hex 16)"
docker compose up -d --build --wait
docker compose exec -T -e DEMO_PASSWORD clients python -m backend.clients.seed
```

Откройте [http://127.0.0.1:5186/app/login](http://127.0.0.1:5186/app/login). Логин — `demo`, пароль — значение `DEMO_PASSWORD`. Запишите значения переменных для следующих запусков с тем же томом PostgreSQL. Скрипт засева создаёт отсутствующий аккаунт и сохраняет пароль существующего. Для другого учебного аккаунта передайте также `DEMO_USERNAME`.

Для разработки можно указать `PUBLIC_ORIGIN=http://127.0.0.1:5186,http://localhost:5173` при запуске Compose и открыть URL, который выводит `npm run dev`. Если Vite выбрал другой порт, укажите его origin. Для HTTPS за внешним прокси задайте точный `PUBLIC_ORIGIN` и `COOKIE_SECURE=true`.

На `/app` доступны учебные карточки выбора плана. Подбор из профиля использует учебные фикстуры в `backend/demo/fixtures.json`. Без `PLAN_CATALOG_SOURCE=synthetic` API подбора отвечает `503 CATALOG_UNAVAILABLE`.

При обновлении с версии анкеты сохраните прежний `POSTGRES_PASSWORD` для существующего тома. Задайте новый `TRAINING_DB_PASSWORD` один раз и сохраните его для повторных запусков. Сервис `training-db-init` создаёт отдельную роль и базу `training_db`, а миграции выполняет Training. Том анкет при обновлении сохраняется.

## Проверка

Используйте отдельный Compose-проект с отдельным томом. Сборка Vue должна быть готова до запуска Nginx.

```sh
export TEST_COMPOSE_PROJECT=sportclubai-questionnaire-test
export WEB_PORT=5188
export TEST_ORIGIN=http://127.0.0.1:5188
export PUBLIC_ORIGIN="$TEST_ORIGIN"
docker compose -p "$TEST_COMPOSE_PROJECT" up -d --build --wait
python -m pip install './backend[test]'
python -m pytest backend/tests -q
npx playwright install chromium
npx playwright test
docker compose -p "$TEST_COMPOSE_PROJECT" down
```

Тесты создают отдельные учётные записи в тестовом томе. Для установленного Chromium можно задать `CHROMIUM_PATH`. API-тесты проверяют вход, справочники, валидацию, ревизии и конкурентное сохранение. Браузерный сценарий проходит реальный путь через Nginx, FastAPI и PostgreSQL.

Сценарий подбора проверяет исходный порядок 25/35 минут, смену порядка при предпочтении 35 минут, восстановление результата и одну ручную задачу для двух расчётов с лимитом 20 минут.

## Подтверждение и текущий план

Реализация находится в ветке `feature/plan-publication` в папке `SportClubAI-plan-generation`. Из завершённого профиля откройте подбор, выберите вариант и нажмите «Подтвердить план». Результат доступен по `/app/plans/current`.

Публикация создаёт первую версию. После изменения анкеты экран сохраняет состав и предлагает повторную проверку перед выполнением. Известный конфликт приостанавливает версию. Для последующей замены предусмотрен следующий срез.

При обновлении используйте прежние значения переменных окружения и тот же Compose project name. Training применяет миграцию `0002` к своей базе, сохраняя прежние расчёты и анкеты. Перед запуском Nginx выполните `npm run build`. Для проверки используются дополнительные сценарии S08/S09/S11/S14/S16/S17/S20. Публичный POST подтверждения поддерживает `Idempotency-Key`, точный повтор возвращает прежнюю версию.

Проверка API включает реальные гонки PostgreSQL, откат публикации при ошибке до commit, проверку принадлежности UUID, недоступность зависимостей и защиту от перезаписи новой проверки запоздалым результатом. Playwright проходит путь до опубликованного плана и восстановление допуска после изменения условий.
