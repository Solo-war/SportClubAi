# Local Compose Frontend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Запустить веб-кабинет и API локально одной командой Docker Compose без Node.js, npm и собранного `dist` на хосте.

**Architecture:** Одноразовый `frontend-build` собирает Vue внутри контейнера, публикует результат в `frontend_dist` и заменяет `index.html` после остальных файлов. Nginx монтирует том для чтения, ждёт успешного завершения сборщика при первом запуске и использует существующие маршруты SPA и API.

**Tech Stack:** Docker Compose, Node.js 24 LTS, npm, Vite, Vue 3, POSIX shell, Nginx, PostgreSQL 16, Playwright.

**Spec:** [Локальный запуск веб-прототипа в Docker Compose](../specs/2026-12-11-local-compose-frontend-design.md)

## Global Constraints

- Локальный кабинет — `http://127.0.0.1:5186/app`. Сохранить привязку `127.0.0.1:${WEB_PORT:-5186}:80` и значение `PUBLIC_ORIGIN` по умолчанию.
- Сохранить маршруты `/app`, `/api/v1` и закрытый доступ к `/internal/` через gateway. Nginx остаётся единой точкой входа.
- Состав — PostgreSQL, `clients`, `catalog`, `training`, `frontend-build` и `gateway`. Android, публичный HTTPS и сервис вовлечённости за пределами задачи.
- Версии Node.js по `package.json` — `^22.18.0 || >=24.12.0`. Устанавливать зависимости командой `npm ci`.
- Сохранить том `clients_data`, роли и базы `clients_db` и `training_db`. При штатном обновлении использовать прежнее имя Compose-проекта и те же пароли. Команда `down -v` для штатного обновления исключена.
- Проверки с изменёнными файлами, CRLF и искусственными ошибками запускать на копии исходников и в отдельных Compose-проектах с отдельными томами. В текущей среде заняты 5186 и 5187. Для теста выбрать свободный порт, например 5188, и задать совпадающие `WEB_PORT`, `PUBLIC_ORIGIN` и `TEST_ORIGIN`.

## Review Focus

- Успешная повторная сборка меняет HTML и ссылки на assets. Старые хешированные assets остаются доступными для открытых вкладок.
- Ошибка компиляции в новом проекте блокирует запуск gateway. В работающем проекте ошибка сохраняет загружавшийся ранее HTML и его assets.
- Ошибка записи в том возвращает ненулевой статус. Работающий сайт продолжает использовать прежний `index.html`.
- CRLF в существующей копии инициализатора не мешает создать базы и роли. Повторный запуск оставляет прежние записи и доступ к базам.
- После пересоздания API и gateway запросы снова доходят до обоих публичных сервисов, а внутренний маршрут возвращает 404.

---

## Файлы и порядок работы

| Файл | Ответственность |
| --- | --- |
| `infra/frontend/Dockerfile` | Образ сборщика, установка npm-зависимостей и копирование входов Vite |
| `infra/frontend/publish.sh` | Сборка во временный каталог и публикация в общий том |
| `.dockerignore` | Исключения для общего корневого контекста Dockerfile сборщика и `backend/Dockerfile` |
| `compose.yaml` | Сервисы, общие тома, зависимости, нормализация CRLF при инициализации PostgreSQL |
| `.gitattributes` | LF для скриптов инициализации и публикации |
| `.env.example`, `.gitignore`, `README.md` | Первичная настройка, обновление, тестирование и сохранение секретов |
| `infra/nginx/default.conf`, `infra/postgres/init-training.sh` | Действующие маршруты и SQL, используемые в проверках |
| `tests/browser/plan-publication-live.spec.js` | Действующий браузерный сценарий входа, анкеты, публикации и восстановления допуска |

