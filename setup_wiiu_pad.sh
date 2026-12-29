#!/usr/bin/env bash
# ============================================================================
#  setup_wiiu_pad.sh — пост-установочная настройка Switchroot L4T Ubuntu (Noble)
#  Nintendo Switch в роли Wii U GamePad (Moonlight) + открытый SSH
#
#  Запуск на Switch после первой загрузки L4T Ubuntu:
#      sudo bash /boot/firmware/setup_wiiu_pad.sh
#  ...или с примонтированного FAT32-раздела SD-карты:
#      sudo bash /media/$USER/SWITCH/setup_wiiu_pad.sh
#
#  Скрипт идемпотентен: повторный запуск безопасен.
#  Требуется интернет на Switch (Wi-Fi) во время первого запуска.
# ============================================================================
set -u

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
    echo "Запустите скрипт через sudo: sudo bash $0" >&2
    exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
    echo "Не найдена система apt (это не Ubuntu/Debian?) — выхожу." >&2
    exit 1
fi

export DEBIAN_FRONTEND=noninteractive

# --- Определяем обычного пользователя (не root) ---
TARGET_USER="${SUDO_USER:-}"
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
    TARGET_USER="$(awk -F: '$3 >= 1000 && $3 < 65534 { print $1; exit }' /etc/passwd)"
fi
if [ -z "$TARGET_USER" ]; then
    echo "Не удалось определить пользователя — запустите через sudo из сеанса пользователя." >&2
    exit 1
fi
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
TARGET_UID="$(id -u "$TARGET_USER")"
TARGET_GROUP="$(id -gn "$TARGET_USER")"

echo "==================================================================="
echo " Настройка Switch под Wii U GamePad (Moonlight) + SSH"
echo " Пользователь: $TARGET_USER (UID $TARGET_UID, HOME $TARGET_HOME)"
echo "==================================================================="

# ============================================================================
# 1. SSH-сервер: установка, включение, вход по паролю, вывод IP и логина
# ============================================================================
echo
echo "--- [1/4] SSH-сервер ---"
apt-get update -y
apt-get install -y --no-install-recommends openssh-server iproute2 iputils-ping \
    || echo "  [!] apt-get install openssh-server завершился с ошибкой"

# Разрешаем вход по паролю. Файл 10-... читается sshd раньше 50-cloud-init.conf,
# поэтому настройка имеет приоритет (в sshd действует первое найденное значение).
install -d -m 0755 /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/10-switchroot-password-auth.conf <<'SSHEOF'
# Разрешить вход по паролю (SSH на Nintendo Switch)
PasswordAuthentication yes
KbdInteractiveAuthentication yes
UsePAM yes
SSHEOF
chmod 644 /etc/ssh/sshd_config.d/10-switchroot-password-auth.conf

if sshd -t; then
    # Штатное включение службы (на Ubuntu 24.04 SSH также использует ssh.socket)
    systemctl enable --now ssh >/dev/null 2>&1 || true
    systemctl enable --now ssh.socket >/dev/null 2>&1 || true
    systemctl restart ssh.socket >/dev/null 2>&1 || true
    systemctl restart ssh >/dev/null 2>&1 || true
    echo "  [+] sshd: конфигурация корректна, служба ssh включена"
else
    echo "  [!] sshd -t обнаружил ошибку конфигурации — проверьте /etc/ssh/sshd_config.d/"
fi

# Если включён файрвол ufw — открываем SSH
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
    ufw allow OpenSSH >/dev/null 2>&1 || true
    echo "  [+] ufw: правило OpenSSH (порт 22) добавлено"
fi

# ============================================================================
# 2. Софт для Wii U GamePad: Moonlight (L4T/NVDEC), Wake-on-LAN, xbindkeys/xdotool,
#    утилиты работы с контроллерами
# ============================================================================
echo
echo "--- [2/4] Пакеты для Wii U GamePad ---"
for p in curl ca-certificates gnupg lsb-release wakeonlan xbindkeys xdotool \
         xinput x11-xserver-utils; do
    if dpkg -s "$p" >/dev/null 2>&1; then
        echo "  [+] $p — уже установлен"
    elif apt-get install -y --no-install-recommends "$p" >/dev/null 2>&1; then
        echo "  [+] $p — установлен"
    else
        echo "  [!] $p — не удалось установить"
    fi
done

echo "  Утилиты для контроллеров (joystick, jstest-gtk, evtest, antimicrox):"
for p in joystick jstest-gtk evtest antimicrox; do
    if dpkg -s "$p" >/dev/null 2>&1; then
        echo "    [+] $p — уже установлен"
    elif apt-get install -y --no-install-recommends "$p" >/dev/null 2>&1; then
        echo "    [+] $p — установлен"
    else
        echo "    [!] $p — недоступен в репозиториях, пропускаю"
    fi
