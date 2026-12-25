# Horizon Realm — Client Pack

Открытый репозиторий клиентских манифестов, профилей версий и `.hmod`-модов для сети **Horizon Realm** под **официальный Horizon Launcher** (`horizon-rust/horizon`).

## Зачем этот репозиторий открыт

- Вы видите каждый файл, который использует клиент.
- Движок **не пересобирается из неизвестного `.exe`** — используется официальный **Horizon Launcher** (`https://playhorizon.dev` / `https://github.com/horizon-rust/horizon/releases`).
- Каждый файл модпака проверяется по **SHA-256** (хэши фиксируются в `manifests/` через GitHub Actions CI).
- Серверная игровая логика миров (`lobby`, `rpg`, `roguelike`) живёт отдельно в приватном репозитории и не требует от игрока установки лишнего исполняемого кода.

## Как подключиться

1. Установите официальный **Horizon Launcher** с [релизов Horizon](https://github.com/horizon-rust/horizon/releases) или с сайта [playhorizon.dev](https://playhorizon.dev).
2. Зарегистрируйтесь на сайте **`https://mc.bms-creator.ru`** (единый аккаунт для сайта и входа на сервер — подходит и лицензия, и безлицензионный вход).
3. В лаунчере выберите версию Minecraft / профиль из `manifests/versions.json`.
4. Добавьте сервер: **`mc.bms-creator.ru:25565`** (вход прямо в лобби выбора миров: **RPG** / **Roguelike**).
5. В лобби выполните `/login <пароль>` (или используйте логин на сайте при подключении — пароль совпадает с сайтом).

## Выбор версий и профилей

Актуальные профили хранятся в [`manifests/versions.json`](manifests/versions.json):

| Профиль | Назначение |
| --- | --- |
| `stable` | Основная проверенная версия для игры на `mc.bms-creator.ru` |
| `rpg-beta` | Тестовая ветка мира RPG |
| `roguelike-dev` | Тестовая ветка мира Roguelike |

## Автообновление

GitHub Actions workflow [`.github/workflows/watch-horizon-upstream.yml`](.github/workflows/watch-horizon-upstream.yml) отслеживает новые релизы `horizon-rust/horizon` и открывает PR с обновлением манифеста. Обновление в `stable` попадает только после проверки на сервере.

## Лицензия

Код, манифесты и собственные клиентские моды в этом репозитории распространяются под лицензией [MIT](LICENSE).  
Движок Horizon (`horizon-rust/horizon`) распространяется отдельно под лицензией LGPL-3.0.  
Minecraft принадлежит Mojang AB / Microsoft.