План — GPT-6.2 Sol / Medium. Основной исполнитель использует `superpowers:executing-plans` и последовательно интегрирует изменения общих файлов. После фиксации интерфейсов GPT-6 Luna / Medium может выполнить задачу 1, пока основной исполнитель подготавливает изменения и проверки задачи 2. Итоговый прогон задачи 2 зависит от задачи 1. После прохождения задачи 2 задачи 3 и 4 независимы. За проверки отвечает GPT-6 Luna / Medium, за документацию — GPT-6 Luna / Low. GPT-6.2 Sol / High независимо проверяет итоговые изменения и результаты после задач 1–4.

### Задача 1. Сборка Vue и публикация результата

**Файлы:** создать `infra/frontend/Dockerfile`, `infra/frontend/publish.sh`, `.dockerignore`.

**Интерфейсы:** корневой контекст `.`; рабочий каталог образа `/app`; вход `/usr/local/bin/publish-frontend`; единственный выход `/frontend-dist`, смонтированный для записи. Код 0 означает опубликованный `/frontend-dist/index.html`; ненулевой код сообщает об ошибке сборки или записи.

- [ ] Подготовить проверку образа в копии исходников. Положить маркеры в локальные `dist/host-only`, `node_modules/host-only`, `.env`, `.env.local` и `test-results/host-only`. Для проверки контекста использовать временный Dockerfile с `COPY . /probe/` и проверкой отсутствия этих путей и `.git`. Для образа сборщика выполнить `docker build -f infra/frontend/Dockerfile -t sportclubai-frontend-build-test .`, затем запустить его через `docker run --rm --mount type=volume,source=SPORTCLUBAI_TEST_VOLUME,target=/frontend-dist sportclubai-frontend-build-test`, подставив уникальное имя тестового тома. Проверить наличие HTML и файлов по указанным в нём путям `/assets/`, отсутствие маркеров и размещение `favicon.ico` рядом с HTML.
- [ ] Выполнить RED. Исходный контекст содержит файлы-маркеры, а Dockerfile сборщика отсутствует.
- [ ] Создать Dockerfile на `node:24-alpine`. Скопировать `package.json` и `package-lock.json`, выполнить `npm ci`, затем скопировать `index.html`, `vite.config.js`, `jsconfig.json`, `src/`, `public/` и скрипт публикации. Запускать скрипт через `sh`. Корневая `.dockerignore` должна исключать `.git`, `.env`, `.env.*`, `*.local`, `node_modules`, `dist`, `dist-ssr`, `test-results`, `playwright-report`, `coverage`, `.pytest_cache` и `__pycache__`, включая вложенные копии.
- [ ] Реализовать `publish.sh` с `set -eu`. Создать пустой временный каталог вне тома, выполнить `npm run build -- --outDir "$staging"` и проверить выходной `index.html` перед первой записью в том. Скопировать результат в скрытый временный каталог в самом томе. Перенести готовые assets и прочие публичные файлы в раздаваемое дерево без удаления прежних хешированных файлов, используя переименование в томе. Последним переименовать подготовленный `index.html` поверх текущего. На выходе убрать временные каталоги этого запуска.
- [ ] Выполнить GREEN. Повторить проверки контекста и образа. С тем же томом запустить сборщик через `--entrypoint sh` с командой `-ec 'printf "\\nconst = ;\\n" >> /app/src/main.js; exec sh /usr/local/bin/publish-frontend'`, затем запустить исправный образ с этим же томом в режиме `readonly`. Ожидать ненулевой код для обоих запусков и прежние контрольные суммы HTML и его assets после каждого сбоя.
- [ ] Зафиксировать файлы сборщика и корневую `.dockerignore` отдельно от интеграции Compose.

### Задача 2. Граф Compose и инициализация PostgreSQL

**Файлы:** изменить `compose.yaml`, создать `.gitattributes`. Для проверки использовать `infra/postgres/init-training.sh` и `infra/nginx/default.conf`.

**Интерфейсы:** `frontend-build` монтирует `frontend_dist` в `/frontend-dist`. `gateway` монтирует `frontend_dist` в `/usr/share/nginx/html` только для чтения, сохраняет bind mount конфигурации и зависимости от `clients` и `training`. `training-db-init` читает `/init-training.sh` и использует прежние параметры подключения.

