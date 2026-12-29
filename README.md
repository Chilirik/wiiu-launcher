# wiiu_launcher — ПК как консоль Wii U (Cemu + Sunshine + Switch)

> **[Сделано ИИ Deepseek]**

Превращает обычный Windows-ПК в «консоль Wii U»: на основном мониторе идёт телевизионная картинка
(Cemu), а Nintendo Switch с L4T Ubuntu и Moonlight работает как Wii U GamePad (второй экран 854×480).
Лаунчер сам запускает Cemu, показывает заставки при переключении игр, перебрасывает окно GamePad
на виртуальный монитор, возвращает в Wii U Menu по кнопке Home и поднимает меню после выхода из игры.

## Содержание

- [Как это работает](#как-это-работает)
- [Что нужно](#что-нужно)
- [Состав репозитория](#состав-репозитория)
- [Быстрый старт](#быстрый-старт)
- [Настройка Cemu](#настройка-cemu)
- [Настройка Sunshine](#настройка-sunshine)
- [Виртуальный дисплей (VDD)](#виртуальный-дисплей-vdd)
- [Настройка Switch](#настройка-switch)
- [Запуск лаунчера и ключи CLI](#запуск-лаунчера-и-ключи-cli)
- [config.json](#configjson)
- [Кнопки Switch и исправление Minus/Capture](#кнопки-switch-и-исправление-minuscapture)
- [Как работает лаунчер внутри](#как-работает-лаунчер-внутри)
- [Частые проблемы](#частые-проблемы)
- [Ограничения](#ограничения)

## Как это работает

```
┌──────────────── Nintendo Switch (L4T Ubuntu) ────────────────┐
│  Moonlight-Qt  ←  поток 854×480 (Wii U GamePad)              │
└──────────────────────────────┬───────────────────────────────┘
                               │ Wi-Fi / LAN
┌──────────────────────────────▼───────────────────────────────┐
│ Windows-ПК                                                    │
│                                                               │
│  MTT Virtual Display Driver (Xvdd) — второй монитор 854×480   │
│      ▲                                                        │
│      │ окно GamePad View (Cemu)                               │
│  Cemu.exe -f -g men.rpx  ←  wiiu_launcher.py                  │
│      │                          │                             │
│      │ Wii U Menu / игры       ├─ заставки bootTv/bootDrc     │
│      │                         ├─ bootSound.btsnd              │
│      │                         └─ Home (Guide) → перезапуск   │
│      ▼                                                        │
│  основной монитор (TV)   ◄── SunshineService захватывает VDD  │
└───────────────────────────────────────────────────────────────┘
```

Коротко:

1. `wiiu_launcher.py` читает `config.json` и запускает `Cemu.exe -f -g <Wii U Menu>`.
2. Следит за новыми строками `Cemu\log.txt`. Когда игра/приложение просит другой Title ID,
   перезапускает Cemu с нужным `.rpx` / `.wua`.
3. На время перезапуска показывает заставку игры (`bootTvTex.tga` на основном мониторе,
   `bootDrcTex.tga` на виртуальном 854×480) и проигрывает `bootSound.btsnd`.
4. Находит окно GamePad View и переносит его на второй (виртуальный) монитор без рамок.
5. Sunshine транслирует виртуальный монитор на Switch; Moonlight показывает его на экране Switch.
6. Кнопка Home на Switch (Guide) возвращает в Wii U Menu.
7. Если Cemu закрылся, пока запущена игра/приложение, лаунчер сам поднимает Wii U Menu.

## Что нужно

### ПК (Windows 10/11 x64)

- **Cemu 2.6+** с `mlc01` и установленными играми (проверялось на Cemu 2.6).
- **Python 3.10+** (проверялось на Python 3.15 из python.org).
  Нужны пакеты:
  - `Pillow` — обязателен для заставок;
  - `numpy` + `sounddevice` — для звука заставки (без них звук просто отключается);
  - `tkinter` — входит в установщик Python для Windows (при установке отметить Tcl/Tk).
- **Sunshine** (служба `SunshineService`) + **ViGEmBus** — виртуальный геймпад Xbox 360.
- **Виртуальный дисплей**: MTT Virtual Display Driver (`Xvdd`) или аналог, создающий второй монитор 854×480.
- Сеть между ПК и Switch; для автозапуска Switch — Wake-on-LAN (опционально).

Установка зависимостей Python:

```bat
pip install pillow numpy sounddevice
```

### Switch

- Прошивка/система **L4T Ubuntu (Noble)** (switchroot).
- **Moonlight-Qt** для L4T (ставится скриптом `setup_wiiu_pad.sh` из репозитория Moonlight L4T).
- ПК и Switch в одной сети Wi-Fi/LAN.

## Состав репозитория

| Файл | Назначение |
|---|---|
| `wiiu_launcher.py` | Сам лаунчер: запуск Cemu, слежение за логом, заставки, GamePad-окно, Home. |
| `config.json` | Пути, настройки мониторов, Sunshine/VDD, список тайтлов (`titles`). |
| `run_wiiu_launcher.bat` | Запуск лаунчера двойным кликом (сам находит Python). |
| `setup_wiiu_pad.sh` | Настройка Switch (L4T Ubuntu): SSH, Moonlight-Qt, отключение системного скриншота, шаблон автозапуска. |
| `fix_sunshine_minus.bat` | Запуск исправления Sunshine от имени администратора (UAC). |
| `fix_sunshine_minus.ps1` | Ставит `back_button_timeout = -1` в `sunshine.conf` и перезапускает `SunshineService`. |
| `wiiu_gyro_bridge.py` | DSU-мост гироскопа на ПК: отдаёт Cemu motion по UDP/DSU; `--patch-cemu` добавляет DSU-контроллер в профиль Cemu. |
| `switch_gyro_client.py` | Клиент для Switch: читает IIO gyro/accel и шлёт на ПК. |
| `README.md` | Этот файл. |
| `.gitignore` | Исключает архивы, образы, `_work/`, `_stage/`, `_sd_backup/`, логи и т.п. |

В репозиторий намеренно **не входят**: архивы прошивок, SD-образы, `mlc01` с играми,
`_work/`, `_stage/`, `_sd_backup/`, `platform-tools/`, `wiiu_launcher.log` и прочие большие/системные файлы.
Игры и Cemu каждый ставит у себя сам.

> В `config.json` записаны локальные пути автора (`C:\Users\maksk\...`). На другом ПК
> выполните `run_wiiu_launcher.bat --check` — лаунчер попробует найти Cemu/mlc01 сам
> или спросит пути, а `--rescan` пересоберёт `titles`.

## Быстрый старт

### 1. Windows: Cemu

1. Установите/распакуйте Cemu (например, `C:\Users\<имя>\Desktop\Cemu_2.6\Cemu.exe`).
2. Запустите Cemu один раз, укажите `mlc01`, установите игры (или положите `.wua`/`.wux` в `mlc01`).
3. Закройте Cemu.

### 2. Windows: Sunshine

1. Установите [Sunshine](https://github.com/LizardByte/Sunshine) как службу (`SunshineService`).
2. Убедитесь, что установлен ViGEmBus, а в `sunshine.conf`:
   ```ini
   gamepad = x360
   gamepad_driver = vigembus
   back_button_timeout = -1
   ```
   `back_button_timeout = -1` обязателен: иначе **Minus** на Switch превращается в Home/Guide.
   Проще всего один раз запустить `fix_sunshine_minus.bat` от администратора.
3. Спарьте Switch в Moonlight с Sunshine (PIN в веб-интерфейсе `https://<IP-ПК>:47990`).
4. В `sunshine.conf` пропишите `output_name` — GUID виртуального монитора, который будет
   транслироваться (в `config.json` это поле `sunshine.output_name`).

### 3. Windows: виртуальный дисплей

1. Установите драйвер виртуального дисплея (MTT VDD / `Xvdd`).
2. Создайте в нём монитор **854×480**, 60 Гц.
3. В «Параметры экрана» Windows убедитесь, что он виден как **второй** монитор
   (основной — физический; виртуальный — справа/снизу, как удобно).

### 4. Windows: лаунчер

```bat
run_wiiu_launcher.bat --check
```

Лаунчер найдёт Cemu, `log.txt`, `mlc01`, VDD и Sunshine; при необходимости спросит пути.
Затем пересоберите список тайтлов и проверьте заставку:

```bat
run_wiiu_launcher.bat --rescan
run_wiiu_launcher.bat --test-splash 00050010-1004A200
```

### 5. Switch: установка

1. Скопируйте `setup_wiiu_pad.sh` на Switch (например, на FAT32-раздел SD-карты или через `scp`).
2. Запустите на Switch:
   ```bash
   sudo bash /boot/firmware/setup_wiiu_pad.sh
   ```
   (или путь, куда скопировали; например `/media/ubuntu/SWITCH/setup_wiiu_pad.sh`).
   Скрипт идемпотентен.
3. Он создаст `~/wiiu_pad_autostart.sh`. Отредактируйте в нём:
   ```bash
   PC_IP="192.168.1.50"
   PC_MAC="AA:BB:CC:DD:EE:FF"
   STREAM_APP=""        # пусто — откроется список ПК; или имя приложения в Sunshine
   ```
4. Запустите вручную и проверьте:
   ```bash
   bash ~/wiiu_pad_autostart.sh
   ```
   Скрипт разбудит ПК (WOL), дождётся ping и запустит Moonlight на весь экран.
5. В Moonlight добавьте ПК, введите PIN в веб-интерфейсе Sunshine, выберите приложение
   (например, `Desktop` или `wiiu_launcher`), подключитесь.
6. В настройках потока Moonlight укажите дисплей/режим GamePad, соответствующий виртуальному
   монитору 854×480 (если собираетесь транслировать именно его).

### 6. Запуск консоли

```bat
run_wiiu_launcher.bat
```

Cemu откроет Wii U Menu. Выбирайте игру — лаунчер сам перезапустит Cemu с заставкой и нужным тайтлом.
Кнопка **Home** на Switch вернёт в меню.

## Настройка Cemu

В Cemu: **Options → Input settings** (или через профиль `%APPDATA%\Cemu\controllerProfiles\controller0.xml`).

Проверенная конфигурация:

- Emulated controller: **Wii U GamePad**.
- Controller API: **DirectInput**, устройство — виртуальный геймпад Sunshine
  `Controller (XBOX 360 For Windows)` (при подключённом потоке).
- Кнопки назначены в стиле Nintendo:
  - Wii U **A** ← Xbox **B**, **B** ← **A**, **X** ← **Y**, **Y** ← **X**;
  - **L/R** ← **LB/RB**, **ZL/ZR** ← триггеры;
  - **Plus** ← **Start**, стики и D-pad — как обычно.

**Важно:** в профиле должна быть привязка **Minus**. Если её нет (типовая причина «Minus не работает»),
добавьте в `controller0.xml` (Cemu при этом закрыт):

```xml
<entry>
    <mapping>10</mapping>
    <button>6</button>
</entry>
```

где `mapping 10` — Wii U Minus, `button 6` — DirectInput-кнопка Back виртуального Xbox-геймпада.
Резервная копия файла: `controller0.xml.bak`.

Можно также назначить вручную в окне Input settings: нажать поле **-** (Minus) и нажать
кнопку **Back/View** на геймпаде.

> Профиль `controller0.xml` не входит в репозиторий — он лежит в `%APPDATA%\Cemu\controllerProfiles\`.
> На новом ПК настройте его один раз по шагам выше.

## Настройка Sunshine

1. Служба должна быть запущена:
   ```powershell
   Get-Service SunshineService
   Restart-Service SunshineService
   ```
2. `C:\Program Files\Sunshine\config\sunshine.conf` (пример):
   ```ini
   back_button_timeout = -1
   gamepad = x360
   gamepad_driver = vigembus
   output_name = {d54a4360-26df-5f1a-b161-298c03c03b66}
   ```
3. `fix_sunshine_minus.bat` (от администратора) сам выставит `back_button_timeout = -1`,
   сделает бэкап `sunshine.conf.bak` и перезапустит службу.
4. `output_name` меняется, если поменялся GUID виртуального монитора (посмотрите его в логе
   Sunshine при старте или в веб-интерфейсе). Текущее значение должно совпадать с VDD-экраном,
   на который попадает окно GamePad View.

## Виртуальный дисплей (VDD)

- Драйвер: **MTT Virtual Display Driver**, служба `Xvdd`, настройки `C:\VirtualDisplayDriver\vdd_settings.xml`,
  управление `VDD.Control.25.7.23\VDD Control.exe` (пути из `config.json` — только пример).
- Второй монитор должен быть **854×480, 60 Гц** — это размер экрана Wii U GamePad.
- Он должен быть **не основным**: лаунчер при `second_monitor.auto_detect = true` выбирает
  первый не-основной монитор.
- Лаунчер определяет мониторы один раз при старте. Если меняли разрешение/подключали
  новый монитор — **перезапустите лаунчер**.
- Заставки строятся под фактическое разрешение каждого монитора, так что 1920×1080 и 4K
  на основном экране поддерживаются (картинка масштабируется).
- Если несколько не-основных мониторов, `auto_detect` может выбрать не тот. Тогда
  установите `"auto_detect": false` и задайте в `second_monitor` точные `x`, `y`, `width`, `height`.

## Настройка Switch

`setup_wiiu_pad.sh` делает:

- ставит и включает `openssh-server` (вход по паролю через drop-in
  `/etc/ssh/sshd_config.d/10-switchroot-password-auth.conf`), открывает SSH в ufw;
- ставит пакеты: `wakeonlan`, `xbindkeys`, `xdotool`, `xinput`, `x11-xserver-utils`,
  утилиты контроллеров (`joystick`, `jstest-gtk`, `evtest`, `antimicrox`);
- ставит **moonlight-qt** из официального L4T-репозитория (аппаратный NVDEC);
- отключает системный скриншот на кнопке Print/Capture
  (`gsettings ... screenshot '[]'`), чтобы кнопка Capture не мешала Moonlight;
- создаёт `~/wiiu_pad_autostart.sh` **без добавления в автозагрузку** — сначала проверьте вручную.

В `~/wiiu_pad_autostart.sh`:

- `SDL_GAMECONTROLLERCONFIG` задан без `misc1` для геймпадов Nintendo Switch — это убирает
  переключение Moonlight в режим «клавиатура-мышь» по кнопке Capture;
- `MOONLIGHT_EXTRA_ARGS` — например `--fps 60 --bitrate 20000`;
- в автозагрузку можно добавить позже через `~/.config/autostart/wiiu-pad-autostart.desktop`
  (шаблон есть в комментариях скрипта).

Если `~/wiiu_pad_autostart.sh` уже существует от старой версии — перезапустите
`setup_wiiu_pad.sh` или вручную скопируйте в него блок `export SDL_GAMECONTROLLERCONFIG=...`,
иначе Capture снова начнёт переключать режим.

## Запуск лаунчера и ключи CLI

```bat
run_wiiu_launcher.bat              :: обычный запуск (Wii U Menu)
run_wiiu_launcher.bat --check      :: только проверить окружение и выйти
run_wiiu_launcher.bat --rescan     :: пересканировать mlc01 и обновить titles
run_wiiu_launcher.bat --title 00050010-1004A200       :: запустить конкретный тайтл
run_wiiu_launcher.bat --test-splash 00050010-1004A200  :: показать заставку N секунд и выйти
run_wiiu_launcher.bat --test-seconds 4                 :: длительность --test-splash
run_wiiu_launcher.bat --no-splash  :: без заставок
run_wiiu_launcher.bat --no-sound   :: без bootSound
run_wiiu_launcher.bat --no-gyro    :: не запускать DSU-мост гироскопа
run_wiiu_launcher.bat --verbose    :: подробный лог
run_wiiu_launcher.bat --config C:\path\config.json     :: другой конфиг
```

Лог пишется в `wiiu_launcher.log` рядом с `wiiu_launcher.py` и дублируется в консоль.
`.bat` при ненулевом коде возврата делает `pause`, чтобы окно не закрылось сразу.

## config.json

| Ключ | Описание |
|---|---|
| `paths.cemu_exe`, `paths.cemu_dir` | Путь к `Cemu.exe` и его папке. |
| `paths.log_file` | `log.txt` Cemu (обычно `%APPDATA%\Cemu\log.txt`). |
| `paths.mlc01` | Папка `mlc01` Cemu. |
| `paths.title_list_cache` | `title_list_cache.xml` Cemu (для названий тайтлов). |
| `menu_title_id` | Title ID Wii U Menu (по умолчанию `00050010-10040200`). |
| `cemu_args` | Аргументы запуска Cemu (по умолчанию `["-f"]` — полный экран). |
| `second_monitor.enabled` | Использовать второй монитор для GamePad. |
| `second_monitor.auto_detect` | `true` — брать первый не-основной монитор Windows; `false` — брать `x/y/width/height` из конфига. |
| `second_monitor.x/y/width/height` | Ручные координаты/размер второго монитора (когда `auto_detect = false`). |
| `virtual_display.*` | Информация об установленном VDD (заполняется автоматически/для справки). |
| `sunshine.*` | Информация о Sunshine: служба, конфиг, `output_name`. |
| `boot_screens.enabled` | Показывать ли заставки. |
| `boot_screens.show_tv` / `show_gamepad` | Показывать на основном / виртуальном мониторе. |
| `boot_screens.play_sound` | Проигрывать `bootSound.btsnd`. |
| `boot_screens.min_seconds` | Минимальная длительность заставки (по умолчанию 2 с). |
| `boot_screens.max_seconds` | Максимум, если Cemu не сообщил о загрузке (по умолчанию 20 с). |
| `boot_screens.settle_seconds` | Пауза после `Loaded title`/`Run title` перед снятием заставки (0.35 с). |
| `boot_screens.fallback` | Собирать заставку из `iconTex`/`bootLogoTex`/названия, если родная картинка чёрная/пустая. |
| `home_button.enabled` | Обработка кнопки Home (Guide). |
| `home_button.poll_interval` | Период опроса XInput, сек. |
| `home_button.debounce_seconds` | Антидребезг, сек. |
| `gamepad_window.title` / `title_patterns` | Как искать окно GamePad View (учитывается русская локализация «Окно GamePad»). |
| `gamepad_window.wait_seconds` | Сколько ждать появления окна. |
| `gamepad_window.borderless` / `topmost` | Убрать рамки / держать поверх. |
| `ignore_auto_switch_prefixes` | Title ID, которые не считаются переключением (по умолчанию апплеты `00050030`). |
| `titles` | Словарь `Title ID → {name, path, meta, source}`; генерируется `--rescan`. |
| `relaunch_menu_on_exit` | Поднимать Wii U Menu, если Cemu закрылся на игре/приложении. |
| `gyro_bridge.enabled` | Запускать ли DSU-мост гироскопа вместе с лаунчером (по умолчанию `true`). |

## Кнопки Switch и исправление Minus/Capture

| Кнопка Switch | Что делает | Если не работает |
|---|---|---|
| **Home** | Guide → лаунчер возвращает в Wii U Menu | Проверьте `home_button.enabled` и что поток идёт через Sunshine. |
| **Minus** | BACK → в Cemu это кнопка Minus | См. ниже: `back_button_timeout` и привязка в Cemu. |
| **Capture** | Не должна включать режим «клавиатура-мышь» | Нужен `SDL_GAMECONTROLLERCONFIG` без `misc1` (скрипт `setup_wiiu_pad.sh`). |
| **Plus** (долгое удержание ~0.75 с) | Переключает режим «клавиатура-мышь» в Moonlight | Не держите Plus долго, если не нужен режим мыши. |

### Почему Minus работает как Home

В Sunshine по умолчанию (или при `back_button_timeout = 0`) кнопка **Back/Select** через заданное
время превращается в **Home/Guide**. Лаунчер видит Guide и возвращает в Wii U Menu — снаружи это
выглядит так, будто Minus нажал Home. Исправление:

1. Запустите от администратора [fix_sunshine_minus.bat](fix_sunshine_minus.bat)
   (или вручную поставьте `back_button_timeout = -1` в `C:\Program Files\Sunshine\config\sunshine.conf`
   и перезапустите `SunshineService`).
2. Убедитесь, что в Cemu привязана кнопка Minus (см. [Настройка Cemu](#настройка-cemu)).
   Без привязки Minus не дойдёт до игры даже после исправления Sunshine.

### Почему Capture переключает режим

Moonlight трактует `MISC1` (Capture) как переключатель режима эмуляции клавиатуры/мыши.
В `~/wiiu_pad_autostart.sh` переменная `SDL_GAMECONTROLLERCONFIG` переопределяет раскладку
Nintendo Switch без `misc1`, и Capture перестаёт это делать. Перезапустите Moonlight через
этот скрипт после обновления.

## Как работает лаунчер внутри

- **Окружение.** При старте проверяет Cemu, `mlc01`, `log.txt`, VDD, Sunshine; при отсутствии
  путей может спросить их в консоли и сохранить в `config.json`.
- **Мониторы.** `EnumDisplayMonitors` → список мониторов; основной — `primary`, второй —
  первый не-основной (или из конфига). DPI-awareness `PER_MONITOR_AWARE_V2`, координаты в физических пикселях.
- **Cemu.** Запуск `Cemu.exe -f -g <menu.rpx>` с `CREATE_NO_WINDOW`; чтение только новых строк `log.txt`
  с обработкой перезаписи файла.
- **Переключение тайтлов.** Из строк лога извлекаются Title ID (`00050010-...`, 16 hex-символов)
  и сверяются с `titles`; апплеты `00050030-*` игнорируются. При совпадении — перезапуск Cemu
  с новым `.rpx`/`.wua`.
- **Заставки.** Отдельный Tk-поток; окна без рамок, `topmost`, принудительно поднимаются каждые 200 мс
  через `SetWindowPos`. Картинка ресайзится под монитор; если `bootTvTex.tga`/`bootDrcTex.tga` пустая
  или чёрная, собирается заставка в стиле Wii U: градиент, «Wii U», иконка, название, логотип Nintendo,
  анимированные точки загрузки. Снимается после `Loaded title` / `Run title` в логе Cemu
  (+ `settle_seconds`), но не раньше `min_seconds` и не позже `max_seconds`.
- **Звук.** `bootSound.btsnd`: raw PCM 48 кГц, 2 канала, 16 бит big-endian, пропуск 8-байтного заголовка;
  воспроизведение через `sounddevice`, при ошибке просто пропускается.
- **GamePad View.** Ищет окно по подстроке (`GamePad View`, «Окно GamePad»), ставит стиль `WS_POPUP`,
  переносит на второй монитор.
- **Home.** Опрос `XInputGetStateEx` (ординал 100 `xinput1_4.dll`): нажатие Guide (0x0400)
  — закрыть игру и перезапустить Wii U Menu.
- **Возврат после выхода.** Если процесс Cemu завершился, пока запущен не Wii U Menu,
  и `relaunch_menu_on_exit = true`, лаунчер запускает меню заново.

## Частые проблемы

### Minus нажимает Home вместо Minus

- В `sunshine.conf` должно быть `back_button_timeout = -1`; перезапустите `SunshineService`.
- В Cemu должна быть привязка Minus (mapping 10 → Back). См. раздел выше.

### Minus не делает ничего в игре

- Скорее всего, нет привязки Minus в профиле Cemu (`controller0.xml`).
- Проверьте, что поток идёт через Sunshine и виртуальный геймпад создан.

### Capture переключает управление на «клавиатура-мышь»

- Запускайте Moonlight через `~/wiiu_pad_autostart.sh` с `SDL_GAMECONTROLLERCONFIG` без `misc1`.
- Не удерживайте Plus дольше ~0.75 с.

### Нет заставки при открытии программ

- У большинства системных тайтлов родные `bootTvTex`/`bootDrcTex` чёрные — включите `boot_screens.fallback = true`
  (по умолчанию включено).
- Для игр без своих картинок заставка собирается из `iconTex.tga` и `bootLogoTex.tga`.
- Проверить: `run_wiiu_launcher.bat --test-splash <TITLE_ID>`.

### Окно GamePad не переносится на второй монитор

- Убедитесь, что VDD-монитор 854×480 активен и не является основным.
- Проверьте, что `second_monitor.enabled = true`; при нескольких не-основных мониторах —
  `auto_detect = false` и точные `x/y/width/height`.
- Название окна может отличаться: добавьте подстроку в `gamepad_window.title_patterns`.
- Второй монитор появляется только при активном драйвере VDD (`Xvdd`).

### Лаунчер не замечает запуск игры / не переключает тайтл

- Проверьте `paths.log_file` — это должен быть тот же `log.txt`, куда пишет Cemu.
- Запустите с `--verbose` и посмотрите `wiiu_launcher.log`.
- Убедитесь, что тайтл есть в `config.json -> titles`; выполните `--rescan`.

### Cemu не находит игры / после переноса на другой ПК

- В `config.json` локальные пути; запустите `--check` (лаунчер спросит пути) и `--rescan`.

### Sunshine не видит виртуальный монитор

- Проверьте `output_name` в `sunshine.conf`; при смене GUID обновите.
- Перезапустите `SunshineService` после смены конфигурации экранов.

### Не работает SSH на Switch

- Скрипт ставит drop-in `/etc/ssh/sshd_config.d/10-switchroot-password-auth.conf` с
  `PasswordAuthentication yes`; проверьте `sshd -t` и `systemctl status ssh`.
- В `setup_wiiu_pad.sh` SSH не является обязательным для самой игры, но полезен для отладки.

### После смены разрешения/монитора заставки не на весь экран

- Лаунчер кэширует список мониторов при старте — перезапустите его.
- Картинка заставки масштабируется под любой размер монитора, включая 4K.

## Гироскоп (DSU-мост)

Кнопки/стики идут как раньше (Switch → Moonlight → Sunshine → DirectInput), а motion передаётся
отдельным каналом: **Switch → UDP 26761 → `wiiu_gyro_bridge.py` → DSU 26760 → Cemu**.

1. На ПК закройте Cemu и один раз выполните:
   ```bat
   python wiiu_gyro_bridge.py --patch-cemu
   ```
   Скрипт добавит в `controller0.xml` второй `<controller>` с `DSUClient` (только motion, без кнопок).
   Резервная копия — `controller0.xml.bak2`.
2. На Switch скопируйте `switch_gyro_client.py` и запустите рядом с Moonlight:
   ```bash
   python3 switch_gyro_client.py 192.168.1.50
   ```
3. Запустите лаунчер — он сам поднимет мост (`gyro_bridge.enabled`), если он не запущен вручную.
   Если гироскоп работает неверно, поменяйте знаки осей:
   `--gyro-signs 1,1,1 --accel-signs 1,1,1` (или `-1`), а также укажите `--gyro-device`/`--accel-device`.

Проверить без Switch: `python wiiu_gyro_bridge.py --simulate` (имитация вращения).

## Ограничения

- Гироскоп работает через отдельный DSU-мост; точность и знаки осей зависят от контроллера
  (Joy-Con/Pro) — при необходимости подстройте `--gyro-signs`/`--accel-signs`.
- **Только Windows** (используются WinAPI: `EnumDisplayMonitors`, `SetWindowPos`, `xinput1_4.dll`).
- **Один экран GamePad** (второй монитор); для Wii U GamePad-тача используется окно Cemu.
- **Проверялось на Cemu 2.6, Python 3.15, L4T Ubuntu Noble, Moonlight-Qt L4T.**
  Другие версии могут требовать подстройки путей/названий окон.
- **Лицензия не указана** — используйте на свой страх и риск; сторонние компоненты (Cemu, Sunshine,
  Moonlight, VDD) распространяются по своим лицензиям.

---

Если что-то не работает, начните с `run_wiiu_launcher.bat --check --verbose` и посмотрите
`wiiu_launcher.log` — там видно найденные пути, мониторы, тайтлы и причины переключений.
