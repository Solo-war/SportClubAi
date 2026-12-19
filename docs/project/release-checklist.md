# Комплект передачи SportClubAI

Рабочая ветка `feature/audit-completion-2026-12-18` в едином консолидированном репозитории `SportClubAI/`. Итоговый проверенный коммит и результаты приёмки зафиксированы в [отчёте аудита](2026-12-18-audit-completion-status.md), оценка ML — в [отчёте оценки ML](ml-evaluation.md), замеры удержания — в [отчёте производительности](performance.md).

## Локальная приёмка

- [x] Консолидированы 4 прежние рабочие копии и 6 Linux worktree в единый Windows-репозиторий `SportClubAI/` (резервная копия незафиксированных файлов сохранена в `../backup-2026-12-19/`).
- [x] Пройдены non-live тесты backend (`244 passed, 0 failed`), Playwright UI (`22 passed`), production-сборка `npm run build` и Android unit/APK (`13/13 passed`, `app-debug.apk`).
- [x] Пройден независимый обзор всей ветки (`APPROVED`, 0 Critical, 0 Important).
- [ ] После запуска Docker Desktop выполнить команды live-приёмки из `README.md` на уникальных Compose-проектах (`check-isolated-stack.sh`, `RUN_ML_SEED_TEST=1`, `ontology-verifier` Pellet).
- [ ] Подтвердить удаление архивных дубликатов (`SportClubAI-ml`, `SportClubAI-plan-generation`, `SportClubAI-questionnaire`, `.audit-worktrees`, `../backup-2026-12-19/`).

## Отложенные этапы и внешние условия

- Задача 8: импорт подтверждённых реальных данных ML и экспертная разметка (отложено владельцем проекта).
- Задачи 13–14 и 15 (CI): развёртывание на Ubuntu 24.04 LTS, HTTPS/ACME, раздельные runtime-роли PostgreSQL, TLS SMTP, скрипты backup/restore, мониторинг и GitHub Actions CI (отложено владельцем проекта).
- Задача 20: приёмка Android Health Connect на физическом устройстве по HTTPS, реальный сервер и утверждённые медицинские данные OWL-каталога (отложено).
- Согласованный merge/push в `origin` (`main` / `14_12` / `feature/ontology-core`) — только после явного разрешения владельца проекта.
