# Статус завершения аудита SportClubAI — 19 декабря 2026

**Целевая ветка:** `feature/audit-completion-2026-12-18` (единый консолидированный репозиторий Windows `SportClubAI/`)  
**Базовый коммит аудита:** `1e187c8` (`feature/audit-remediation`)  
**Проверенный SHA кода:** `f84bce3` (плюс коммиты отчётности)  
**Итог независимого обзора всей ветки (`1e187c8..4ea35f7`):** `APPROVED` — 0 Critical, 0 Important, 5 Minor (зафиксированы в журнале).

## Консолидация репозитория

Четыре копии верхнего уровня (`SportClubAI`, `SportClubAI-ml`, `SportClubAI-plan-generation`, `SportClubAI-questionnaire`) и 6 каталогов `.audit-worktrees/*` представляли собой один Git-репозиторий с привязанными Linux worktree. Выполнено:
1. Создана резервная копия всех незафиксированных файлов в `../backup-2026-12-19/`.
2. Спасены и интегрированы ранее не влитые коммиты `de20b66` → `d67a3e0` (Task 6: атомарные поколения ML-моделей) и `0aa466c` → `c616776` (Task 11: замер удержания на 100 и 1 000 клиентах), а также 7 незафиксированных Kotlin/Gradle-файлов Health Connect из `.audit-worktrees/android` → `44a2704`.
3. Очищены нерабочие ссылки Linux worktree (`git worktree prune`), `SportClubAI/` переведён на `feature/audit-completion-2026-12-18`, настроен `core.fileMode=false` и Windows `.venv` (Python 3.12). Устаревшие дубликаты оставлены до явного подтверждения удаления владельцем проекта.

## Сводка проверок на Windows-хосте (SHA `f84bce3`)

| Проверка | Команда / среда | Результат | Статус |
|---|---|---|---|
| Backend non-live unit/in-memory | `.venv\Scripts\python.exe -m pytest <39 non-live files> -q -rs` | `244 passed, 0 failed, 1 skipped` (Windows symlink privilege в `test_ml_models.py:220`) | `PASS` |
| Training/Alembic + Compose config | `.venv\Scripts\python.exe -m pytest backend/tests/test_slice35_contracts.py backend/tests/test_demo_timezone.py -q` | `5 passed` (включая `0010` head и `os.devnull`) | `PASS` |
| ML evaluation & Mamdani/Bayes | `test_ml_models.py`, `test_ml_features.py`, `test_mamdani_and_soft_return.py`, `test_engagement_risk_and_status.py` | `43 passed, 1 skipped`; детерминированный прогон `seed=42, n_clients=500` зафиксирован в [ml-evaluation.md](ml-evaluation.md) | `PASS` |
| Training AHP + Pareto DSS | `test_training_decision.py`, `test_plan_calculation.py`, `test_ml_replacement.py`, `test_plan_contract.py`, `test_plan_validation.py` | `44 passed` (расширенный регрессионный прогон: `88 passed, 1 skipped`) | `PASS` |
| Frontend Playwright (mocked) | `npx playwright test tests/browser/plan-requests.spec.js tests/browser/plan-replacement.spec.js tests/browser/account-admin.spec.js tests/browser/staff-engagement.spec.js --workers=1` | `22 passed, 1 skipped` (live admin spec требует Docker Compose) | `PASS` |
| Frontend production build | `npm run build` | `exit 0` (`64 modules`, `358ms`) | `PASS` |
| Android unit + Debug APK | `.\gradlew.bat --no-daemon testDebugUnitTest assembleDebug` (OpenJDK 21 JBR, Android SDK 36) | `BUILD SUCCESSFUL`, `13/13 passed` (`HealthConnectManagerTest` 9/9, `NavigationPolicyTest` 4/4), `app-debug.apk` собран | `PASS` |
| Live Docker Compose / Seed / Pellet | `./scripts/check-isolated-stack.sh ...`, `RUN_ML_SEED_TEST=1`, `ontology-verifier` | Не выполнялись в этой сессии: Docker Desktop daemon остановлен (`npipe:////./pipe/dockerDesktopLinuxEngine` недоступен). Предыдущие живые прогоны зафиксированы в `progress.md`; требуется повторный прогон после запуска Docker Desktop. | `not_verified` (daemon stopped) |

