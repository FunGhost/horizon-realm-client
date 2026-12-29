# Horizon Realm — Open-Source Client & Launcher

Открытый репозиторий клиента, манифестов автообновления, модов (`.hmod`) и **Horizon Realm Launcher** для сети **Horizon Realm** (`mc.bms-creator.ru:25565`).

## Зачем этот репозиторий открыт
- Вы видите **весь** исходный код лаунчера (`launcher/horizon_realm_launcher.py` — чистый Python stdlib + Tkinter, без скрытых бинарников).
- Движок `horizon-client` скачивается напрямую с **официальных релизов** [`horizon-rust/horizon`](https://github.com/horizon-rust/horizon/releases) с проверкой **`SHA256SUMS`**.
- Ресурспак и каждый автообновляемый мод проверяются по **SHA-256** из живого манифеста **`https://mc.bms-creator.ru/packs/manifest.json`** (зеркало: [`manifests/launcher-manifest.json`](manifests/launcher-manifest.json)).
- **Файлы Minecraft (Mojang) НЕ распространяются** — используется ваша собственная копия `26.4.1`.

## Быстрый старт (Horizon Realm Launcher)
1. Запустите `python launcher/horizon_realm_launcher.py` (или скачайте собранный `HorizonRealmLauncher.exe` из вкладки **Releases**, собранный открытым GitHub Actions workflow [`.github/workflows/build-launcher.yml`](.github/workflows/build-launcher.yml) с `SHA256SUMS`).
2. Укажите никнейм и (при необходимости) папку вашей копии Minecraft `26.4.1`.
3. Нажмите **`ИГРАТЬ`** — лаунчер сам:
   - проверит статус `mc.bms-creator.ru:25565`,
   - скачает/обновит закреплённый `horizon-client` (`26.4.1`),
   - скачает/обновит ресурспак `horizon-realm-pack.zip`,
   - скачает/обновит все включённые `.hmod`-моды и удалит устаревшие,
   - запустит игру прямо на **`mc.bms-creator.ru:25565`**.

## Проверка без GUI (CLI)
```bash
python launcher/horizon_realm_launcher.py --check-only
```

## Как обновлять моды для всех игроков
1. Соберите/проверьте `.hmod` и посчитайте его `sha256`.
2. Выложите файл в GitHub Releases или на `https://mc.bms-creator.ru/packs/`.
3. Включите запись в `manifest.json` (`"enabled": true`, `"url": "..."`, `"sha256": "..."`).
4. При следующем нажатии **`ИГРАТЬ`** лаунчер сам подтянет обновление у всех игроков!

## Лицензия
Код лаунчера и манифесты — [MIT](LICENSE).  
Движок Horizon (`horizon-rust/horizon`) — отдельно под `LGPL-3.0`.  
Minecraft принадлежит Mojang AB / Microsoft.
