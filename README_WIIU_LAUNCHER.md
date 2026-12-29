# wiiu_launcher — ПК как консоль Wii U (Cemu + Sunshine + Switch)

> **[Сделано ИИ Deepseek]**

## Файлы
- `wiiu_launcher.py` — оркестратор.
- `config.json` — пути, второй монитор, `titles` (33 системных тайтла из `mlc01`, включая Wii U Menu и Mii Maker).
- `run_wiiu_launcher.bat` — запуск двойным кликом.
- `fix_sunshine_minus.bat` — однократно запустить от имени администратора: ставит `back_button_timeout = -1` в конфиг Sunshine, чтобы **Minus/BACK** на Switch не эмулировал Home/Guide (и перезапускает `SunshineService`).
- `wiiu_launcher.log` — лог работы.

## Проверка окружения
```bat
run_wiiu_launcher.bat --check
run_wiiu_launcher.bat --rescan
```
Найдено на этом ПК:
- `C:\Users\maksk\Desktop\Cemu_2.6\Cemu.exe` (Cemu 2.6)
- `C:\Users\maksk\AppData\Roaming\Cemu\log.txt`
- `C:\Users\maksk\AppData\Roaming\Cemu\mlc01`
- Виртуальный дисплей: **MTT Virtual Display Driver (VDD)**, служба `Xvdd` (RUNNING), настройки `C:\VirtualDisplayDriver\vdd_settings.xml`, управление `Desktop\VDD.Control.25.7.23\VDD Control.exe`
- **Sunshine**: `SunshineService` (RUNNING), `C:\Program Files\Sunshine`, `output_name = {d54a4360-26df-5f1a-b161-298c03c03b66}`

> В `mlc01\usr\title` сейчас нет установленных игр — только системные тайтлы. Установите игры в Cemu (или положите `.wua` в `mlc01`) и выполните `run_wiiu_launcher.bat --rescan`.

## Запуск
```bat
run_wiiu_launcher.bat
```
Скрипт:
1. Запускает `Cemu.exe -f -g <...\10040200\code\men.rpx>` (Wii U Menu).
2. Читает новые строки `log.txt`; при запросе другого Title ID из `titles` (кроме меню и апплетов `00050030-*`) убивает Cemu и запускает нужный `.rpx` / `.wua`.
3. При переключении приложений заставка-оверлей **сначала** поднимается поверх всего (topmost, принудительно переподнимается каждые 200 мс через Win32 `SetWindowPos`), и только потом останавливается старый Cemu и запускается новый — перезапуск эмулятора и чёрный экран загрузки не видны. Заставка держится, пока Cemu не напишет в `log.txt` `------- Loaded title -------` / `------- Run title -------` (но не дольше `max_seconds`), плюс `min_seconds` и `settle_seconds` после загрузки. Показывается `bootTvTex.tga` на основном мониторе и `bootDrcTex.tga` на втором (Pillow + tkinter, fullscreen), играет `bootSound.btsnd` (raw PCM 48 kHz, 2 ch, 16-bit BE, без 8 байт заголовка). Если загрузочная картинка тайтла чёрная/пустая (так у большинства системных приложений) — лаунчер сам собирает заставку **в стиле Wii U**: синий градиент со свечением, надпись «Wii U», иконка приложения со скруглёнными углами и тенью, название, логотип Nintendo и анимированные точки загрузки. Отключается ключом `"fallback": false` в `config.json -> boot_screens`.
4. Находит окно GamePad (в английской локализации Cemu — `GamePad View`, в русской — «Окно GamePad»), ставит `WS_POPUP` и переносит на второй монитор.
5. Опрашивает `XInputGetStateEx` (ординал 100 `xinput1_4.dll`): кнопка Guide (`0x0400`) закрывает игру и возвращает Wii U Menu.
6. Если Cemu завершился, пока запущено приложение/игра (не Wii U Menu), лаунчер автоматически перезапускает Wii U Menu (`"relaunch_menu_on_exit": true`). Закрытие самого меню (или Ctrl+C в консоли лаунчера) завершает лаунчер.

## Кнопки Switch (Capture и Minus)
- **Capture** в Moonlight переключал режим «клавиатура-мышь» (mouse emulation): в этом режиме геймпад на ПК не передаётся, а Minus начинает крутить экран на Switch. В `setup_wiiu_pad.sh` шаблон `~/wiiu_pad_autostart.sh` теперь задаёт `SDL_GAMECONTROLLERCONFIG` без `misc1` для геймпадов Nintendo Switch — Capture перестаёт переключать режим, Minus снова работает как обычная кнопка BACK. Если `~/wiiu_pad_autostart.sh` уже создан на Switch — перезапустите `setup_wiiu_pad.sh` (или скопируйте блок `export SDL_GAMECONTROLLERCONFIG=...` из шаблона в свой скрипт) и запускайте Moonlight через этот скрипт. Долгое удержание **Plus/Start** (~0.75 с) в Moonlight тоже включает/выключает этот режим — не держите Plus.
- **Minus/BACK**: на ПК запустите `fix_sunshine_minus.bat` (нужны права администратора) — `back_button_timeout` станет `-1`, и Minus перестанет срабатывать как Home/Guide. Возврат в меню — кнопкой **Home** на Switch.

Полезные ключи: `--check`, `--rescan`, `--no-splash`, `--no-sound`, `--title 00050010-1004A200`, `--test-splash 00050010-1004A200`, `--verbose`.

## Финальное подключение со Switch (L4T Ubuntu)
1. На Switch подключитесь к той же Wi-Fi-сети, что и ПК, и узнайте IP Switch (`hostname -I`). При желании запустите `sudo bash /boot/firmware/setup_wiiu_pad.sh` (SSH, Moonlight, утилиты).
2. Установите/запустите на Switch **Moonlight** (`moonlight-qt`), нажмите «Add PC» и введите IP ПК (например `192.168.0.111`).
3. На ПК откройте веб-интерфейс Sunshine `https://<IP-ПК>:47990` (логин/пароль вы задавали при установке Sunshine) и подтвердите PIN, который покажет Moonlight на Switch.
4. В Moonlight выберите приложение **Desktop** (или добавьте в Sunshine приложение `wiiu_launcher.bat`, чтобы запускать консоль прямо с Switch).
5. В Windows убедитесь, что виртуальный монитор VDD включён и имеет разрешение **854x480** (VDD Control / «Параметры экрана»); он должен стоять вторым. Тогда `GamePad View` уедет на него, а Moonlight будет транслировать его на экран Switch (в Moonlight выберите этот дисплей / режим GamePad).
6. Запустите `run_wiiu_launcher.bat` на ПК. В Wii U Menu выбирайте игру — лаунчер сам перезапустит Cemu с загрузочным экраном. Кнопка **Home** на контроллере Switch (через Moonlight как Guide) вернёт в меню.