## Таблица 15 пунктов аудита от 18 декабря 2026

| № | Область | Статус | Доказательство / ссылка | Остаточные внешние условия |
|---|---|---|---|---|
| 1 | Полномочия и область кампаний (`assigned`/`club`/`legacy`) | `fixed_verified` (unit + прежний live) | `ddce6da`, `edacdb2`, `test_engagement_*` | Повтор live-набора после запуска Docker Desktop |
| 2 | Единая нижняя граница времени для `reps` и `plan-mvp-3` | `fixed_verified` | `843aaa6`, `test_plan_calculation.py`, `test_plan_validation.py` | — |
| 3 | Единый расчёт признаков замен (schema v3, 0 расхождений) | `fixed_verified` | `efff4c4`, `test_ml_synthetic.py`, `test_ml_replacement.py` | — |
| 4 | Версионирование, атомарная публикация и отказ ML-моделей | `fixed_verified` | `d67a3e0`, `347690c`, `test_ml_models.py`, `test_ml_staff.py` | Symlink-кейс проверять в Linux-контейнере |
| 5 | Отображение источника ранжирования и объяснений в UI | `fixed_verified` | `ae32ab7`, `4ea35f7`, Playwright `22 passed` | — |
| 6 | Выход, отзыв сессий, admin API и лимит входа | `fixed_verified` (код + unit/UI) | `87bf2c5`, `1aa8c98`, `test_account_admin.py` | Повтор live Nginx rate-limit после запуска Docker Desktop |
| 7 | Пагинация списка удержания и замер 100/1 000 клиентов | `fixed_verified` | `d515615`, `c616776`, [performance.md](performance.md) | — |
| 8 | Разнообразие синтетической популяции (100 клиентов) | `fixed_verified` | `6c17363`, `4156a63`, `86f4c2c`, `test_ml_synthetic.py` | Повтор `RUN_ML_SEED_TEST=1` после запуска Docker Desktop |
| 9 | Учебный OWL-каталог и импорт утверждённых данных | `fixed_verified` (учебный) / `external_dependency` (прод) | `9fc3c78`, `test_owl_demo_supplement.py` | Утверждённые медицинские источники и рецензия специалиста (отложено) |
| 10 | Многокритериальное ранжирование тренировок (МАИ + Парето) | `fixed_verified` | `167e7f7`, `4ea35f7`, `backend/training/decision.py`, `test_training_decision.py` | Принято решение Option B (Парето-первый порядок с добором до 3 и явной пометкой `pareto=False`) |
| 11 | Объективная оценка ML, Мамдани и Байес; реальные данные | `fixed_verified` (учебная оценка) / `external_dependency` (реальные данные) | `557be5d`, [ml-evaluation.md](ml-evaluation.md) | Импорт реальных данных (Task 8) и экспертная разметка (Task 20) отложены |
| 12 | Продакшен Ubuntu 24, HTTPS, роли БД, TLS SMTP, бэкапы | `external_dependency` (отложено) | Отложено владельцем проекта (Tasks 13–14, 20) | Сервер, домен, ACME, SMTP и внешнее хранилище бэкапов |
| 13 | Android WebView и Health Connect | `fixed_verified` (локальная сборка и unit) / `external_dependency` (устройство) | `def424a`, `2c9a454`, `269b67b`, `44a2704`, [android.md](../deploy/android.md) | Приёмка на физическом Android-устройстве через HTTPS (Task 20) |
| 14 | Полная локальная приёмка и CI | `not_verified` (live Docker) / `external_dependency` (CI отложен) | `4876fba`, `f84bce3`; non-live unit/UI/Android GREEN | Запустить Docker Desktop и выполнить команды live-проверки из `README.md`; CI (Task 15) отложен |
| 15 | Консолидация копий и передача ветки | `fixed_verified` (локально) | Единая рабочая копия `SportClubAI/` на `feature/audit-completion-2026-12-18` | Выбор целевой ветки и разрешение на merge/push в `origin` |
