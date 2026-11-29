# Deployment

## Ветка main-final

Публикация семи компонентов выполняется после успешных проверок при push в
`main-final` соответствующего репозитория.

- Каждый репозиторий публикует образ в GHCR и обновляет `images/*.env`
  в `Deployment/main-final` через существующий GitHub App. Окружение
  `release` содержит `DEPLOYMENT_APP_PRIVATE_KEY` и `DEPLOYMENT_APP_ID`.
- Deployment ждёт все семь версий и скачивает образы по указанным digest.
  Приватным пакетам Product, Gateway и Insight требуется Actions Read для Deployment.
- Caddy направляет домен `demo.alfa-future-hack-okoai.ru` в Product, который
  использует Go API Gateway. Сохраняются действующие базы Account, BI, News,
  Keycloak, ML и их тома. Insight использует собственный PostgreSQL.
- Account готовит недостающие карточки в 06:00 МСК для выбранных демопользователей.
  Список и параллельность задаются через `PRODUCT_DAILY_PREPARATION_USER_IDS`
  и `PRODUCT_DAILY_PREPARATION_CONCURRENCY` в `shared/production.env`.

Серверное окружение ОкоAI на Cloud.ru. Репозиторий хранит Compose, Gateway,
выбранные версии образов и код развёртывания. Приложения собираются в своих
репозиториях; сервер получает готовые образы из GHCR и ничего не собирает.

## Локальный запуск через Docker

**Чтобы открыть всё приложение**, скачайте семь репозиториев ветки `main-final` в общий каталог. В нём должны находиться `product`, `Account-Service`, `News-Collector-Service`, `Business-Impact-Service`, `Insight-Service`, `Api-Gateway` и `Ml`. Из этого каталога запустите штатный скрипт Product в PowerShell 7. Нужен работающий Docker с Compose v2.

```powershell
if ($IsLinux -or $IsMacOS) {
    $env:LOCAL_UID = id -u
    $env:LOCAL_GID = id -g
}
./product/up.ps1 -Workspace (Get-Location).Path
```

