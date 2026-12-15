# K1C Monitor

🇷🇺 [Русский](#-русский) · 🇬🇧 [English](#-english)

---

## 🇷🇺 Русский

**K1C Monitor** — настольное приложение (Windows / Linux / macOS) для наблюдения за 3D-принтером
**Creality K1C 2025** и несложного управления им: телеметрия, карта стола в 2D и 3D, камера, пауза / продолжение /
отмена печати, калибровка стола и «прогон» осей для равномерной смазки.

### Назначение

- Показать состояние принтера на одном экране: печать, температуры, вентиляторы, память, версии прошивки и плат.
- Показать **карту стола** (bed mesh) так, чтобы сразу было видно, какой квадрат выше или ниже, с цветами,
  значениями в мм и оценкой ровности. Режимы: 2D, 3D-столбцы, 3D-«жидкость». Два ползунка на цветовой шкале
  делают полупрозрачными ячейки вне выбранного диапазона.
- Дать под рукой то, что нужно при обслуживании: калибровка карты стола и прогон осей Z / X / Y несколько раз.

### Скриншоты

![Телеметрия](imgs/ru/1.png)

![Карта стола](imgs/ru/2.png)

![3D-карта](imgs/ru/3.png)

### Важно знать

- **Root-доступ не нужен.** Приложение работает на **сток-прошивке**: оно только читает данные по HTTP из Moonraker
  (порт **7125**) и подключается к камере. Не нужны SSH, root, правка прошивки и установка чего-либо на принтер.
- **Сделано исключительно для Creality K1C 2025.** Названия вентиляторов, список датчиков, камера (WebRTC-плеер) и
  безопасные пределы осей подобраны под эту модель. На других принтерах Klipper что-то может заработать, но это не
  поддерживается, а команды движения на другой модели запускать не стоит.
- Приложение не связано с Creality и не является официальным.

### Возможности

| Вкладка | Что есть |
|---|---|
| **Телеметрия** | Статус печати, превью модели, прогресс, слой, время, «закончится в», кнопки **Пауза / Продолжить / Отменить**; температуры (сопло, стол, камера, плата…); вентиляторы; **память** (G-код / таймлапсы / система / свободно); **обслуживание** (прогон осей Z, X, Y); информация о принтере: имя, производитель, модель, кинематика, область печати, версии Klipper / Moonraker, ОС, процессор, RAM, MCU |
| **Карта стола** | 2D и 3D, цвета и значения в мм, оси X / Y и стороны (ЛЕВО / ПРАВО / ПЕРЕД / ЗАД), стеклянная поверхность стола и линейка высот в 3D, режим «Жидкость», сброс вида камеры, ползунки диапазона, **калибровка** карты стола, сохранение PNG, статистика (разброс, СКО, перекосы по X и Y) |
| **Камера** | Встроенный WebRTC-плеер (порт 8000, H.264 декодируется самой программой, браузер не нужен), потоки MJPEG, снимки, автопоиск камеры, смена порта и пути, сохранение кадра |

Дополнительно: **русский и английский** интерфейс с переключателем, **светлая / тёмная / системная** тема,
баннер при ошибках Klipper или печати, понятные сообщения об ошибках от принтера.

### Безопасность

- Пауза / продолжение / отмена доступны только в подходящем состоянии печати; **отмена спрашивает подтверждение**.
- **Калибровка и прогон осей включаются только когда принтер простаивает** и Klipper готов. Перед запуском
  показывается подтверждение. Если оси не припаркованы, перед движением выполняется `G28`.
- Прогон осей идёт отдельными проходами, есть кнопка **«Стоп после этого прохода»**. Диапазоны берутся из конфига
  принтера с запасом от краёв. Перед запуском убедитесь, что на столе ничего нет и ничто не мешает осям.
- После калибровки карта загружается в память принтера. Чтобы сохранить её в конфиг навсегда, используйте
  штатные средства принтера (`SAVE_CONFIG`) — приложение этого само не делает.

### Установка

Нужны **Python 3.9–3.13** (на Python 3.14 пакет PySide6 пока не ставится) и два пакета из `requirements.txt`.
PySide6 весит около 300 МБ, это нормально. Видео с камеры декодируют `aiortc` и `av` (ставятся из `requirements.txt`).

Положите `k1c_monitor.py` и `requirements.txt` в одну папку и откройте в ней терминал.

#### Windows

1. Установите Python 3.12 или 3.13 с [python.org](https://www.python.org/downloads/windows/), отметив
   **«Add python.exe to PATH»**.
2. В PowerShell:
   ```powershell
   py -3.13 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   python k1c_monitor.py
   ```
   Если PowerShell ругается на политику выполнения: `Set-ExecutionPolicy -Scope Process Bypass`, затем снова активируйте окружение.
   Чтобы запускать без окна консоли, используйте `pythonw k1c_monitor.py`.

#### macOS

```bash
brew install python@3.13
/opt/homebrew/bin/python3.13 -m venv .venv      # Intel-Mac: /usr/local/bin/python3.13
source .venv/bin/activate
python -m pip install -r requirements.txt
python k1c_monitor.py
```
Без Homebrew поставьте Python с [python.org](https://www.python.org/downloads/macos/).

#### Linux (Ubuntu / Debian)

```bash
sudo apt install python3 python3-venv python3-pip libxcb-cursor0 libegl1 libxkbcommon-x11-0
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python k1c_monitor.py
```
В других дистрибутивах нужны те же библиотеки Qt (xcb-cursor, EGL, xkbcommon). В Fedora / Arch названия пакетов отличаются.

В следующий раз достаточно: активировать окружение и выполнить `python k1c_monitor.py`
(или без активации: `.venv/bin/python k1c_monitor.py`, в Windows `.venv\Scripts\python.exe k1c_monitor.py`).

### Быстрый старт

1. Укажите **IP принтера** и порт **7125**, нажмите «Подключиться». Настройки запоминаются.
2. Вкладка «Камера»: на macOS режим «Веб-страница» (страница камеры принтера встраивается системным движком WebKit), на других ОС — «WebRTC»; порт 8000, «Старт». Если порт или путь другие — «Автопоиск» или введите вручную.

### Если что-то не работает

- **«Не удалось подключиться»** — проверьте IP, что принтер включён и порт Moonraker открыт: `http://IP:7125/printer/info` должен открываться в браузере.
- **`pip` не находит PySide6** — вероятно, слишком новый Python (3.14). Поставьте 3.13 и пересоздайте окружение.
- **Камера не стартует** — на macOS выберите режим **«Веб-страница»**: он показывает ту же страницу, что и браузер (нужен пакет `pyobjc-framework-WebKit`, ставится из `requirements.txt`). ошибка показывается прямо в окне камеры. Проверьте порт (8000) и что `http://IP:8000/` открывается в браузере (кнопка **«Открыть в браузере»**). Режимы MJPEG / снимки (порт 8080) работают, только если прошивка их отдаёт — у K1C обычно нет.
- **Имя вентилятора не то** — исправьте словарь `NAMES` в начале `k1c_monitor.py`.
- **Пустые поля в блоке «Принтер»** — сток-Moonraker отдаёт не всё, это нормально. Производитель и модель по умолчанию «Creality» и «K1C».
- **Нет данных по таймлапсам** — если ролики лежат вне папок Moonraker, их размер попадёт в «Система и прочее».

### Благодарности и вдохновение

Идея приложения родилась из статьи
[«Приложение для просмотра карты стола Creality K1C 2025 со сток прошивкой»](https://3dtoday.ru/blogs/pohbl4/prilozenie-dlya-prosmotra-karty-stola-creality-k1c-2025-so-stok-prosivkoi)
на 3DToday и репозитория автора **pohbl4**:
[github.com/pohbl4/k1c_2025_bed_level_viewer](https://github.com/pohbl4/k1c_2025_bed_level_viewer).
Спасибо за показанный подход: карта стола на сток-прошивке без root. K1C Monitor — самостоятельная реализация
с другим набором возможностей.

### Отказ от ответственности

Программа даёт команды движения и печати. Используйте на свой страх и риск. Автор не отвечает за повреждения принтера,
потерянную печать или иной ущерб.

---

## 🇬🇧 English

**K1C Monitor** is a desktop app (Windows / Linux / macOS) for monitoring and lightly controlling the
**Creality K1C 2025** 3D printer: telemetry, a 2D and 3D bed mesh view, the camera, pause / resume / cancel,
bed mesh calibration, and an axis "run-in" to spread lubricant evenly.

### Purpose

- Show the whole printer state on one screen: print progress, temperatures, fans, storage, firmware and board info.
- Show the **bed mesh** so you instantly see which square is higher or lower: colours, values in mm and a flatness rating.
  Modes: 2D, 3D columns, 3D "fluid" surface. Two sliders on the colour scale fade out cells outside the chosen range.
- Keep maintenance tools at hand: bed mesh calibration and running the Z / X / Y axes several times.

### Screenshots

![Telemetry](imgs/en/1.png)

![Bed mesh](imgs/en/2.png)

![3D bed mesh](imgs/en/3.png)

### Please note

- **No root access needed.** The app works with the **stock firmware**: it only reads data over HTTP from Moonraker
  (port **7125**) and connects to the camera. No SSH, no root, no firmware changes, nothing is installed on the printer.
- **Built exclusively for the Creality K1C 2025.** Fan names, sensors, the camera (WebRTC player) and the safe axis
  limits are tuned for this model. Other Klipper printers may partly work, but that is unsupported — don't send motion
  commands to a different machine.
- This project is not affiliated with Creality.

### Features

| Tab | What it has |
|---|---|
| **Telemetry** | Print status, model preview, progress, layer, times, "finish at", **Pause / Resume / Cancel** buttons; temperatures (nozzle, bed, chamber, board…); fans; **storage** (G-code / timelapse / system / free); **maintenance** (run Z, X, Y axes); printer info: name, manufacturer, model, kinematics, build volume, Klipper / Moonraker versions, OS, CPU, RAM, MCUs |
| **Bed mesh** | 2D and 3D, colours and mm values, X / Y axes and sides (LEFT / RIGHT / FRONT / BACK), a glass bed surface and a height ruler in 3D, "Fluid" mode, camera reset, range sliders, bed mesh **calibration**, PNG export, statistics (range, std deviation, X / Y tilt) |
| **Camera** | Built-in WebRTC player (port 8000, H.264 is decoded by the app itself, no browser needed), MJPEG streams, snapshots, camera auto-detect, editable port and path, save frame |

Also: **Russian and English** UI with a switcher, **light / dark / system** theme, a banner for Klipper or print errors,
and readable error messages coming back from the printer.

### Safety

- Pause / resume / cancel are enabled only in a matching print state; **cancel asks for confirmation**.
- **Calibration and axis runs are enabled only when the printer is idle** and Klipper is ready. A confirmation is shown first.
  If the axes are not homed, `G28` is sent before moving.
- Axis runs go pass by pass, with a **"Stop after this pass"** button. Ranges come from the printer config with a margin from
  the ends. Make sure the build plate is clear and nothing blocks the axes.
- After calibration the mesh lives in the printer's memory. To store it permanently use the printer's own means
  (`SAVE_CONFIG`) — the app does not do that on its own.

### Installation

You need **Python 3.9–3.13** (PySide6 can't be installed on Python 3.14 yet) and the two packages from `requirements.txt`.
PySide6 is about 300 MB — that's normal. The camera video is decoded by `aiortc` and `av` (installed from `requirements.txt`).

Put `k1c_monitor.py` and `requirements.txt` into one folder and open a terminal there.

#### Windows

1. Install Python 3.12 or 3.13 from [python.org](https://www.python.org/downloads/windows/) and tick
   **"Add python.exe to PATH"**.
2. In PowerShell:
   ```powershell
   py -3.13 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   python k1c_monitor.py
   ```
   If PowerShell complains about the execution policy: `Set-ExecutionPolicy -Scope Process Bypass`, then activate again.
   To run without a console window use `pythonw k1c_monitor.py`.

#### macOS

```bash
brew install python@3.13
/opt/homebrew/bin/python3.13 -m venv .venv      # Intel Mac: /usr/local/bin/python3.13
source .venv/bin/activate
python -m pip install -r requirements.txt
python k1c_monitor.py
```
Without Homebrew, install Python from [python.org](https://www.python.org/downloads/macos/).

#### Linux (Ubuntu / Debian)

```bash
sudo apt install python3 python3-venv python3-pip libxcb-cursor0 libegl1 libxkbcommon-x11-0
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python k1c_monitor.py
```
Other distributions need the same Qt libraries (xcb-cursor, EGL, xkbcommon); package names differ on Fedora / Arch.

Next time just activate the environment and run `python k1c_monitor.py`
(or without activation: `.venv/bin/python k1c_monitor.py`, on Windows `.venv\Scripts\python.exe k1c_monitor.py`).

### Quick start

1. Enter the **printer IP** and port **7125**, press "Connect". Settings are remembered.
2. Camera tab: on macOS the "Web page" mode (the printer's own camera page embedded with the system WebKit engine), elsewhere "WebRTC"; port 8000, "Start". If the port or path differ, use "Auto-detect" or type them in.

### Troubleshooting

- **"Connection failed"** — check the IP, that the printer is on and the Moonraker port is open: `http://IP:7125/printer/info` should open in a browser.
- **`pip` can't find PySide6** — your Python is probably too new (3.14). Install 3.13 and recreate the environment.
- **Camera does not start** — on macOS pick the **"Web page"** mode: it shows the same page as a browser (needs `pyobjc-framework-WebKit`, installed from `requirements.txt`). the error is shown right in the camera area. Check the port (8000) and that `http://IP:8000/` opens in a browser (the **"Open in browser"** button). MJPEG / snapshot modes (port 8080) work only if your firmware serves them — the K1C usually doesn't.
- **Wrong fan name** — edit the `NAMES` dictionary at the top of `k1c_monitor.py`.
- **Empty fields in the "Printer" block** — the stock Moonraker doesn't expose everything; that is normal. Manufacturer and model default to "Creality" and "K1C".
- **No timelapse data** — if videos live outside the Moonraker roots, their size ends up under "System & other".

### Credits and inspiration

The idea came from the 3DToday article
[“An app to view the Creality K1C 2025 bed mesh on stock firmware”](https://3dtoday.ru/blogs/pohbl4/prilozenie-dlya-prosmotra-karty-stola-creality-k1c-2025-so-stok-prosivkoi)
(in Russian) and the author's repository **pohbl4**:
[github.com/pohbl4/k1c_2025_bed_level_viewer](https://github.com/pohbl4/k1c_2025_bed_level_viewer).
Thanks for showing the approach: a bed mesh viewer on stock firmware without root. K1C Monitor is an independent
implementation with a different feature set.

### Disclaimer

The software sends motion and print commands. Use at your own risk. The author is not responsible for printer damage,
failed prints or any other loss.
