# WillPn

Лёгкий VPN-сервер на базе [Xray-core](https://github.com/XTLS/Xray-core) с HTTPS API для управления пользователями, протоколами, трафиком и сертификатами. Панели нет: всё делается через REST API (удобно для Telegram-ботов и биллинга) или через консольную команду `willpn`.

- Написан на чистом Python 3.8+, без внешних зависимостей (только стандартная библиотека).
- Xray и [lego](https://github.com/go-acme/lego) (Let's Encrypt) скачиваются с официальных GitHub-релизов, SHA-256 проверяется.
- Данные хранятся в SQLite (`/var/lib/willpn/willpn.db`).
- Работает как служба systemd под отдельным пользователем `willpn` с жёсткой песочницей.

## Быстрая установка

Нужен VPS с Ubuntu 20.04+, Debian 11+ или AlmaLinux/Rocky 9+ и доступом root.

**Вариант 1. Из командной строки Windows (cmd или PowerShell).** Откройте `cmd`, вставьте команду, замените `1.2.3.4` на IP своего сервера и нажмите Enter. Затем введите пароль root от VPS:

```
ssh root@1.2.3.4 "curl -fsSL https://raw.githubusercontent.com/PlaySkam/WillPnUi/main/install.sh | bash"
```

**Вариант 2. Если вы уже подключились к серверу по SSH**, вставьте в его терминал:

```bash
curl -fsSL https://raw.githubusercontent.com/PlaySkam/WillPnUi/main/install.sh | sudo bash
```

Если вы вошли как `root`, а команды `sudo` на сервере нет, уберите `sudo` из конца команды.

Через 1–2 минуты установщик покажет адрес API, токен и открытые порты. Посмотреть их снова можно командой `sudo willpn info` на сервере.

## Содержание

- [Протоколы](#протоколы)
- [Установка](#установка)
- [Обновление и удаление](#обновление-и-удаление)
- [Команда willpn](#команда-willpn)
- [API: основы](#api-основы)
- [Токены и права](#токены-и-права)
- [Справочник API](#справочник-api)
  - [Сервер](#сервер)
  - [Настройки](#настройки)
  - [Журнал событий](#журнал-событий)
  - [SSL-сертификат](#ssl-сертификат)
  - [Токены](#токены)
  - [Пользователи](#пользователи)
  - [Массовые операции](#массовые-операции)
  - [Протоколы (inbounds)](#протоколы-inbounds)
  - [REALITY](#reality)
  - [Статистика](#статистика)
  - [Ядро Xray](#ядро-xray)
  - [Резервная копия](#резервная-копия)
  - [Защита и логи](#защита-и-логи)
  - [Подписка (публичная)](#подписка-публичная)
- [Типовые сценарии](#типовые-сценарии)
- [Как это устроено](#как-это-устроено)
- [Файлы на сервере](#файлы-на-сервере)
- [Безопасность](#безопасность)
- [Решение проблем](#решение-проблем)

---

## Протоколы

При первой установке создаются четыре протокола. Порт берётся первый свободный из списка.

| Тип (`kind`)          | Название по умолчанию | Транспорт | Порты (по порядку)    |
|-----------------------|-----------------------|-----------|-----------------------|
| `vless-reality`       | 🇳🇱Vless              | TCP       | 443, 4443, 14443      |
| `vless-xhttp-reality` | 🇳🇱Vless+XHTTP        | TCP       | 2053, 12053, 22053    |
| `vless-tls`           | 🇳🇱Vless+TLS⭐         | TCP       | 8443, 18443, 28443    |
| `hysteria2`           | 🇳🇱 Hysteria - WiFi   | UDP       | 443, 4443, 14443      |

Вручную можно добавить ещё и `vless-xhttp-tls`.

- **REALITY** маскируется под чужой сайт. При установке сервер сам проверяет кандидатов (`www.nvidia.com`, `www.amd.com`, `www.samsung.com`, `dl.google.com`, `www.oracle.com`, `www.asus.com`, `addons.mozilla.org`) и выбирает самый быстрый с TLS 1.3 и h2.
- **TLS** и **Hysteria2** используют сертификат сервера: Let's Encrypt для IP-адреса (короткоживущий профиль `shortlived`) или самоподписанный. Для самоподписанного в ссылки добавляется пин SHA-256 (`pcs` / `pinSHA256`), так что клиент всё равно проверяет именно этот сертификат.
- Для `vless-reality` и `vless-tls` включается flow `xtls-rprx-vision`.

API слушает порт **2087** (или 12087 / 22087, если занят). Порт **80/tcp** нужен для выпуска Let's Encrypt.

---

## Установка

Требования: Ubuntu 20.04+, Debian 11+ или AlmaLinux/Rocky 9+, systemd, x86_64 или ARM64, root.

```bash
curl -fsSL https://raw.githubusercontent.com/PlaySkam/WillPnUi/main/install.sh | sudo bash
```

Код скачивается из репозитория [PlaySkam/WillPnUi](https://github.com/PlaySkam/WillPnUi), он прописан в `install.sh` (переменная `DEFAULT_REPO`). Чтобы ставить из форка, передайте его имя: `... | sudo bash -s -- ИМЯ/РЕПОЗИТОРИЙ`.

### Параметры установщика

Параметры передаются после `bash -s --`.

| Параметр          | Что делает                                                                 |
|-------------------|----------------------------------------------------------------------------|
| `ИМЯ/РЕПОЗИТОРИЙ` | Другой репозиторий вместо `PlaySkam/WillPnUi` (или `--repo ИМЯ/РЕПОЗИТОРИЙ`) |
| `--ip 1.2.3.4`    | Публичный IP или домен. По умолчанию определяется сам (ipify, AWS, ifconfig.me) |
| `--port 2087`     | Порт API. Нельзя 80                                                        |
| `--flag 🇩🇪`       | Эмодзи-флаг в начале названий протоколов. `--flag ""` убирает его. По умолчанию 🇳🇱 |
| `--branch main`   | Ветка репозитория                                                          |
| `--uninstall`     | Удалить WillPn, данные останутся                                           |
| `--purge`         | Вместе с `--uninstall`: удалить и все данные                               |

Пример:

```bash
curl -fsSL https://raw.githubusercontent.com/PlaySkam/WillPnUi/main/install.sh \
  | sudo bash -s -- --ip 203.0.113.10 --flag 🇩🇪
```

Можно запустить и из клонированного репозитория: `sudo bash install.sh`. Тогда файлы берутся из папки рядом со скриптом (кроме общих папок вроде `/tmp`).

### Что делает установщик

1. Ставит `python3`, `openssl`, `curl`, `tar`, `ca-certificates`, если их нет.
2. Создаёт системного пользователя `willpn`, копирует код в `/opt/willpn/app`.
3. Скачивает Xray, создаёт главный токен, самоподписанный сертификат, ключи REALITY и четыре протокола.
4. Создаёт службы `willpn.service`, `willpn-firewall.service`, `willpn-firewall.path` и команду `/usr/bin/willpn`.
5. Включает BBR и увеличивает UDP-буферы (`/etc/sysctl.d/99-willpn.conf`).
6. Открывает порты в активном файрволе (ufw, firewalld или iptables). Сам файрвол он не включает, так что доступ по SSH не потеряется.
7. Ждёт запуска службы и до 90 секунд ждёт сертификат Let's Encrypt.
8. Выводит адрес API, токен и порты.

Если служба не запустилась, установщик возвращает предыдущую версию.

Повторный запуск безопасен: токены, ключи, пользователи и порты сохраняются.

> Если у хостинга есть облачный файрвол (Security Groups и т. п.), откройте в нём порты из вывода `willpn info` и **80/tcp**.

---

## Обновление и удаление

```bash
sudo willpn update                 # скачать свежую версию из того же репозитория и ветки
sudo willpn update --branch dev    # переключиться на другую ветку
sudo willpn uninstall              # удалить, данные останутся в /var/lib/willpn
sudo willpn uninstall --purge      # удалить вместе с данными и пользователем willpn
```

Репозиторий и ветка запоминаются в `/etc/willpn/repo` и `/etc/willpn/branch`. Открытые правила файрвола при удалении не убираются.

Ядро Xray обновляется само (по умолчанию раз в 24 часа), см. [Ядро Xray](#ядро-xray).

---

## Команда willpn

Все команды запускаются через `sudo`.

| Команда                           | Описание                                              |
|-----------------------------------|-------------------------------------------------------|
| `willpn info`                     | Адрес API, токен, состояние SSL, список портов        |
| `willpn token`                    | Показать главный токен                                |
| `willpn token rotate`             | Выпустить новый главный токен, старый сразу перестаёт работать |
| `willpn api METHOD PATH [JSON]`   | Вызвать API от имени владельца                        |
| `willpn health`                   | Код выхода 0, если API отвечает и Xray работает       |
| `willpn port`                     | Порт API                                              |
| `willpn status`                   | `systemctl status willpn`                             |
| `willpn logs`                     | Журнал службы (journald) в реальном времени           |
| `willpn logs FILE`                | Лог-файл в реальном времени: `willpn`, `access`, `xray`, `security` |
| `willpn start` / `stop` / `restart` | Управление службой                                  |
| `willpn update`                   | Обновить WillPn                                       |
| `willpn uninstall [--purge]`      | Удалить                                               |

Пример вывода `willpn info`:

```
API:    https://203.0.113.10:2087/api/v1
Token:  wpn_...
SSL:    Let's Encrypt, trusted, renews automatically
Protocols:
    443/tcp  🇳🇱Vless
   2053/tcp  🇳🇱Vless+XHTTP
   8443/tcp  🇳🇱Vless+TLS⭐
    443/udp  🇳🇱 Hysteria - WiFi
```

Примеры `willpn api` (путь пишется без `/api/v1/`):

```bash
sudo willpn api GET users
sudo willpn api POST users '{"name":"ivan","expires_in_days":30,"traffic_limit_gb":100}'
sudo willpn api POST users/1/extend '{"days":30}'
sudo willpn api GET 'users?status=expired&limit=10'
```

---

## API: основы

- **Базовый адрес:** `https://<IP>:<порт>/api/v1`, например `https://203.0.113.10:2087/api/v1`.
- **Авторизация:** заголовок `Authorization: Bearer <токен>`. Без верного токена любой путь под `/api/` отвечает `401`, даже несуществующий.
- **Тело запроса:** JSON-объект, `Content-Type` не важен. Лимит 2 МБ (32 МБ для восстановления из бэкапа). `Transfer-Encoding: chunked` не поддерживается.
- **Ответ:** всегда JSON (кроме подписки и `/certificate/pem`).
- **Неизвестные поля** в теле запроса отклоняются с `422`.
- Одно соединение — один запрос (`Connection: close`). На TLS-рукопожатие даётся 5 секунд, на запрос — 20 секунд до получения тела.
- Лимиты: 256 одновременных соединений, 16 с одного IP, 10 новых соединений в секунду с одного IP (всплеск до 40). Подробнее в разделе [Защита](#защита).

### SSL

Если сертификат от Let's Encrypt, ничего настраивать не нужно. Если самоподписанный, проверьте отпечаток SHA-256 из `willpn info` или временно используйте `curl -k`:

```bash
TOKEN=wpn_...
API=https://203.0.113.10:2087/api/v1
curl -sk -H "Authorization: Bearer $TOKEN" $API/users
```

Дальше в примерах используются переменные `$API` и `$TOKEN`, а также короткая функция:

```bash
wp() { curl -sk -X "$1" -H "Authorization: Bearer $TOKEN" "$API$2" ${3:+-d "$3"}; }
# wp GET /users
# wp POST /users '{"name":"ivan"}'
```

### Коды ответов

| Код | Когда                                                              |
|-----|--------------------------------------------------------------------|
| 200 | Успех                                                              |
| 401 | Нет токена или он неверный / истёк                                 |
| 403 | У токена недостаточно прав                                         |
| 404 | Объект или путь не найден                                          |
| 405 | Путь существует, но метод другой                                   |
| 409 | Конфликт: имя занято, порт занят, обновление уже идёт              |
| 411 | Chunked-тело                                                       |
| 413 | Слишком большое тело                                               |
| 422 | Ошибка валидации или Xray отклонил конфиг                          |
| 502 | Ошибка Xray, загрузки с GitHub, Let's Encrypt                      |
| 503 | `/health`: Xray не работает                                        |

Ошибка всегда выглядит так:

```json
{"error": "name: invalid format"}
```

### Поля `applied` и `core_error`

Каждый запрос, который что-то меняет, сразу применяет изменения к работающему Xray и добавляет в ответ:

```json
{"applied": true}
```

Если Xray не принял изменения, будет `"applied": false` и `"core_error": "..."`. Данные при этом уже сохранены, и сервер будет пытаться запустить Xray снова.

Добавление пользователей применяется без перезапуска Xray. Удаление, выключение, смена протоколов и настроек перезапускают Xray (около секунды), чтобы гарантированно оборвать старые соединения.

### Документация в самом API

- `GET /api/v1/openapi.json` — схема OpenAPI 3.1 (её можно открыть в Swagger UI или Postman).
- `GET /api/v1/routes` — список всех методов с правами.

---

## Токены и права

| Право   | Что может                                                                       |
|---------|---------------------------------------------------------------------------------|
| `owner` | Всё. Это главный токен из `willpn info`. Только он управляет токенами, перезапускает службу и восстанавливает бэкап |
| `full`  | Всё, кроме перечисленного выше                                                  |
| `read`  | Только `GET`-запросы, кроме конфига, логов, бэкапа и генерации ключей. **Видит ссылки и ключи пользователей** |

Дополнительные токены создаются через `POST /tokens`. В базе хранится только их хеш, поэтому токен показывается один раз.

В таблицах ниже колонка «Права» показывает минимальное право.

---

## Справочник API

Все пути указаны относительно `/api/v1`, если не сказано иное.

### Сервер

| Метод | Путь              | Права | Описание                                         |
|-------|-------------------|-------|--------------------------------------------------|
| GET   | `/`               | read  | Версия, адрес, время работы, работает ли Xray    |
| GET   | `/health`         | read  | `200 {"ok":true}` или `503`, если Xray упал      |
| GET   | `/openapi.json`   | read  | Схема OpenAPI 3.1                                |
| GET   | `/routes`         | read  | Список всех методов                              |
| GET   | `/system`         | read  | ОС, ядро, архитектура, версия Python, число CPU  |
| GET   | `/system/usage`   | read  | CPU %, load, RAM, swap, диск, сетевой трафик, uptime |
| POST  | `/system/restart` | owner | Перезапустить службу WillPn                      |

```bash
wp GET /
# {"version":"1.0.0","url":"https://203.0.113.10:2087","api":"https://203.0.113.10:2087/api/v1","uptime":3600,"core_running":true}

wp GET /system/usage
# {"cpu_percent":3.1,"load":[0.1,0.05,0.01],"memory":{"total":1023410176,"used":312000000},
#  "swap":{"total":0,"used":0},"disk":{"total":...,"used":...},"network":{"received":...,"sent":...},"uptime":86400}
```

### Настройки

| Метод | Путь               | Права | Описание                                     |
|-------|--------------------|-------|----------------------------------------------|
| GET   | `/settings`        | read  | Текущие настройки и `api_port`               |
| GET   | `/settings/schema` | read  | Описание полей с типами и значениями по умолчанию |
| PATCH | `/settings`        | full  | Изменить одно или несколько полей            |
| POST  | `/settings/reset`  | full  | Вернуть значения по умолчанию, кроме `host`  |

Поля настроек:

| Поле                        | Тип         | По умолчанию | Описание                                          |
|-----------------------------|-------------|--------------|---------------------------------------------------|
| `host`                      | string      | IP сервера   | IPv4 или домен, который попадает в ссылки и сертификат |
| `subscription_title`        | string 1–50 | `"VPN"`      | Название подписки в клиенте                       |
| `subscription_update_hours` | int 1–168   | `12`         | Как часто клиент обновляет подписку               |
| `auto_update`               | bool        | `true`       | Автообновление Xray                               |
| `update_interval_hours`     | int 1–720   | `24`         | Интервал проверки обновлений                      |
| `block_bittorrent`          | bool        | `true`       | Блокировать BitTorrent                            |
| `block_smtp`                | bool        | `true`       | Блокировать исходящий порт 25 (защита от спама)  |
| `blocked_domains`           | string[] ≤5000 | `[]`      | Домены, блокируются вместе с поддоменами          |
| `blocked_ips`               | string[] ≤5000 | `[]`      | IP или CIDR                                       |
| `dns_servers`               | string[] ≤8 | `[]`         | IPv4 DNS-серверы для VPN. Пусто — системный DNS   |
| `log_level`                 | string      | `"warning"`  | Уровень логов Xray: `debug`, `info`, `warning`, `error`, `none` |
| `api_allow_ips`             | string[] ≤100 | `[]`       | IP или подсети, которым открыт API. Пусто — всем. Подписки `/sub/` работают для всех |

Обращения к частным сетям (10.0.0.0/8, 192.168.0.0/16, 127.0.0.0/8 и т. п.) блокируются всегда, в том числе через домены, которые указывают на такие адреса.

> Если включить `api_allow_ips` и не указать свой IP, API перестанет вам отвечать. Локально он работает всегда: `sudo willpn api PATCH settings '{"api_allow_ips":[]}'`.

```bash
wp PATCH /settings '{"subscription_title":"MyVPN","blocked_domains":["example.com"],"dns_servers":["1.1.1.1","8.8.8.8"]}'
```

Смена `host` перевыпускает самоподписанный сертификат и сразу запрашивает Let's Encrypt для нового адреса (если сертификат не загружен вручную). Ссылки у всех пользователей меняются.

### Журнал событий

| Метод | Путь      | Права | Описание        |
|-------|-----------|-------|-----------------|
| GET   | `/events` | read  | Журнал изменений |

Query-параметры:

| Параметр   | Описание                                                                  |
|------------|---------------------------------------------------------------------------|
| `after_id` | Только события новее этого ID. Тогда порядок от старых к новым — удобно для опроса |
| `type`     | Фильтр по типу, например `user.created`                                   |
| `limit`    | 1–1000, по умолчанию 100                                                  |

Без `after_id` события идут от новых к старым. Хранятся последние 5000 событий.

```bash
wp GET '/events?after_id=120&limit=50'
# {"items":[{"id":121,"at":1764400000,"type":"user.created","data":{"id":7,"name":"ivan"}}]}
```

Типы событий: `user.created`, `user.updated`, `user.deleted`, `user.enabled`, `user.disabled`, `user.extended`, `user.unlimited_time`, `user.traffic_added`, `user.unlimited_traffic`, `user.traffic_reset`, `user.rotated`, `user.subscription_rotated`, `user.period_reset`, `users.updated`, `users.enabled`, `users.disabled`, `users.extended`, `users.traffic_added`, `users.traffic_reset`, `inbound.created`, `inbound.updated`, `inbound.deleted`, `inbound.enabled`, `inbound.disabled`, `inbound.keys_regenerated`, `inbound.path_regenerated`, `inbound.traffic_reset`, `settings.updated`, `cert.installed`, `cert.failed`, `core.started`, `core.stopped`, `core.updated`, `core.update_failed`, `core.rollback`, `token.created`, `token.deleted`, `token.rotated`, `backup.restored`, `security.banned`, `security.unbanned`.

Все события также пишутся в файл `willpn.log`, где хранятся дольше.

### SSL-сертификат

| Метод | Путь                       | Права | Описание                                      |
|-------|----------------------------|-------|-----------------------------------------------|
| GET   | `/certificate`             | read  | Режим, адрес, SHA-256, срок действия, последняя ошибка |
| GET   | `/certificate/pem`         | read  | Публичная часть сертификата (PEM)             |
| POST  | `/certificate/renew`       | full  | Получить или продлить Let's Encrypt. Тело: `{"force": true}` — даже если ещё рано |
| POST  | `/certificate/self-signed` | full  | Выпустить новый самоподписанный сертификат    |
| PUT   | `/certificate`             | full  | Загрузить свой сертификат                     |

Режимы (`mode`): `letsencrypt`, `self-signed`, `manual`. В режиме `manual` автоматическое продление отключено.

```bash
wp GET /certificate
# {"mode":"letsencrypt","host":"203.0.113.10","sha256":"9f3c...","expires_at":1765000000,"installed_at":1764400000,"error":null}

# свой сертификат (в JSON переносы строк записываются как \n)
wp PUT /certificate '{"cert":"-----BEGIN CERTIFICATE-----\n...","key":"-----BEGIN PRIVATE KEY-----\n..."}'
```

Let's Encrypt проверяется каждые 6 часов. После ошибки повтор через час (у Let's Encrypt лимит — 5 неудачных попыток в час). Новый сертификат подхватывается API без перезапуска.

### Токены

| Метод  | Путь            | Права | Описание                                       |
|--------|-----------------|-------|------------------------------------------------|
| GET    | `/token`        | owner | Права текущего токена и число дополнительных   |
| POST   | `/token/rotate` | owner | Новый главный токен, старый сразу перестаёт работать |
| GET    | `/tokens`       | owner | Список дополнительных токенов                  |
| POST   | `/tokens`       | owner | Создать токен (показывается один раз)          |
| DELETE | `/tokens/{id}`  | owner | Отозвать токен                                 |

Тело `POST /tokens`:

| Поле              | Тип                 | Обязательное | Описание                    |
|-------------------|---------------------|--------------|-----------------------------|
| `name`            | string 1–64         | да           | Название                    |
| `scope`           | `read` \| `full`    | да           | Права                       |
| `expires_in_days` | number 0.001–36500  | нет          | Срок жизни. Без него — бессрочный |

```bash
wp POST /tokens '{"name":"telegram-bot","scope":"full","expires_in_days":365}'
# {"id":1,"name":"telegram-bot","scope":"full","expires_at":1795936000,"created_at":1764400000,"token":"wpn_..."}
```

### Пользователи

| Метод  | Путь                                 | Права | Описание                                   |
|--------|--------------------------------------|-------|--------------------------------------------|
| GET    | `/users`                             | read  | Список с поиском, фильтрами, сортировкой   |
| POST   | `/users`                             | full  | Создать                                    |
| GET    | `/users/{id}`                        | read  | Пользователь со всеми ссылками             |
| GET    | `/users/by-name/{name}`              | read  | Найти по имени                             |
| GET    | `/users/by-external-id/{value}`      | read  | Все пользователи с этим `external_id`      |
| PATCH  | `/users/{id}`                        | full  | Изменить любые поля                        |
| DELETE | `/users/{id}`                        | full  | Удалить                                    |
| POST   | `/users/{id}/enable`                 | full  | Включить                                   |
| POST   | `/users/{id}/disable`                | full  | Выключить и оборвать соединения            |
| POST   | `/users/{id}/extend`                 | full  | Продлить на N дней. Тело: `{"days": 30}`   |
| POST   | `/users/{id}/unlimited-time`         | full  | Сделать бессрочным                         |
| POST   | `/users/{id}/add-traffic`            | full  | Добавить ГБ к лимиту. Тело: `{"gb": 50}`   |
| POST   | `/users/{id}/unlimited-traffic`      | full  | Снять лимит трафика                        |
| POST   | `/users/{id}/reset-traffic`          | full  | Обнулить использованный трафик             |
| POST   | `/users/{id}/rotate`                 | full  | Перевыпустить все ключи и адрес подписки   |
| POST   | `/users/{id}/rotate-subscription`    | full  | Сменить только адрес подписки              |
| GET    | `/users/{id}/links`                  | read  | Все ссылки                                 |
| GET    | `/users/{id}/links/{inbound_id}`     | read  | Ссылка для одного протокола                |
| GET    | `/users/{id}/subscription`           | read  | Адрес подписки                             |
| GET    | `/users/{id}/status`                 | read  | Короткий статус                            |
| GET    | `/users/{id}/ips`                    | read  | IP, с которых пользователь подключён сейчас |
| GET    | `/users/{id}/traffic`                | read  | Трафик по дням. Query: `days` 1–400, по умолчанию 30 |
| POST   | `/users/delete-expired`              | full  | Удалить истёкших. Тело: `{"older_than_days": 7}` (необязательно) |

#### Поля пользователя (для POST и PATCH)

| Поле               | Тип                        | Описание                                             |
|--------------------|----------------------------|------------------------------------------------------|
| `name`             | string 1–64                | **Обязательно при создании.** Уникальное. Буквы, цифры, `_ . @ + -` и пробел |
| `note`             | string ≤500                | Заметка                                              |
| `external_id`      | string 1–128 \| null       | Ваш ID, например Telegram ID. Может повторяться      |
| `enabled`          | bool                       | Включен (по умолчанию `true`)                        |
| `expires_at`       | int \| null                | Unix-время окончания. `null` — бессрочно (по умолчанию) |
| `expires_in_days`  | number 0–36500             | Срок в днях от текущего момента. Нельзя вместе с `expires_at` |
| `traffic_limit`    | int                        | Лимит в байтах. `0` — безлимит (по умолчанию)        |
| `traffic_limit_gb` | number                     | Лимит в ГБ (1 ГБ = 1024³ байт). Нельзя вместе с `traffic_limit` |
| `reset_days`       | int 0–3650                 | Обнулять трафик каждые N дней. `0` — никогда         |
| `inbounds`         | int[] \| null              | ID разрешённых протоколов. `null` — все, включая будущие (по умолчанию) |

#### Статус пользователя

| `status`   | Когда                                       |
|------------|---------------------------------------------|
| `active`   | Включен, срок не истёк, лимит не исчерпан   |
| `disabled` | `enabled = false`                           |
| `expired`  | `expires_at` в прошлом                      |
| `limited`  | `up + down >= traffic_limit`                |

Пользователи не в статусе `active` автоматически отключаются от Xray (проверка каждые 10 секунд), а их подписка возвращает пустой список.

#### Создание

```bash
wp POST /users '{"name":"ivan","external_id":"123456789","expires_in_days":30,"traffic_limit_gb":100,"reset_days":30}'
```

Ответ:

```json
{
  "id": 1,
  "name": "ivan",
  "note": "",
  "external_id": "123456789",
  "enabled": true,
  "uuid": "6f16bc23-8470-46c8-b385-ff8fc5863b7c",
  "password": "7a9e43370d8b3bb3b218b53dd10d49bc2e0cf390",
  "sub_token": "Qm9...",
  "expires_at": 1766992000,
  "traffic_limit": 107374182400,
  "reset_days": 30,
  "next_reset_at": 1766992000,
  "inbounds": null,
  "up": 0,
  "down": 0,
  "online_at": null,
  "created_at": 1764400000,
  "status": "active",
  "used": 0,
  "remaining": 107374182400,
  "online": false,
  "ips": [],
  "subscription_url": "https://203.0.113.10:2087/sub/Qm9...",
  "links": [
    {"inbound_id": 1, "name": "🇳🇱Vless", "kind": "vless-reality", "link": "vless://6f16...@203.0.113.10:443?type=tcp&..."},
    {"inbound_id": 4, "name": "🇳🇱 Hysteria - WiFi", "kind": "hysteria2", "link": "hysteria2://7a9e...@203.0.113.10:443/?sni=..."}
  ],
  "applied": true
}
```

`remaining` равен `null`, если трафик безлимитный. `links` есть только в ответах на одного пользователя (создание, `GET /users/{id}`, `by-name`, PATCH и действия над ним).

#### Список и поиск

Query-параметры `GET /users`:

| Параметр | Значения                                                        |
|----------|-----------------------------------------------------------------|
| `search` | Подстрока в имени, заметке или `external_id` (без учёта регистра) |
| `status` | `active`, `disabled`, `expired`, `limited`                      |
| `online` | `true`, `false`                                                 |
| `sort`   | `id` (по умолчанию), `name`, `created_at`, `expires_at`, `used`, `online_at` |
| `order`  | `asc` (по умолчанию), `desc`                                    |
| `limit`  | 1–1000, по умолчанию 100                                        |
| `offset` | Смещение, по умолчанию 0                                        |

```bash
wp GET '/users?status=active&sort=used&order=desc&limit=20'
# {"total": 57, "items": [ ...пользователи без links... ]}

wp GET /users/by-name/ivan
wp GET /users/by-external-id/123456789
```

Имя в пути кодируйте через URL-encoding: `by-name/%D0%B8%D0%B2%D0%B0%D0%BD`.

#### Изменение и действия

```bash
wp PATCH /users/1 '{"note":"оплатил до марта","inbounds":[1,4]}'
wp POST /users/1/extend '{"days":30}'
wp POST /users/1/add-traffic '{"gb":50}'
wp POST /users/1/disable
wp DELETE /users/1
```

Особенности:

- `extend` продлевает от большего из текущего срока и «сейчас», поэтому истёкший пользователь получает ровно N дней от сегодня. Бессрочного пользователя `extend` не меняет.
- `add-traffic` ничего не делает, если трафик безлимитный.
- Смена `reset_days` переносит следующий сброс на «сейчас + N дней».
- `rotate` меняет UUID, пароль Hysteria и адрес подписки: старые ссылки перестают работать.

```bash
wp GET /users/1/status
# {"id":1,"name":"ivan","status":"active","online":true,"used":1073741824,"remaining":106300440576,"expires_at":1766992000}

wp GET /users/1/ips
# {"items":[{"ip":"198.51.100.7","last_seen":1764400000}]}

wp GET '/users/1/traffic?days=7'
# {"up":...,"down":...,"days":[{"day":"2026-11-29","up":123,"down":456}, ...]}
```

### Массовые операции

Все массовые операции выполняются в одной транзакции: если хотя бы один ID не найден или одна запись невалидна, ничего не меняется. Повторяющиеся ID учитываются один раз.

| Метод | Путь                         | Тело                                    | Описание                        |
|-------|------------------------------|-----------------------------------------|---------------------------------|
| POST  | `/users/bulk/create`         | `{"users": [{...}, ...]}` (1–1000)      | Создать пачкой                  |
| POST  | `/users/bulk/update`         | `{"ids": [...], "changes": {...}}`      | Одинаково изменить многих (кроме `name`) |
| POST  | `/users/bulk/enable`         | `{"ids": [...]}`                        | Включить                        |
| POST  | `/users/bulk/disable`        | `{"ids": [...]}`                        | Выключить                       |
| POST  | `/users/bulk/extend`         | `{"ids": [...], "days": 30}`            | Продлить                        |
| POST  | `/users/bulk/add-traffic`    | `{"ids": [...], "gb": 50}`              | Добавить ГБ                     |
| POST  | `/users/bulk/reset-traffic`  | `{"ids": [...]}`                        | Обнулить трафик                 |
| POST  | `/users/bulk/delete`         | `{"ids": [...]}`                        | Удалить                         |

`ids` — от 1 до 5000 элементов. Все права — `full`. Ответ: `{"count": N, "applied": true}`, у `bulk/create` ещё `items`.

```bash
wp POST /users/bulk/create '{"users":[{"name":"user1","expires_in_days":7},{"name":"user2","expires_in_days":7}]}'
wp POST /users/bulk/update '{"ids":[1,2,3],"changes":{"traffic_limit_gb":200,"reset_days":30}}'
wp POST /users/bulk/extend '{"ids":[1,2,3],"days":30}'
```

### Протоколы (inbounds)

| Метод  | Путь                              | Права | Описание                                 |
|--------|-----------------------------------|-------|------------------------------------------|
| GET    | `/inbounds`                       | read  | Все протоколы                            |
| GET    | `/inbounds/kinds`                 | read  | Поддерживаемые типы и их поля            |
| GET    | `/inbounds/presets`               | read  | Четыре стандартных протокола             |
| POST   | `/inbounds`                       | full  | Создать (ключи создаются сами)           |
| GET    | `/inbounds/{id}`                  | read  | Один протокол                            |
| PATCH  | `/inbounds/{id}`                  | full  | Изменить имя, порт, SNI и прочее         |
| DELETE | `/inbounds/{id}`                  | full  | Удалить (убирается и из списков доступа пользователей) |
| POST   | `/inbounds/{id}/enable`           | full  | Включить                                 |
| POST   | `/inbounds/{id}/disable`          | full  | Выключить                                |
| POST   | `/inbounds/{id}/regenerate-keys`  | full  | Новые ключи REALITY (ссылки меняются)    |
| POST   | `/inbounds/{id}/regenerate-path`  | full  | Новый путь XHTTP (ссылки меняются)       |
| GET    | `/inbounds/{id}/users`            | read  | Кому доступен протокол                   |
| POST   | `/inbounds/{id}/grant`            | full  | Дать доступ. Тело: `{"ids": [1,2]}`      |
| POST   | `/inbounds/{id}/revoke`           | full  | Забрать доступ. Тело: `{"ids": [1,2]}`   |
| GET    | `/inbounds/{id}/traffic`          | read  | Трафик протокола                         |
| POST   | `/inbounds/{id}/reset-traffic`    | full  | Обнулить трафик протокола                |

#### Поля протокола

| Поле            | Для каких типов        | Описание                                                  |
|-----------------|------------------------|-----------------------------------------------------------|
| `kind`          | все                    | **Обязательно при создании.** `vless-reality`, `vless-xhttp-reality`, `vless-tls`, `vless-xhttp-tls`, `hysteria2`. Изменить нельзя |
| `port`          | все                    | **Обязательно при создании.** 1–65535                     |
| `name`          | все                    | Название в клиенте, 1–100 символов. По умолчанию равно `kind` |
| `enabled`       | все                    | Включен                                                   |
| `sort`          | все                    | Порядок в подписке 0–10000. Новые добавляются в конец     |
| `fingerprint`   | vless-*                | `chrome` (по умолчанию), `firefox`, `safari`, `ios`, `android`, `edge`, `random`, `randomized` |
| `sni`           | *-reality              | Сайт маскировки. По умолчанию выбирается автоматически    |
| `target`        | *-reality              | `host:port` для REALITY. Если указан только `sni`, становится `sni:443` |
| `path`          | *-xhttp-*              | Путь XHTTP, по умолчанию случайный                        |
| `mode`          | *-xhttp-*              | `auto` (по умолчанию), `packet-up`, `stream-up`, `stream-one` |
| `obfs_password` | hysteria2              | Пароль обфускации Salamander, 8–100 символов `A-Za-z0-9_-`. `null` — выключить |

Поле, которое не подходит типу, отклоняется с `422`. Порт 80/tcp и порт API заняты всегда. TCP и UDP считаются отдельно, поэтому Hysteria на 443/udp и REALITY на 443/tcp не мешают друг другу.

```bash
wp POST /inbounds '{"kind":"vless-reality","port":8880,"name":"🇩🇪 Reality","sni":"www.samsung.com"}'
wp POST /inbounds '{"kind":"hysteria2","port":8443,"obfs_password":"SecretObfs123"}'
wp PATCH /inbounds/2 '{"port":2083,"mode":"packet-up"}'
wp POST /inbounds/2/grant '{"ids":[5,6]}'
```

Ответ `GET /inbounds/{id}` содержит поля строки, опции (без приватного ключа), `protocol` (`tcp`/`udp`) и `total` (трафик).

Если выдать (`grant`) доступ пользователю с `inbounds: null`, ничего не меняется — у него и так есть доступ ко всем. `revoke` для такого пользователя превращает `null` в явный список всех протоколов без этого.

### REALITY

| Метод | Путь               | Права | Описание                                        |
|-------|--------------------|-------|-------------------------------------------------|
| GET   | `/reality/targets` | read  | Проверить встроенные сайты маскировки с этого сервера |
| POST  | `/reality/probe`   | full  | Проверить свой сайт. Тело: `{"host": "www.example.com"}` |
| GET   | `/reality/keys`    | full  | Сгенерировать пару ключей x25519 и short_id     |

```bash
wp GET /reality/targets
# {"items":[{"host":"www.amd.com","ok":true,"h2":true,"latency_ms":24}, ...]}
```

Сайт подходит, если поддерживает TLS 1.3 и HTTP/2 (`"ok": true`). Сайт маскировки (`sni`, `target`) должен указывать на публичный IP: адреса вроде `127.0.0.1` или `10.x.x.x` отклоняются.

### Статистика

| Метод | Путь                  | Права | Query                               | Описание                     |
|-------|-----------------------|-------|-------------------------------------|------------------------------|
| GET   | `/stats`              | read  |                                     | Число пользователей по статусам, онлайн, общий трафик |
| GET   | `/stats/online`       | read  |                                     | Кто онлайн и с каких IP       |
| GET   | `/stats/top`          | read  | `limit` 1–100, по умолчанию 10      | Топ по трафику               |
| GET   | `/stats/daily`        | read  | `days` 1–400, по умолчанию 30       | Трафик сервера по дням (UTC) |
| GET   | `/stats/inbounds`     | read  |                                     | Трафик по протоколам         |
| GET   | `/stats/expiring`     | read  | `days` 1–365, по умолчанию 3        | У кого скоро закончится срок |
| GET   | `/stats/low-traffic`  | read  | `percent` 1–100, по умолчанию 80    | Кто израсходовал не меньше N % лимита |

```bash
wp GET /stats
# {"users":{"active":40,"disabled":2,"expired":10,"limited":5,"total":57,"online":12},
#  "traffic":{"up":123456789,"down":987654321},"inbounds":4,"core_running":true}

wp GET '/stats/expiring?days=3'
# {"items":[{"id":7,"name":"ivan","external_id":"123456789","expires_at":1764600000}]}
```

`/stats/expiring` и `/stats/low-traffic` удобно опрашивать ботом для напоминаний. Трафик собирается каждые 10 секунд. Посуточная статистика хранится 400 дней.

### Ядро Xray

| Метод  | Путь             | Права | Описание                                              |
|--------|------------------|-------|-------------------------------------------------------|
| GET    | `/core`          | read  | Включено ли, работает ли, версия, PID, ошибка, состояние обновлений |
| POST   | `/core/start`    | full  | Запустить                                             |
| POST   | `/core/stop`     | full  | Остановить. Состояние сохраняется после перезагрузки VPS |
| POST   | `/core/restart`  | full  | Перезапустить                                         |
| GET    | `/core/version`  | read  | Версия                                                |
| GET    | `/core/config`   | full  | Итоговый конфиг Xray (с приватными ключами)           |
| POST   | `/core/validate` | full  | Проверить текущий конфиг через `xray run -test`       |
| GET    | `/core/logs`     | full  | Логи Xray. Query: `lines` 1–2000 (по умолчанию 200), `contains` — фильтр |
| DELETE | `/core/logs`     | full  | Очистить буфер логов                                  |
| GET    | `/core/update`   | read  | Есть ли новая версия                                  |
| POST   | `/core/update`   | full  | Обновить до последней или указанной версии. Тело: `{"version": "v26.11.9"}` (необязательно) |
| POST   | `/core/rollback` | full  | Вернуть предыдущую версию                             |

```bash
wp GET /core/update
# {"current":"v26.10.1","latest":"v26.11.9","update_available":true}

wp POST /core/update
# {"updated":true,"previous":"v26.10.1","version":"v26.11.9"}
```

Как работает обновление:

1. Скачивается бинарник, проверяется SHA-256 и версия.
2. Текущий конфиг проверяется новым бинарником.
3. Xray перезапускается. Если новая версия не стартовала, автоматически возвращается старая.
4. Неудачные версии запоминаются, и автообновление их пропускает. После `rollback` откатанная версия тоже попадает в этот список.

Если Xray упал, он перезапускается автоматически (проверка каждые 3 секунды).

### Резервная копия

| Метод | Путь              | Права | Описание                                              |
|-------|-------------------|-------|-------------------------------------------------------|
| GET   | `/backup`         | full  | Пользователи, протоколы, ключи и настройки в одном JSON |
| POST  | `/backup/restore` | owner | Восстановить с **заменой** текущих данных             |

```bash
wp GET /backup > willpn-backup.json
curl -sk -X POST -H "Authorization: Bearer $TOKEN" --data-binary @willpn-backup.json $API/backup/restore
# {"users":57,"inbounds":4,"applied":true}
```

При восстановлении:

- Пользователи, протоколы и посуточный трафик заменяются целиком. Токены, сертификат и журнал событий не трогаются.
- `host` и порт API остаются текущими, поэтому бэкап можно перенести на другой сервер: ссылки сами получат новый IP.
- Данные проверяются полностью до записи. Если что-то невалидно, ничего не меняется.
- Лимит тела — 32 МБ, до 100 000 пользователей.

> Бэкап содержит ключи всех пользователей. Храните его как секрет.

### Защита и логи

| Метод | Путь                | Права | Описание                                             |
|-------|---------------------|-------|------------------------------------------------------|
| GET   | `/security`         | full  | Заблокированные IP, счётчики, лимиты, `api_allow_ips` |
| POST  | `/security/ban`     | full  | Заблокировать IP. Тело: `{"ip": "203.0.113.5", "minutes": 1440}` (`minutes` необязательно, по умолчанию сутки) |
| POST  | `/security/unban`   | full  | Разблокировать IP. Тело: `{"ip": "203.0.113.5"}`     |
| GET   | `/logs`             | full  | Логи из файлов. Query: `file`, `lines` 1–5000 (по умолчанию 200), `contains` — фильтр |

`file` — один из логов:

| `file`     | Что в нём                                                          |
|------------|--------------------------------------------------------------------|
| `willpn`   | Работа службы: запуск, ошибки, сертификаты, обновления, все события аудита (по умолчанию) |
| `access`   | Каждый запрос к API: IP, метод, путь, код, размер, время. Токены подписок в путях скрыты (`/sub/***`) |
| `security` | Баны и разбаны с причиной                                          |
| `xray`     | Вывод Xray                                                         |

```bash
wp GET /security
# {"banned":[{"ip":"198.51.100.7","seconds_left":1650,"reason":"bad token"}],"banned_total":3,
#  "dropped_connections":1520,"watched_ips":4,"limits":{...},"api_allow_ips":[]}

wp POST /security/unban '{"ip":"198.51.100.7"}'
wp GET '/logs?file=security&lines=50'
wp GET '/logs?file=access&contains=401'
```

Баны хранятся в памяти и сбрасываются при перезапуске службы. Адреса `127.0.0.1` и `::1` никогда не блокируются.

### Подписка (публичная)

```
GET https://<host>:<порт>/sub/<sub_token>
```

Токен не нужен — адрес подписки сам является секретом. Адрес возвращается в поле `subscription_url` пользователя.

| `format`           | Ответ                                                  |
|--------------------|--------------------------------------------------------|
| `base64` (по умолчанию) | Все ссылки через `\n`, в base64 — стандарт для v2rayNG, Hiddify, Streisand, NekoBox и др. |
| `plain`            | Те же ссылки обычным текстом                           |
| `json`             | `{"name","status","expires_at","traffic_limit","used","links":[...]}` |

Заголовки ответа, которые понимают клиенты:

```
Profile-Title: base64:<название подписки>
Profile-Update-Interval: 12
Subscription-Userinfo: upload=123; download=456; total=107374182400; expire=1766992000
```

Если пользователь не `active`, подписка возвращает пустой список ссылок (код 200), чтобы клиент показал, что доступ закончился.

---

## Типовые сценарии

### Телеграм-бот продаёт подписку на месяц

```bash
# покупка
wp POST /users '{"name":"tg_123456789","external_id":"123456789","expires_in_days":30,"traffic_limit_gb":200,"reset_days":30}'
# -> отдать пользователю subscription_url

# продление
ID=$(wp GET /users/by-external-id/123456789 | jq '.items[0].id')
wp POST /users/$ID/extend '{"days":30}'

# напоминания раз в день
wp GET '/stats/expiring?days=3'
wp GET '/stats/low-traffic?percent=90'
```

### Отдельный токен для бота

```bash
sudo willpn api POST tokens '{"name":"bot","scope":"full"}'
```

Главный токен остаётся только у вас. Если токен бота утёк, отзовите его через `DELETE /tokens/{id}`.

### Перенос на новый сервер

```bash
# на старом
wp GET /backup > backup.json
# на новом: установить WillPn, затем
curl -sk -X POST -H "Authorization: Bearer $NEW_TOKEN" --data-binary @backup.json https://NEW_IP:2087/api/v1/backup/restore
```

Ключи и адреса подписок (`sub_token`) сохраняются, меняется только адрес сервера в ссылках. Если `host` — домен, перенаправьте его на новый IP, и клиенты обновятся сами. Если `host` — IP, пользователям нужно выдать новый `subscription_url`, потому что старый указывает на старый сервер.

### Привязать домен вместо IP

```bash
wp PATCH /settings '{"host":"vpn.example.com"}'
```

A-запись домена должна указывать на сервер, а порт 80/tcp должен быть открыт. Let's Encrypt будет запрошен автоматически.

---

## Как это устроено

```
           HTTPS :2087                       :443 tcp/udp, :2053, :8443 ...
клиент API ───────────▶ willpn serve ──────▶ xray (дочерний процесс)
бот / curl              │  SQLite              ▲  gRPC API на 127.0.0.1:<случайный порт>
                        │  фоновые задачи ─────┘  (статистика, онлайн, горячее добавление)
                        └─ lego (:80) ──▶ Let's Encrypt
```

Код (`willpn/`):

| Файл             | Назначение                                                       |
|------------------|------------------------------------------------------------------|
| `cli.py`         | Точка входа: `serve`, `init`, `info`, `token`, `api`, `health`, `port` |
| `app.py`         | Инициализация, авторизация, фоновые задачи                       |
| `core.py`        | Процесс Xray: запуск, горячее добавление, счётчики, обновление с откатом |
| `config.py`      | Сборка конфига Xray из базы                                      |
| `links.py`       | Ссылки `vless://`, `hysteria2://` и подписка                     |
| `certs.py`       | Let's Encrypt через lego и самоподписанный сертификат            |
| `release.py`     | Загрузка Xray и lego с GitHub с проверкой SHA-256                |
| `reality.py`     | Проверка сайтов маскировки и генерация ключей x25519             |
| `db.py`          | SQLite и транзакции                                              |
| `schema.py`      | Описание и валидация полей (из него же строится OpenAPI)         |
| `http_server.py` | HTTPS-сервер с лимитами и таймаутами                             |
| `router.py`      | Маршрутизация и генерация OpenAPI                                |
| `routes/`        | Обработчики API по разделам                                      |
| `system.py`      | Данные о CPU, памяти, диске и сети                               |
| `guard.py`       | Ограничение частоты соединений и автоматические баны по IP       |

Фоновые задачи:

| Интервал   | Задача                                                                    |
|------------|---------------------------------------------------------------------------|
| 3 с        | Watchdog: перезапустить Xray, если он упал                                |
| 10 с       | Собрать трафик и онлайн, сбросить периоды, отключить истёкших и превысивших лимит |
| 30 с       | Проверить, пора ли продлевать сертификат (реально — раз в 6 ч)            |
| 5 мин      | Проверить, пора ли обновлять Xray                                         |
| 1 сутки    | Удалить трафик старше 400 дней и события сверх последних 5000             |

Запуск без установщика (для разработки, только Linux):

```bash
export WILLPN_DATA=./data
python3 -m willpn init --host 127.0.0.1
python3 -m willpn serve
```

Переменная `WILLPN_ACME_DIRECTORY` задаёт другой ACME-сервер, например staging Let's Encrypt.

---

## Файлы на сервере

| Путь                                  | Что это                                         |
|---------------------------------------|-------------------------------------------------|
| `/opt/willpn/app/`                    | Код                                             |
| `/opt/willpn/install.sh`              | Копия установщика (для `update`/`uninstall`)    |
| `/var/lib/willpn/willpn.db`           | База: пользователи, ключи, главный токен        |
| `/var/lib/willpn/bin/xray`, `lego`    | Бинарники (`xray.prev` — предыдущая версия)     |
| `/var/lib/willpn/tls/`                | Текущий сертификат и ключ                       |
| `/var/lib/willpn/acme/`               | Данные lego                                     |
| `/var/lib/willpn/xray.json`           | Последний конфиг Xray                           |
| `/var/lib/willpn/logs/`               | `willpn.log`, `access.log`, `security.log`, `xray.log` с ротацией: по 5 архивов на файл, 10–20 МБ каждый (всего до ~360 МБ) |
| `/var/lib/willpn/ports`               | Список портов для файрвола                      |
| `/etc/willpn/repo`, `branch`          | Откуда обновляться                              |
| `/etc/systemd/system/willpn*.{service,path}` | Службы                                   |
| `/usr/bin/willpn`                     | Консольная команда                              |
| `/usr/local/sbin/willpn-firewall`     | Открывает порты из `ports` (запускается при его изменении) |
| `/etc/sysctl.d/99-willpn.conf`        | BBR и UDP-буферы                                |

---

## Безопасность

### Защита

**Автоматические баны.** У каждого IP есть счётчик нарушений за 10 минут. На 10 баллах IP блокируется на 30 минут: его соединения сбрасываются сразу, ещё до TLS-рукопожатия, поэтому почти не тратят ресурсы сервера.

| Нарушение                                              | Баллы  |
|--------------------------------------------------------|--------|
| Неверный или отсутствующий токен                       | 1      |
| Несуществующий путь (сканеры: `/.env`, `/wp-login.php`) | 1      |
| Несуществующая подписка `/sub/...`                     | 1      |
| Обращение к API с адреса не из `api_allow_ips`         | 1      |
| Неудачное TLS-рукопожатие, битый HTTP-запрос           | 0,5    |
| Больше 16 одновременных соединений                     | 0,1    |
| Соединение сверх лимита частоты                        | 0,05   |

**Защита от флуда (DoS).**
- Ограничение частоты: 10 новых соединений в секунду с IP, всплеск до 40. Лишние соединения сбрасываются (RST) до TLS.
- Не больше 256 одновременных соединений и 16 с одного IP.
- Таймауты против медленных клиентов (slowloris): 5 с на TLS, 10 с на чтение, 20 с на весь запрос.
- Лимиты размера тела, числа query-параметров (50) и длины чисел в JSON (40 символов) — против атак через парсер.
- Ядро: SYN cookies, увеличенные очереди соединений, отключены ICMP-редиректы и source routing (`/etc/sysctl.d/99-willpn.conf`).
- Xray: явные таймауты рукопожатия и простоя соединений.

> Ни один сервер не выдержит в одиночку объёмную DDoS-атаку, которая забивает канал. От такой атаки защищает только провайдер или сервис вроде Cloudflare Spectrum / DDoS-Guard. WillPn защищает от атак на уровне приложения: подбора, сканирования и флуда соединениями.

**API.**
- Главный токен состоит из 64 случайных байт, подобрать его невозможно. Сравнение идёт за постоянное время, а токен длиннее 200 символов отклоняется без хеширования.
- `api_allow_ips` закрывает API для всех, кроме своих адресов.
- Неавторизованный запрос к любому пути под `/api/` получает `401`, а не `404`, поэтому сканер не узнает список методов.
- TLS 1.2+ только с шифрами ECDHE + AES-GCM / ChaCha20, без сжатия и пересогласования.
- Заголовки `Content-Security-Policy`, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`. Сервер представляется как `nginx`.

**VPN-пользователи.**
- Заблокирован доступ к частным сетям и к localhost сервера, в том числе через домены, которые туда указывают (`domainStrategy: IPIfNonMatch`). Поэтому пользователь VPN не доберётся до внутреннего API Xray и других локальных служб.
- По умолчанию заблокированы BitTorrent и исходящий порт 25.

**SSRF.** Сайт маскировки REALITY и `POST /reality/probe` принимают только домены с публичными IP. Проверка `/reality/probe` подключается к уже проверенному адресу, поэтому подмена DNS (rebinding) на ней не сработает. Для `target` адрес проверяется при сохранении, а дальше домен резолвит сам Xray.

**Загрузки.** Xray и lego скачиваются только по HTTPS, перенаправления на HTTP отклоняются, SHA-256 проверяется.

**Система.**
- Служба работает от пользователя `willpn` и может писать только в `/var/lib/willpn`. Включена песочница systemd: `ProtectSystem=strict`, `NoNewPrivileges`, единственная привилегия `CAP_NET_BIND_SERVICE`, фильтр системных вызовов `@system-service`, `RestrictNamespaces`, `ProtectProc=invisible`, `ProtectKernel*`, `ProtectClock`, `TasksMax=4096`.
- Права на файлы данных и логов — `0600`/`0700`.
- Дополнительные токены хранятся только в виде SHA-256. Главный токен хранится в базе в открытом виде, чтобы `willpn info` мог его показать.
- Скрипт файрвола и `willpn logs` читают файлы от имени `willpn`, поэтому служба не может через них получить доступ root.
- Токен `read` видит ссылки и ключи пользователей. Не давайте его тем, кому не дали бы сами ссылки.

### Логи

Логи хранятся в `/var/lib/willpn/logs/` и переживают перезагрузку. Кроме того, служба пишет в journald (`sudo willpn logs`).

```bash
sudo willpn logs security        # баны в реальном времени
sudo willpn logs access          # все запросы к API
wp GET '/logs?file=willpn&contains=error'
```

Каждый файл ротируется сам: при достижении 10 МБ (`willpn`, `security`) или 20 МБ (`access`, `xray`) начинается новый, хранятся 5 предыдущих.

---

## Решение проблем

| Проблема                                  | Что делать                                                    |
|-------------------------------------------|---------------------------------------------------------------|
| `Cannot detect the public IP`             | Укажите `--ip 1.2.3.4`                                        |
| `Cannot download. Is the repository public?` | Проверьте, что репозиторий [PlaySkam/WillPnUi](https://github.com/PlaySkam/WillPnUi) публичный и ветка `main` существует |
| В `willpn info` ошибка Let's Encrypt      | Откройте 80/tcp в облачном файрволе. Повтор идёт раз в час, или `wp POST /certificate/renew` |
| Клиент не подключается                    | Откройте порты протоколов (TCP и UDP для Hysteria) в облачном файрволе |
| `applied: false` в ответе                 | Смотрите `core_error`, `wp GET /core/logs`, `sudo willpn logs` |
| Xray не обновляется                       | `wp GET /core` → поле `update.error`                          |
| Служба не стартует                        | `sudo willpn logs` или `journalctl -u willpn -n 100`          |
| Потерян токен                             | `sudo willpn info` или `sudo willpn token rotate`             |
| API сбрасывает соединение                 | Ваш IP забанен. На сервере: `sudo willpn api GET security`, затем `sudo willpn api POST security/unban '{"ip":"ВАШ_IP"}'` |
| API отвечает `404` на всё                 | Ваш IP не входит в `api_allow_ips`: `sudo willpn api PATCH settings '{"api_allow_ips":[]}'` |