Скрипт собирает сервисы из исходников и подготавливает местные базы и учётные записи. После запуска откройте [готовность Gateway](http://localhost:8088/readyz) и [вход в приложение](http://localhost:8080/login). Команды клонирования и путь к данным для входа приведены в [инструкции полного проекта](https://github.com/Alfa-future-hack-okoAI/Docs/blob/main-final/docs/local-development.md#весь-проект-с-нуля-через-docker).

**Чтобы проверить именно Compose из Deployment**, можно поднять локально его PostgreSQL для Account. Следующий пример выполняется из корня Deployment в Bash и использует Python 3. При первом запуске создайте каталог с локальными настройками и задайте сети отдельное имя:

```bash
OKO_LOCAL_DIR="$(mktemp -d)"
python3 scripts/init_secrets.py "$OKO_LOCAL_DIR"
printf '%s\n' 'networks:' '  backend:' '    name: oko-deployment-local-backend' > "$OKO_LOCAL_DIR/network.yaml"
```

В том же терминале определите команду для своего Compose-проекта. Манифесты из `images/` нужны Compose для чтения конфигурации. Запущенной базе достаточно публичного образа PostgreSQL.

```bash
dc_local() {
  docker compose -p oko-deployment-local \
    --env-file "$OKO_LOCAL_DIR/shared/production.env" \
    --env-file images/account.env --env-file images/business-impact.env \
    --env-file images/news-collector.env \
    -f compose.yaml -f "$OKO_LOCAL_DIR/network.yaml" "$@"
}

dc_local config --quiet
dc_local up -d --wait account-db
dc_local exec -T account-db pg_isready -U account -d account_service
dc_local stop account-db
```

Ожидаемый ответ PostgreSQL — `accepting connections`. Для повторного запуска с тем же томом сохраните путь `OKO_LOCAL_DIR`: в этом каталоге находится пароль, с которым инициализирована база.

## Автоматический сценарий

1. Разработчик открывает PR из dev в main сервиса.
2. CI выполняет тесты и проверяет сборку; Account/BI/News используют отдельную тестовую инфраструктуру, ML — синтетические CSV и временные SQLite без вызовов LLM.
3. После merge в main CI публикует linux/amd64-образ с тегом SHA коммита.
4. GitHub App с доступом только к Deployment записывает ссылку **по digest**
   в один файл `images/*.env`; остальные сервисы не изменяются.
5. Push запускает этот Deployment. Запуски сериализованы; используется актуальное
   состояние main, поэтому параллельные обновления не теряют версии других сервисов.
6. Сервер скачивает выбранные образы, выполняет миграции изменённого сервиса,
   обновляет его API/workers и проверяет готовность HTTP.

Создание PR и обычный workflow_dispatch сервиса не публикуют релиз.
Новая версия из main обновляет только свою группу. Изменение общего Compose,
Gateway или скриптов применяет общую конфигурацию и обновляет все группы.

| Файл | Образы / процессы |
|---|---|
| `images/account.env` | ACCOUNT_IMAGE: account-api, account-outbox, account-ai-results; MINIO_IMAGE |
| `images/business-impact.env` | BI_IMAGE: bi-api, bi-ml-results |
| `images/news-collector.env` | NEWS_IMAGE: news-api, news-cbr, news-interfax, news-outbox |
| `images/ml.env` | ML_IMAGE: один процесс HTTP API и двух потребителей RabbitMQ; ml-prepare при обновлении |

`.env.example` в images — демонстрация формата. Нулевой digest запрещён для
развёртывания. Реальные `.env` создаются CI сервисов и должны отслеживаться Git.
Для начального запуска обязательны образы Account, BI и News. ML подключается при появлении `images/ml.env`; до первой публикации ML обновления трёх сервисов продолжают работать. После подключения удалять выбранный manifest ML без отдельной процедуры нельзя.
Тег buildcache используется только для кэша сборки; он не выбирает runtime-версию.

## Состав сервера

- Четыре PostgreSQL: Account, BI, News и Keycloak с разными пользователями.
- Один RabbitMQ с vhost account/news и отдельными учётными записями приложений.
- MinIO и постоянный volume документов.
- Keycloak в production-режиме; realm account-hack, audience account-api.
- Caddy: Gateway, автоматическое получение/продление TLS-сертификатов.
- Account/BI/News API и шесть workers. ML — один процесс на 8090 с HTTP API и двумя потребителями RabbitMQ. Insight подключается отдельно.
- Постоянные volumes `ml_state` (SQLite, кеш LLM, пользовательские настройки, резервные копии) и `ml_data` (CSV только для чтения).

БД, RabbitMQ management, MinIO и Keycloak admin не имеют публичных
маршрутов. На хосте публикуются 80/443 Gateway; SSH остаётся существующим.
Docker-сеть `okoai-backend` допускает исходящие запросы коллектора и получение TLS.
BI уже обращается к ML по `http://ml:8090`. ML получает события Account из vhost `account`, новости — из `news`, публикует ответы с `result_id` и обработанные новости. BI получает события и забирает полные результаты/карточки через внутренний HTTP ML.

## Публичные адреса

| Ресурс | URL |
|---|---|
| Swagger Account | https://api.alfa-future-hack-okoai.ru/api/account-service/docs |
| Swagger BI | https://api.alfa-future-hack-okoai.ru/api/business-impact-service/docs |
| Swagger News-Collector | https://api.alfa-future-hack-okoai.ru/api/news-collector-service/docs |
| Account API | https://api.alfa-future-hack-okoai.ru/api/account-service |
| BI API | https://api.alfa-future-hack-okoai.ru/api/business-impact-service/v1 |
| News-Collector API | https://api.alfa-future-hack-okoai.ru/api/news-collector-service |
| Issuer Keycloak | https://auth.alfa-future-hack-okoai.ru/realms/account-hack |

DNS api/auth должен указывать на сервер; входящие TCP 80/443 нужны для HTTPS.
Корневой домен зарезервирован под будущий фронтенд.
Account получает полный исходный путь; у BI и News-Collector Gateway удаляет
соответственно `/api/business-impact-service` и `/api/news-collector-service`,
а Uvicorn root_path обеспечивает корректный Swagger и адреса запросов из него. ML доступен по `http://ml:8090` во внутренней сети Compose. Product читает ленту, сводку, карточки и результаты через `/api/business-impact-service/v1`, а чат и пересборку вызывает через `/api/insight-service/v1`. BI проверяет JWT и доступ к компании через Account. Для сохранённого результата BI дополнительно сверяет автора запроса. Insight использует эту же проверку перед вызовом ML.
Список собранных исходных новостей доступен через
`GET /api/news-collector-service/news?page=1&page_size=20`; это данные коллектора
до обработки ML. Существующий GET /news не требует авторизации.
Bearer и Idempotency-Key сохраняются. Входные X-Service-Key/X-User-ID/X-Role
удаляются: браузер не получает внутренний доступ вместо пользовательского JWT.
CORS разрешает корневой домен и локальные origins портов 5173/3000.

## Первый запуск

CI/CD ветки `main-final` развёртывает финальный стенд на 80.68.156.251 через окружение `production-final`. Пользователь `deploy`, корень `/home/deploy/okoai`.
Архитектура linux/amd64. В приватных файлах сервера:

```text
/home/deploy/okoai/
  shared/
    production.env          # параметры Compose и инфраструктуры
    account.env             # runtime Account
    business-impact.env     # runtime BI
    news-collector.env      # runtime News
    ml.env                  # runtime ML, ключ LLM и два адреса RabbitMQ
    account-source/         # три исходных CSV выбранного набора Account
    account-generated/      # устойчивые демопароли/realm и обогащение
  releases/<Deployment-SHA>/ # Compose, scripts, Gateway, runtime и выбранные images
  state/                    # bootstrap marker и блокировка деплоя
  current                   # последний успешный релиз новой системы
  previous                  # предыдущий успешный релиз новой системы
```

Конфигурация финального стенда для `alfahack-okoai.ru` хранится в [runtime/final](runtime/final).
`Caddyfile` задаёт HTTPS-маршруты и перенаправление с `www`, `compose.override.yaml` задаёт
публичный адрес Keycloak и разрешённый origin, а `public-urls.env` содержит адреса для
проверок готовности. Workflow загружает этот каталог вместе с релизом и передаёт его путь через `DEPLOY_RUNTIME_DIR`.

Создать секреты один раз от deploy:

```bash
python3 scripts/init_secrets.py /home/deploy/okoai
```

Скрипт не выводит секреты и откажется перезаписать существующие файлы. shared имеет
права 700, env-файлы 600. Загрузите в shared/account-source исходные три CSV из
Account-Service/fixtures/source; код не должен загружаться bind-mount в приложение.
Исходные CSV не входят в образ Account и нужны только для контролируемой загрузки.

После публикации всех образов примените Deployment из main. Первый deploy
поднимает инфраструктуру, готовит фикстуры, импортирует realm, настраивает RabbitMQ,
выполняет миграции, настройку Keycloak и seed, затем запускает API/workers/Gateway.
Импорт пользователей Keycloak может занять несколько минут.
Следующие релизы не пересоздают пароли, не повторяют seed и не удаляют volumes.
Изменение набора CSV требует отдельной миграции данных.

Примеры images не запускают сервер. Архив с compose/скриптами не содержит env
сервера, секретов или сгенерированных учётных данных.

## GitHub App и секреты

Для межрепозиторной записи используется GitHub App, поскольку deploy keys
отключены политикой организации. Установить App **только в Deployment**,
разрешение Contents read/write; Metadata read предоставляется GitHub автоматически.
Workflows, администраторские права и доступ к серверу этому App не выдаются.
Токен создаётся в job публикации, ограничен Deployment и отзывается в конце job.

В каждом сервисе:

- Repository variable `DEPLOYMENT_APP_ID` — публичный ID App.
- Environment `release`, допускающий ветку `main-final`; secret
  `DEPLOYMENT_APP_PRIVATE_KEY` — ключ App, без копий в коде.
- Job publish имеет packages:write для публикации своего образа через GITHUB_TOKEN.

В Deployment environment `production-final`, допускающем только ветку `main-final`:

- `DEPLOY_HOST` — адрес сервера;
- `DEPLOY_SSH_KEY` — ключ удалённого пользователя deploy;
- `DEPLOY_KNOWN_HOSTS` — заранее проверенный host key сервера.

Для GHCR-пакетов account-service, account-service-minio, business-impact-service,
news-collector-service и ml-service в **Package settings → Manage Actions access** дайте
репозиторию Deployment право Read. Это позволяет его GITHUB_TOKEN скачать
приватные образы. У repo сервисов остаётся право Write на свои пакеты.
Публикация приватного образа сама по себе не даёт другому repo права чтения.
Ошибка `permission_denied: read_package` в Deployment означает, что это право
не выдано одному из выбранных пакетов. После выдачи Read повторите упавший job;
повторная сборка приложений для этого не нужна.

Ручное одобрение каждого релиза не требуется. Политика environment допускает выкладку из `main-final`.
До первого запуска environment/secrets и права GHCR должны быть готовы.
SSH host key проверяется строго. Временный docker login на сервере удаляется
после deploy. Личные PAT в workflow не используются.

## Готовность и возврат версии

CI проверяет бизнес-поведение до публикации. Deployment проверяет синтаксис,
manifest, применение миграций и readiness после запуска. Эти проверки не
заменяют функциональные тесты и проверку фактической обработки задания и наполнения BI.
Для ML отдельно проверяются HTTP и потребители обеих очередей.

current меняется только после успешного deploy. При сбое он остаётся прежним,
а логи показывают незавершённый этап. Частично обновлённые процессы могут уже
работать: current — запись об успешном релизе, а не автоматическое восстановление.

previous относится только к новому стенду. Для возврата выберите прежний digest
соответствующего сервиса в images и примените проверенную совместимую конфигурацию.
Релиз с миграцией может быть несовместим с прежним кодом. Автоматического downgrade,
восстановления БД или отката учебного стенда нет. Production-данные не удаляются
при обычном обновлении; `down --volumes` и глобальный prune здесь не используются.

## Локальные проверки

```bash
python3 -m unittest discover -s tests -v
bash -n scripts/deploy.sh
python3 scripts/validate_release.py . --example
```

Тесты проверяют запрет подмены image/переменных и учебных digest, изоляцию
обновления BI от Account/News/инфраструктуры и отсутствие отметки успеха при
сбое миграции. CI дополнительно проверяет Compose с временными env-файлами.


## Подключение и обновление ML

1. В репозитории `ml` рабочая версия находится в `dev`. Первоначально `main` очищена и имеет отдельную историю. Релизный PR объединяет истории без force-push и переносит исходный код dev без изменений бизнес-логики. Далее обычные PR в main запускают тот же CI/CD, что у других сервисов.
2. В `ml` создать environment `release` только для ветки main, variable `DEPLOYMENT_APP_ID` и secret `DEPLOYMENT_APP_PRIVATE_KEY` существующего App. App по-прежнему установлен только в Deployment.
3. После merge в main ML публикует приватный `ghcr.io/alfa-future-hack-okoai/ml-service:<commit>` для linux/amd64 и записывает digest в `images/ml.env` Deployment. Выдать Deployment право Read к этому пакету в Manage Actions access.
4. Deployment автоматически создаёт недостающий `shared/ml.env` из уже существующего `ML_RABBIT_PASSWORD`. Секреты других сервисов и существующие настройки ML сохраняются. Ключ LLM передаётся отдельно приватным файлом:

   ```bash
   python3 scripts/configure_ml.py /home/deploy/okoai --llm-key-file /secure/path/llm-key
   ```

   Ключ не попадает в Git, образ или журнал. После изменения runtime-конфигурации пересоздать только ML через проверенный deploy. Без ключа ML работает в replay, поэтому новые ответы LLM не гарантируются.

   Рабочий адрес провайдера — `https://api.alfahack-gateway26.ru/v1`. Для явной смены адреса у уже установленного ML, сохранив ключ, модели, бюджет и RabbitMQ:

   ```bash
   python3 scripts/configure_ml.py /home/deploy/okoai --llm-base-url https://api.alfahack-gateway26.ru/v1
   ```

   Обычный деплой сохраняет ранее выбранный runtime-адрес. Новый адрес проверен из Cloud.ru; отдельный исходящий прокси для него не нужен. `/health` подтверждает состояние процесса, а доступ к LLM проверяется отдельно: сначала авторизованный `/models`, затем новый запрос генерации.
5. При обновлении только `images/ml.env` другие приложения и инфраструктура не перезапускаются. Сначала скачивается новый образ, затем ML останавливается с таймаутом 240 секунд; offline-задача `ml-prepare` сохраняет согласованные резервные копии существующих SQLite и проверяет их целостность. Далее запускается единственный non-root процесс ML.
6. `ml-prepare` копирует два CSV организаторов и `companies_names.csv` из серверного набора Account в `ml_data`. Пароли пользователей и Keycloak realm в ML не копируются. Runtime видит набор только для чтения. Основной источник контекста компании — события Account; CSV — запасной источник согласно коду ML.
7. На пустом `ml_state` сам ML распаковывает штатный `snapshot/` из своего образа. Последующие деплои сохраняют состояние и не заменяют его снапшотом. Резервные копии перед обновлением: `/state/backups/<новый-ML-COMMIT>/` внутри volume.
8. Readiness после запуска проверяет `/health` и наличие потребителя в каждой входной очереди. Проверки ML выполняются внутри контейнера и не вызывают LLM.

Текущий публичный ML API и Swagger открыты **без JWT и отдельного пароля** по согласованному решению для стенда. Проверка JWT остаётся в Account и BI; ML самостоятельно не проверяет доступ к компании. До появления `images/ml.env` маршрут ML может возвращать 502, поскольку upstream ещё не запущен.

В `shared/ml.env`: `LLM_API_KEY`, разрешённый `LLM_BASE_URL`, бюджет `LLM_BUDGET_RUB_PER_DAY=300`, два AMQP URL, пути `/data` и `/state`, `AUTO_CARDS=0`. Модели и правила остаются исходными, их значения Deployment не переопределяет.