done

# --- Moonlight-Qt: официальный репозиторий для L4T (аппаратный NVDEC) ---
# Инструкция Moonlight: https://github.com/moonlight-stream/moonlight-docs/wiki/
#   Installing-Moonlight-Qt-on-Linux4Tegra-(L4T)-Ubuntu
if dpkg -s moonlight-qt >/dev/null 2>&1 || command -v moonlight-qt >/dev/null 2>&1; then
    echo "  [+] moonlight-qt уже установлен (версия: $(dpkg-query -W -f='${Version}' moonlight-qt 2>/dev/null || echo '?') )"
else
    echo "  Подключаю официальный репозиторий Moonlight для L4T (Cloudsmith)..."
    if curl -1sLf 'https://dl.cloudsmith.io/public/moonlight-game-streaming/moonlight-l4t/setup.deb.sh' \
            -o /tmp/moonlight-l4t-setup.deb.sh \
       && bash /tmp/moonlight-l4t-setup.deb.sh; then
        apt-get update -y
        if apt-get install -y moonlight-qt; then
            echo "  [+] moonlight-qt установлен (L4T-сборка с аппаратным декодированием NVDEC)"
        else
            echo "  [!] Не удалось установить moonlight-qt из репозитория L4T"
        fi
    else
        echo "  [!] Не удалось подключить репозиторий Moonlight L4T (проверьте интернет)"
    fi
    rm -f /tmp/moonlight-l4t-setup.deb.sh
fi

# ============================================================================
# 3. Освобождаем кнопку Capture (Print) от системного скриншотера
# ============================================================================
echo
echo "--- [3/4] Кнопка Capture (Print) -> свободна для Moonlight/Cemu ---"
SCHEMA="org.gnome.settings-daemon.plugins.media-keys"

DESKTOP_DISPLAY="$(loginctl show-user "$TARGET_USER" -p Display --value 2>/dev/null || true)"
[ -z "$DESKTOP_DISPLAY" ] && DESKTOP_DISPLAY=":0"