- [ ] Подготовить чистую копию без локального `dist` и `node_modules`. Задать одноразовые стабильные тестовые пароли и проект. Использовать второй чистый проект и CRLF-копию `init-training.sh`, подключённую как `/init-training.sh` через временное Compose-переопределение. Проверки — `docker compose config --quiet`, `docker compose up -d --build --wait`, успешное завершение одноразовых задач и HTTP 200 на `/app/login`.
- [ ] Выполнить RED до изменения Compose. Исходный gateway требует отсутствующий каталог `./dist`; исходный `sh /init-training.sh` завершается ошибкой на CRLF-копии.
- [ ] Добавить сервис `frontend-build` с `build.context: .`, `build.dockerfile: infra/frontend/Dockerfile` и монтированием `frontend_dist:/frontend-dist`. Объявить `frontend_dist` рядом с `clients_data`. Заменить монтирование `./dist` в gateway на длинную запись типа `volume` с `read_only: true` и `volume.nocopy: true`, чтобы том заполнял сборщик. В `gateway.depends_on` задать `frontend-build.condition: service_completed_successfully` и перенести прежние зависимости `clients` и `training` в формат с `condition: service_started`. Маршруты Nginx уже заданы в `infra/nginx/default.conf`.
- [ ] Добавить `eol=lf` для `infra/postgres/init-training.sh` и `infra/frontend/publish.sh` в `.gitattributes`. В команде `training-db-init` создать временный файл, удалить CR из смонтированного скрипта через `tr -d '\r'` с записью в этот файл и затем выполнить его через `sh`. Использовать `sh -ec`, очистку через `trap` и экранировать ссылки на shell-переменные как `$$` в Compose. SQL и порядок готовности сервисов PostgreSQL сохраняются.
- [ ] Выполнить GREEN для LF и CRLF. Проверить `git check-attr eol -- infra/postgres/init-training.sh infra/frontend/publish.sh`. Убедиться, что `git diff` не содержит правок SQL, `docker compose ps -a` показывает завершение обоих одноразовых контейнеров с кодом 0 и готовность `db`, `clients`, `catalog` и `training`. Проверить read-only mount gateway через `docker inspect`.
- [ ] Зафиксировать `compose.yaml` и `.gitattributes`.

### Задача 3. Сквозная проверка первого запуска, обновления и данных

**Файлы:** использовать `compose.yaml`, `infra/nginx/default.conf`, `playwright.config.js`, `tests/browser/plan-publication-live.spec.js`. Изменения исходников и Compose для имитации отказа вносить во временную копию.

**Интерфейсы:** `docker compose run --rm --no-deps --build frontend-build` всегда создаёт новый одноразовый контейнер и возвращает его exit code. Тестовые `TEST_COMPOSE_PROJECT`, `TEST_ORIGIN`, `DEMO_PASSWORD` передаются существующему Playwright-сценарию, а `PLAN_CATALOG_SOURCE=synthetic` используется в тестовом Compose-проекте.

