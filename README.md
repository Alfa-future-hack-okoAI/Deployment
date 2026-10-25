# Deployment

Серверное окружение ОкоAI на Cloud.ru. Репозиторий хранит Compose, Gateway,
выбранные версии образов и код развёртывания. Приложения собираются в своих
репозиториях; сервер получает готовые образы из GHCR и ничего не собирает.

## Автоматический сценарий

1. Разработчик открывает PR из dev в main сервиса.
2. CI выполняет все тесты с отдельными PostgreSQL/RabbitMQ/MinIO и проверяет сборку.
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

`.env.example` в images — демонстрация формата. Нулевой digest запрещён для
развёртывания. Реальные `.env` создаются CI сервисов и должны отслеживаться Git.
Пока не опубликованы все три сервиса, автоматическое применение ожидает их образы.
Тег buildcache используется только для кэша сборки; он не выбирает runtime-версию.

## Состав сервера

- Четыре PostgreSQL: Account, BI, News и Keycloak с разными пользователями.
- Один RabbitMQ с vhost account/news и отдельными учётными записями приложений.
- MinIO и постоянный volume документов.
- Keycloak в production-режиме; realm account-hack, audience account-api.
- Caddy: Gateway, автоматическое получение/продление TLS-сертификатов.
- Три API и шесть workers; ML и Insight пока не развёрнуты.

БД, RabbitMQ management, MinIO и Keycloak admin не имеют публичных
маршрутов. На хосте публикуются 80/443 Gateway; SSH остаётся существующим.
Docker-сеть `okoai-backend` допускает исходящие запросы коллектора и получение TLS.
Когда добавится ML, подключите его к этой сети и задайте его внутренний URL BI;
сейчас новые задания анализа ожидают ML, поэтому новых карточек в BI не будет.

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
а Uvicorn root_path обеспечивает корректный Swagger и адреса запросов из него.
Список собранных исходных новостей доступен через
`GET /api/news-collector-service/news?page=1&page_size=20`; это данные коллектора
до обработки ML. Существующий GET /news не требует авторизации.
Bearer и Idempotency-Key сохраняются. Входные X-Service-Key/X-User-ID/X-Role
удаляются: браузер не получает внутренний доступ вместо пользовательского JWT.
CORS разрешает корневой домен и локальные origins портов 5173/3000.

## Первый запуск

Текущий сервер: 45.155.204.229, пользователь deploy, корень `/home/deploy/okoai`.
Архитектура linux/amd64. В приватных файлах сервера:

```text
/home/deploy/okoai/
  shared/
    production.env          # параметры Compose и инфраструктуры
    account.env             # runtime Account
    business-impact.env     # runtime BI
    news-collector.env      # runtime News
    account-source/         # три исходных CSV выбранного набора Account
    account-generated/      # устойчивые демопароли/realm и обогащение
  releases/<Deployment-SHA>/ # Compose, scripts, Gateway и выбранные images
  state/                    # bootstrap marker и блокировка деплоя
  current                   # последний успешный релиз новой системы
  previous                  # предыдущий успешный релиз новой системы
```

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
- Environment `release`, допускающий только main; secret
  `DEPLOYMENT_APP_PRIVATE_KEY` — ключ App, без копий в коде.
- Job publish имеет packages:write для публикации своего образа через GITHUB_TOKEN.

В Deployment environment `production`, допускающем только main:

- `DEPLOY_HOST` — адрес сервера;
- `DEPLOY_SSH_KEY` — ключ удалённого пользователя deploy;
- `DEPLOY_KNOWN_HOSTS` — заранее проверенный host key сервера.

Для GHCR-пакетов account-service, account-service-minio, business-impact-service
и news-collector-service в **Package settings → Manage Actions access** дайте
репозиторию Deployment право Read. Это позволяет его GITHUB_TOKEN скачать
приватные образы. У repo сервисов остаётся право Write на свои пакеты.
Публикация приватного образа сама по себе не даёт другому repo права чтения.
Ошибка `permission_denied: read_package` в Deployment означает, что это право
не выдано одному из выбранных пакетов. После выдачи Read повторите упавший job;
повторная сборка приложений для этого не нужна.

Ручное одобрение каждого релиза не требуется; main ограничивается политикой
environment. До первого запуска environment/secrets и права GHCR должны быть готовы.
SSH host key проверяется строго. Временный docker login на сервере удаляется
после deploy. Личные PAT в workflow не используются.

## Готовность и возврат версии

CI проверяет бизнес-поведение до публикации. Deployment проверяет синтаксис,
manifest, применение миграций и readiness после запуска. Эти проверки не
заменяют функциональные тесты и не доказывают наличие ML, которого пока нет.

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