run_as_target() {
    runuser -u "$TARGET_USER" -- env \
        HOME="$TARGET_HOME" USER="$TARGET_USER" \
        XDG_RUNTIME_DIR="/run/user/$TARGET_UID" \
        DISPLAY="$DESKTOP_DISPLAY" XAUTHORITY="$TARGET_HOME/.Xauthority" \
        "$@"
}
if [ -S "/run/user/$TARGET_UID/bus" ]; then
    gs() { run_as_target env DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$TARGET_UID/bus" "$@"; }
else
    # Графическая сессия ещё не запущена — создаём временную шину D-Bus
    gs() { run_as_target dbus-run-session -- "$@"; }
fi
gs_schema_ok() { gs gsettings list-schemas 2>/dev/null | grep -qx "$SCHEMA"; }

if ! gs_schema_ok; then
    echo "  Схема $SCHEMA не найдена — устанавливаю gnome-settings-daemon-common..."
    apt-get install -y --no-install-recommends gnome-settings-daemon-common >/dev/null 2>&1 || true
fi

if gs_schema_ok; then
    # ВАЖНО: gsettings выполняется от имени пользователя $TARGET_USER, чтобы
    # настройка попала в его dconf, а не в профиль root.
    if gs gsettings set "$SCHEMA" screenshot '[]'; then
        echo "  [+] Скриншот на Print отключён: gsettings set $SCHEMA screenshot '[]'"
    else
        echo "  [!] gsettings set завершился с ошибкой"
    fi
    # Дополнительно отвязываем «скриншот в буфер обмена», если привязан
    gs gsettings set "$SCHEMA" screenshot-clip '[]' >/dev/null 2>&1 || true
    echo "  Текущее значение screenshot: $(gs gsettings get "$SCHEMA" screenshot 2>/dev/null || echo '?')"
else
    echo "  [!] Схема $SCHEMA недоступна. После входа в графический сеанс выполните вручную:"
    echo "      gsettings set $SCHEMA screenshot '[]'"
fi

# ============================================================================
# 4. Шаблон ~/wiiu_pad_autostart.sh (в автозагрузку НЕ добавляем!)
# ============================================================================
echo
echo "--- [4/4] Шаблон автозапуска Wii U GamePad: ~/wiiu_pad_autostart.sh ---"
cat > "$TARGET_HOME/wiiu_pad_autostart.sh" <<'AUTOSTART_EOF'
#!/usr/bin/env bash
# ============================================================================
#  wiiu_pad_autostart.sh — Nintendo Switch в роли Wii U GamePad
#  Будит ПК по Wake-on-LAN, ждёт ответа по ping и запускает Moonlight.
#
#  ВАЖНО: в автозагрузку скрипт НЕ добавлен. Сначала протестируйте вручную:
#      bash ~/wiiu_pad_autostart.sh
#  Запуск по SSH (нужен доступ к X-серверу рабочего стола Switch):
#      DISPLAY=:0 XAUTHORITY=$HOME/.Xauthority bash ~/wiiu_pad_autostart.sh
#
#  Как добавить в автозагрузку позже (только после успешного теста):
#      mkdir -p ~/.config/autostart
#      cat > ~/.config/autostart/wiiu-pad-autostart.desktop <<'DESKTOP'
#      [Desktop Entry]
#      Type=Application
#      Name=Wii U GamePad (Moonlight)
#      Exec=/home/ubuntu/wiiu_pad_autostart.sh
#      Terminal=false
#      X-GNOME-Autostart-enabled=true
#      DESKTOP
#  (в Exec= подставьте реальный путь: echo "$HOME/wiiu_pad_autostart.sh")
# ============================================================================

# ------------------- НАСТРОЙКИ — ЗАПОЛНИТЕ ЭТИ ПОЛЯ ---------------------------
PC_IP="192.168.1.100"          # IP-адрес ПК в локальной сети, например 192.168.1.50
PC_MAC="AA:BB:CC:DD:EE:FF"     # MAC-адрес Ethernet-адаптера ПК (для Wake-on-LAN)
# Необязательно: имя приложения/игры на ПК для прямого запуска трансляции.
# Пусто — откроется главное окно Moonlight на весь экран со списком ПК.
STREAM_APP=""
# Необязательно: доп. параметры Moonlight, например "--fps 60 --bitrate 20000"
MOONLIGHT_EXTRA_ARGS=""
# Сколько секунд ждать, пока ПК проснётся и ответит на ping
WAIT_TIMEOUT=90
PING_INTERVAL=2
# ------------------------------------------------------------------------------

# Окружение X11 (нужно при запуске по SSH; локально можно не менять)
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"

# Кнопка Capture на Switch (SDL MISC1) не должна переключать Moonlight в режим
# «клавиатура-мышь» (mouse emulation): убираем misc1 из SDL-раскладок геймпадов
# Nintendo Switch. Home/Guide, Minus/BACK и остальные кнопки остаются как были.
export SDL_GAMECONTROLLERCONFIG="$(printf '%s\n' \
'050000004c69632050726f20436f6e00,Nintendo Switch Controller,a:b0,b:b1,back:b8,dpdown:h0.4,dpleft:h0.8,dpright:h0.2,dpup:h0.1,guide:b12,leftshoulder:b4,leftstick:b10,lefttrigger:b6,leftx:a0,lefty:a1,rightshoulder:b5,rightstick:b11,righttrigger:b7,rightx:a2,righty:a3,start:b9,x:b2,y:b3,platform:Linux,' \
'030000007e0500000920000000026803,Nintendo Switch Pro Controller,a:b1,b:b0,back:b4,dpdown:b12,dpleft:b13,dpright:b14,dpup:b11,guide:b5,leftshoulder:b9,leftstick:b7,lefttrigger:a4,leftx:a0,lefty:a1,rightshoulder:b10,rightstick:b8,righttrigger:a5,rightx:a2,righty:a3,start:b6,x:b3,y:b2,platform:Linux,' \
'030000007e0500000920000011810000,Nintendo Switch Pro Controller,a:b0,b:b1,back:b9,dpdown:h0.4,dpleft:h0.8,dpright:h0.2,dpup:h0.1,guide:b11,leftshoulder:b5,leftstick:b12,lefttrigger:b7,leftx:a0,lefty:a1,rightshoulder:b6,rightstick:b13,righttrigger:b8,rightx:a2,righty:a3,start:b10,x:b3,y:b2,platform:Linux,' \
'050000007e0500000920000001000000,Nintendo Switch Pro Controller,a:b0,b:b1,back:b8,dpdown:h0.4,dpleft:h0.8,dpright:h0.2,dpup:h0.1,guide:b12,leftshoulder:b4,leftstick:b10,lefttrigger:b6,leftx:a0,lefty:a1,rightshoulder:b5,rightstick:b11,righttrigger:b7,rightx:a2,righty:a3,start:b9,x:b2,y:b3,platform:Linux,' \
'050000007e0500000920000001800000,Nintendo Switch Pro Controller,a:b0,b:b1,back:b9,dpdown:h0.4,dpleft:h0.8,dpright:h0.2,dpup:h0.1,guide:b11,leftshoulder:b5,leftstick:b12,lefttrigger:b7,leftx:a0,lefty:a1,rightshoulder:b6,rightstick:b13,righttrigger:b8,rightx:a2,righty:a3,start:b10,x:b3,y:b2,platform:Linux,')"

# Проверяем, что шаблонные значения заменены
if [ "$PC_IP" = "192.168.1.100" ] || [ "$PC_MAC" = "AA:BB:CC:DD:EE:FF" ]; then
    echo "Сначала укажите PC_IP и PC_MAC в начале файла: $0" >&2
    exit 1
fi

# 1. Отправляем Wake-on-LAN (магический пакет; дважды для надёжности)
if command -v wakeonlan >/dev/null 2>&1; then
    echo "Отправляю Wake-on-LAN на $PC_MAC (ПК $PC_IP)..."
    wakeonlan "$PC_MAC" >/dev/null 2>&1 || echo "  [!] wakeonlan вернул ошибку (продолжаю)"
    sleep 1
    wakeonlan "$PC_MAC" >/dev/null 2>&1 || true
else
    echo "[!] Утилита wakeonlan не найдена. Установите: sudo apt install wakeonlan" >&2
fi

# 2. Ждём ответа ПК по ping
echo "Жду ответа от $PC_IP (до $WAIT_TIMEOUT с)..."
elapsed=0
until ping -c 1 -W 1 "$PC_IP" >/dev/null 2>&1; do
    if [ "$elapsed" -ge "$WAIT_TIMEOUT" ]; then
        echo "[!] ПК $PC_IP не ответил за $WAIT_TIMEOUT с." >&2
        echo "    Проверьте: включён ли Wake-on-LAN в BIOS и сетевой карте, верны ли IP и MAC." >&2
        exit 1
    fi
    sleep "$PING_INTERVAL"
    elapsed=$((elapsed + PING_INTERVAL))
done
echo "ПК доступен (ожидание ~${elapsed} с)."

# 3. Запуск Moonlight в полноэкранном режиме
if ! command -v moonlight-qt >/dev/null 2>&1; then
    echo "[!] moonlight-qt не найден. Перезапустите setup_wiiu_pad.sh." >&2
    exit 1
fi

if [ -n "$STREAM_APP" ]; then
    echo "Запускаю трансляцию «$STREAM_APP» с $PC_IP на весь экран..."
    # shellcheck disable=SC2086
    exec moonlight-qt stream "$PC_IP" "$STREAM_APP" --fullscreen $MOONLIGHT_EXTRA_ARGS
else
    echo "Открываю Moonlight на весь экран (выберите ПК в списке)..."
    # shellcheck disable=SC2086
    exec moonlight-qt --fullscreen $MOONLIGHT_EXTRA_ARGS
fi
AUTOSTART_EOF

chown "$TARGET_USER:$TARGET_GROUP" "$TARGET_HOME/wiiu_pad_autostart.sh"
chmod 755 "$TARGET_HOME/wiiu_pad_autostart.sh"
echo "  [+] Создан: $TARGET_HOME/wiiu_pad_autostart.sh (в автозагрузку НЕ добавлен)"

# ============================================================================
# Итог
# ============================================================================
IP_LIST="$(hostname -I 2>/dev/null | xargs || true)"
PRIMARY_IP="$(printf '%s\n' "$IP_LIST" | awk '{print $1}')"
SSH_STATE="$(systemctl is-active ssh 2>/dev/null || true)"
SSH_SOCKET_STATE="$(systemctl is-active ssh.socket 2>/dev/null || true)"

echo
echo "==================================================================="
echo " ГОТОВО — Switch настроен для Wii U GamePad и удалённого доступа"
echo "==================================================================="
echo " Пользователь: $TARGET_USER"
echo " IP-адрес(а):  ${IP_LIST:-не определён — проверьте Wi-Fi: nmcli device status}"
echo " Подключение с ПК:"
echo "     ssh $TARGET_USER@${PRIMARY_IP:-<IP-Switch>}"
echo " Пароль: пароль пользователя $TARGET_USER (по умолчанию у L4T-образа: ubuntu;"
echo "         сменить: passwd). Вход по паролю в sshd разрешён."
echo " Службы SSH:  ssh=$SSH_STATE, ssh.socket=$SSH_SOCKET_STATE"
echo " Порт 22:     $(ss -ltn 2>/dev/null | grep -c ':22 ' ) слушающих сокет(ов)"
echo
echo " Установлено:"
for c in moonlight-qt wakeonlan xbindkeys xdotool xinput jstest-gtk evtest; do
    if command -v "$c" >/dev/null 2>&1; then
        echo "   [+] $c"
    else
        echo "   [ ] $c — не найден"
    fi
done
echo
echo " Дальше:"
echo "   1) Отредактируйте ~/wiiu_pad_autostart.sh — укажите PC_IP и PC_MAC."
echo "   2) Проверьте вручную: bash ~/wiiu_pad_autostart.sh"
echo "   3) В автозагрузку скрипт НЕ добавлен — добавьте только после успешного теста."
echo " Проверка:"
echo "   systemctl status ssh --no-pager"
echo "   gsettings get org.gnome.settings-daemon.plugins.media-keys screenshot"
echo "==================================================================="