- [ ] На новом тестовом проекте добавить синтаксическую ошибку в копию `src/main.js` и запустить `docker compose up -d --build --wait`. Ожидать ненулевой статус, отсутствие запущенного gateway и недоступность порта проекта. Восстановить исходник, повторить команду и получить успешный запуск. Запускать этот шаг до установки npm-зависимостей на хосте тестовой копии.
- [ ] Проверить `/app/login` и прямой `/app/profile` через `curl -fsS`. Оба ответа содержат HTML SPA. Проверить HTTP 401 и JSON `UNAUTHENTICATED` на `/api/v1/auth/session`, HTTP 404 на `/internal/v1/auth/session`. Выполнить `npx playwright test tests/browser/plan-publication-live.spec.js` через установленный тестовый инструментарий. Ожидать успешный вход, заполнение анкеты, публикацию плана и восстановление допуска. Если нужны `npm ci` и `npx playwright install chromium`, они относятся только к браузерной проверке.
- [ ] В изменяемой копии зафиксировать раздаваемый HTML и URL одного JS asset. Добавить маркер в `index.html` и наблюдаемое изменение в `src/main.js`, например `document.documentElement.dataset.composeSmoke = 'updated'`. Выполнить команду обновления из интерфейса задачи. Проверить код 0, новый HTML, новый JS URL и маркер в новом JS. Старый JS URL продолжает отдавать прежние байты, Nginx остаётся запущенным. Затем повторить обновление с синтаксической ошибкой и проверить ненулевой код, прежние HTML и JS и тот же контейнер gateway.
- [ ] Восстановить исходник. В тестовом проекте сохранить непустые выборки строк `questionnaire_revisions` и `plans`/`plan_versions` с сортировкой по `id`. Выполнить `docker compose down` и `docker compose up -d --build --wait` с тем же именем проекта, томом и секретами. Сравнить выборки и имя тома, проверить успешную повторную инициализацию PostgreSQL. Отдельно выполнить `docker compose up -d --no-deps --force-recreate --wait clients training` и после готовности сервисов `docker compose up -d --no-deps --force-recreate gateway`. Проверить публичные ответы Clients и Training повторной браузерной проверкой и ответ 404 внутреннего маршрута.
- [ ] Записать фактические коды выхода и результаты. Остановить созданные тестовые контейнеры с указанием тестового имени проекта. Оставить рабочие Compose-проекты и их тома в исходном состоянии.

### Задача 4. Инструкция локального запуска и обновления

**Файлы:** создать `.env.example`, изменить `.gitignore` и `README.md`.

**Интерфейсы:** пример содержит пустые `POSTGRES_PASSWORD`, `TRAINING_DB_PASSWORD`, `SERVICE_KEY`, `DEMO_PASSWORD` и `PLAN_CATALOG_SOURCE=synthetic`. Существующие переменные `WEB_PORT`, `PUBLIC_ORIGIN` и `COOKIE_SECURE` сохраняют значения по умолчанию.

- [ ] Выполнить RED по README. Пройти инструкции по порядку в чистой копии. Зафиксировать команды, которые требуют хостовый build, и проверить исходное `git check-ignore -q .env`, которое должно вернуть 1.
- [ ] Добавить `.env.example`, исключить корневой `.env` из Git и описать копирование примера с однократным заполнением случайных значений. Для паролей БД использовать hex без URL-спецсимволов, например `openssl rand -hex 20`, для `SERVICE_KEY` — `openssl rand -hex 32`. При наличии тома перенести прежние секреты. Передать `DEMO_PASSWORD` в окружение оболочки перед `docker compose exec -T -e DEMO_PASSWORD clients python -m backend.clients.seed`. Указать, что повторный seed сохраняет пароль существующего пользователя.
- [ ] Обновить команды в разделах запуска, обновления и проверки. Первый запуск — `docker compose up -d --build --wait`; обновление Vue — `docker compose run --rm --no-deps --build frontend-build` с проверкой exit code и сайта. Для обновления внутренних API указать `docker compose up -d --build --wait clients catalog training`, затем после успешного завершения `docker compose up -d --no-deps --force-recreate gateway`. Сохранить команды отдельного Vite-разработческого режима и Playwright. Объяснить сохранение имени Compose-проекта, тома и прежних паролей, а также настройки порта и origin для изолированных проверок.
- [ ] Выполнить GREEN. Проверить, что `git check-ignore -q .env` успешен, а `.env.example` отслеживается Git после индексации. Повторить команды README на тестовом Compose-проекте. Проверить отсутствие требований к хостовому `npm run build` в разделах обычного запуска и обновления.
- [ ] Зафиксировать `.env.example`, `.gitignore` и `README.md`. Перед завершением запустить `git diff --check` и передать изменения и фактические результаты проверок задач 1–4 на независимый review. Проверить, что ни новые Dockerfile, ни документация не передают локальные секреты в образ.
