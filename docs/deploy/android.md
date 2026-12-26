# Android SportClubAI (Task 16 & Task 17)

Kotlin Activity открывает существующее Vue-приложение на `/app` через системный WebView и предоставляет отдельный нативный экран импорта активности из Health Connect (`ActivityImportActivity`). Минимальная версия Android 9 (API 28). Встроенные кнопки открывают вход в кабинет, текущий план, сообщения, экран Health Connect и выход. Для возврата используется история WebView.

## Сборка

Требуются JDK 17, Android SDK Platform 36, Build Tools 35.0.0 и Platform Tools. Версии Gradle 8.11.1, AGP 8.10.1 и Kotlin 2.1.21 закреплены. Совместимость JDK, AGP, Gradle и API 36 описана в [документации AGP 8.10](https://developer.android.com/build/releases/agp-8-10-0-release-notes). Gradle Wrapper проверяет SHA256 дистрибутива.

```bash
cd android
export JAVA_HOME=/path/to/jdk17
export ANDROID_HOME=/path/to/android-sdk
./gradlew testDebugUnitTest assembleDebug assembleDebugAndroidTest
```

APK: `android/app/build/outputs/apk/debug/app-debug.apk`. Без `SPORTCLUB_BASE_URL` debug-сборка использует зарезервированный нерабочий `https://sportclubai.invalid`. Для рабочего debug APK передайте HTTPS origin отдельного синтетического тестового стенда. Указывать URL без пути, query, пользовательских данных и fragment.

```bash
./gradlew -PSPORTCLUB_BASE_URL=https://test.example.org assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Для `assembleRelease` обязателен явный origin согласованного сервера. Не сохраняйте ключи подписи в репозитории. Для распространения release APK требуется подписать по согласованному процессу.

## Поведение и безопасность

- Разрешён HTTPS origin с точным host и effective port, разделами `/app` и `/api/v1`. Ресурсы Vite `/assets` и `/favicon.ico` загружаются с этого же origin. Staff-маршруты вне `/app` открываются системным браузером.
- Внешние HTTP(S) ссылки передаются браузеру через `ACTION_VIEW` без передачи cookies и дополнительных заголовков. WebView блокирует произвольные схемы и сторонние ресурсы, отключает доступ к файлам и content providers, mixed content и сторонние cookies. SSL error всегда отменяет загрузку. JavaScript используется без native bridge. [Проверка URL WebView](https://developer.android.com/privacy-and-security/risks/unsafe-uri-loading).
- При ошибке загрузки главной страницы показывается понятный статус и кнопка повторной попытки. Ошибки клиентских API в уже открытом приложении обрабатываются имеющимися Vue-компонентами.
- Кнопка «Выйти» отправляет `POST /api/v1/auth/logout` на точный HTTPS origin для отзыва текущей сессии, очищает локальные cookies, кэш, историю и web storage и пересоздаёт WebView. Серверный TTL сессии управляется Clients.
- Android WebView проверяет исходный URL подресурса в `shouldInterceptRequest`, но не вызывает его повторно для redirect подресурса. Сайт должен отдавать собственные ресурсы без перенаправления на неподконтрольные origin и поддерживать серверную политику безопасности контента. Внешние переходы верхнего уровня блокируются внутри WebView, браузер получает только валидный HTTP(S) URL.

## Импорт активности из Health Connect (Task 17)

- Запрашиваются только разрешения чтения `android.permission.health.READ_EXERCISE` и `android.permission.health.READ_STEPS`. Данные пульса, маршрута (GPS) и иные медицинские показатели не запрашиваются и не читаются.
- Экран `ActivityImportActivity` работает нативно без добавления JavaScript bridge в WebView. Подготовка (`prepare`) и подтверждённая отправка (`send`) выполняются только по явному действию пользователя после проверки активного серверного согласия.
- Перед чтением записей за последние 30 дней, на каждой странице чтения и перед отправкой каждого пакета (до 100 записей) повторно проверяются статус провайдера, `getGrantedPermissions()`, неизменность отпечатка сессии (`sportclub_session`) и актуальная версия согласия (`consent_version`).
- `ActivityImportApi` проверяет exact-origin HTTPS через `NavigationPolicy.isInternal(uri, origin)`, отключает автоматические редиректы (`instanceFollowRedirects = false`), валидирует единственный токен `sportclub_session` и обращается только к `/api/v1/clients/me/activity-import/consent` (`GET`/`POST`/`DELETE`), `/api/v1/workouts/imported-activity` (`POST`/`DELETE`) и `/api/v1/auth/logout` (`POST`).
- Пользователь может отдельно отозвать серверное согласие, отозвать системные разрешения Health Connect и удалить ранее импортированные записи. Импорт не создаёт клубные визиты или тренировки.

## Проверка на устройстве (A12)

Для отдельного тестового стенда с HTTPS, системно доверенным сертификатом и синтетическим клиентом с текущим планом:

```bash
./gradlew -PSPORTCLUB_BASE_URL=https://test.example.org connectedDebugAndroidTest \
  -Pandroid.testInstrumentationRunnerArguments.syntheticUsername=SYNTHETIC_CLIENT \
  -Pandroid.testInstrumentationRunnerArguments.syntheticPassword=SYNTHETIC_PASSWORD
```

Передача аргументов допускается для синтетической тестовой учётки. `WebViewFlowTest` проверяет ограничения ресурсов, ошибку сети, очистку cookies при выходе, а при наличии тестовой учётки — вход, загрузку плана и сообщений, возврат, потерю сети и retry. На отдельном синтетическом HTTPS origin с недоверенным сертификатом запустите `WebViewFlowTest` с `-Pandroid.testInstrumentationRunnerArguments.tlsFailureExpected=true` для проверки блокировки сертификата и retry. Дополнительно вручную проверьте HTTP/HTTPS внешнюю ссылку и редирект на чужой origin. Без конкретного HTTPS origin и устройства live-приёмка A12 остаётся `device_acceptance_pending`. Нативный импорт Health Connect — Task 17.

## Локальный протокол Task 16 от 18.12.2026

| Проверка | Результат |
| --- | --- |
| Wrapper JAR SHA256 и SHA256 Gradle distribution | Сверены с опубликованными Gradle 8.11.1; `./gradlew --version` успешно |
| Изолированные инструменты | Temurin JDK 17.0.21.1, Gradle 8.11.1, SDK Platform 36, Build Tools 35.0.0, Platform Tools |
| `./gradlew --no-daemon --max-workers=2 -Pkotlin.compiler.execution.strategy=in-process testDebugUnitTest assembleDebug assembleDebugAndroidTest` | PASS, заключительный запуск 30 с, 4 unit-теста / 0 failures / 0 skips; app APK и AndroidTest APK построены |
| `aapt dump badging` и `aapt dump xmltree` | `com.sportclubai.app`, minSdk 28, target/compile SDK 36, INTERNET, cleartext disabled, allowBackup false |
| `:app:preReleaseBuild` | Без URL ожидаемый exit 1, с явным `https://test.example.org` exit 0; оба запуска 7 с |
| `adb devices -l` | Пустой список, подключённого устройства нет |
| `./gradlew connectedDebugAndroidTest` | Exit 1, 51 с, `DeviceException: No connected devices!`, `device_acceptance_pending`. Эмулятор не установлен |

Тесты политики написаны до реализации, но отдельный RED-прогон не выполнен. APK с `sportclubai.invalid` подтверждает техническую сборку; для проверки реального кабинета требуется отдельный тестовый HTTPS origin. CI и релизное развёртывание отложены.

## Локальный протокол Task 17 от 19.12.2026 (Windows)

| Проверка | Результат |
| --- | --- |
| Инструменты | Android Studio JBR OpenJDK 21.0.10 (`kotlin.jvmToolchain(17)`), Gradle 8.11.1, Android SDK Platform 36, Build Tools 35.0.0 |
| `.\gradlew.bat --no-daemon testDebugUnitTest assembleDebug` | `BUILD SUCCESSFUL` (41/41 задач); `app-debug.apk` собран (10 954 050 байт) |
| JVM unit-тесты (`testDebugUnitTest`) | PASS: 13/13 тестов, 0 failures, 0 skips (`HealthConnectManagerTest`: 9/9, `NavigationPolicyTest`: 4/4) |
| Инварианты безопасности | Подтверждены: только `READ_EXERCISE` и `READ_STEPS`, нет JS bridge, exact-origin HTTPS проверка перед отправкой cookie, повторная проверка `getGrantedPermissions()` перед чтением и каждым пакетом, совпадение путей с `backend/clients/activity_consent.py` и `backend/training/imported_activity.py` |
| Приёмка на физическом устройстве с Health Connect и HTTPS-стендом | `device_acceptance_pending` (отложено в Task 20) |
