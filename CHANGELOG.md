## [1.1.0] — 2026-12-22

### Added

- **Neural network TTS**: the voice engine is selected in the settings (`tts_engine`:
  `sapi` — Windows voices, `api` — neural network, OpenAI-compatible
  `/audio/speech`). For neural-TTS, you can specify a separate API server
  (`tts_base_url`), key (`tts_api_key`), model (`tts_model`) and voice.
  (`tts_api_voice`); empty values are inherited from the main neural network
  (`base_url`/`api_key`). The list of models is retrieved via the key
  (`GET /api/tts/models`), and the model is selected from the list.
- **TTS volume** (`tts_volume`, 0–100): applies to both the system
  (`PlaySound`/MCI) and the neuro‑TTS (WAV scaling before playback).
- **Secret protection in voice acting**: TTS does not pronounce passwords, PIN codes, tokens,
 keys, etc. — fragments containing secrets are replaced with a placeholder.
- **Planner + executor**: enabled via the `planner_enabled` option
 (`planner_model` — a separate plan model). Before operation, the model receives
 an action plan via a separate call; the plan is displayed in the task timeline
 (the `plan` entry) and is passed to the executor in the context. A scheduler error does not
bring down a task — it is simply executed without a plan.
- **Fallback chain of models**: if the main model is unavailable or returned
  If there is an error, the request automatically goes to the next model from the list.
  (`fallback_models`).
- **Encryption of API keys**: `api_key` and `tts_api_key' in `config.json`
  they are stored in encrypted form (Windows DPAPI, prefix `dpapi:`); open
  the keys from the old configs are encrypted when saved. Keys are not
given openly in the API/UI.
- **Preset parameters and variables**: The preset has its own
parameters/variables that can be inserted into promptand commands.
- **Preset Triggers**: Start a preset using a hotkey (`hotkey ctrl+alt+1`)
or according to a schedule (`schedule 09:00`, `schedule 09:00 mon-fri`).
- **Answers with options and voice selection**: when Sky asks a clarifying question
("is it accurate to delete a file?", "found several files, which one to delete?"), the options
  they are shown by buttons in the UI and can be selected by voice; for dangerous actions
(`run`, `confirm`), confirmation can be given by voice.
- **System Tray**: tray icon (menu: open, stop, pause/continue,
  exit), the icon is generated automatically ('%USERPROFILE%\.sky\tray.ico').
- **Launch without a console**: `sky.py` on Windows, when launched normally, automatically
 restarts under `pythonw.exe` without a console window (`SKY_NO_RELAUNCH=1`
 protects against looping); `start.bat` launches via `pythonw` unless `--console`/`--no-tray` is passed; `start.vbs` is launched by double‑clicking, completely without a window. Flags: `--console` — leave the console with the log, `--no-tray' — without the icon
  and without going into the background. Critical errors without a console are shown
by the 'MessageBoxW` window.
- **Export/import settings and presets** (without cloud): the "Export" and
"Import" buttons in the settings, one JSON file (`format: "sky-export"`, `version: 1`);
  The default key is not exported (there is “Export together with the key” —
  `GET /api/export?key=1`). Import: `POST /api/import`, modes `merge`/`replace`,
  number validation; a broken key does not break the import.
- **Checking and applying updates**: `GET /api/update/check` and
  `POST /api/update/apply` — Sky requests a manifest or a GitHub release.
  Shows the current/new version, a list of changes, and a link to the release; by clicking the  **“Update”** button, it downloads a zip file (up to 200 MB), installs the project files (without overwriting user data), and restarts. By default, the GitHub repository `https://github.com/KailHet/sky-assistant`
 (API of the latest release) is used.
- **Localization**: all new strings are added to `localization/ru.`json` and
  `localization/en.json`.

### Добавлено

- **Нейросетевой TTS**: движок озвучки выбирается в настройках (`tts_engine`:
  `sapi` — голоса Windows, `api` — нейросеть, OpenAI-совместимый
  `/audio/speech`). Для нейро-TTS можно задать отдельный API-сервер
  (`tts_base_url`), ключ (`tts_api_key`), модель (`tts_model`) и голос
  (`tts_api_voice`); пустые значения наследуются от основной нейросети
  (`base_url`/`api_key`). Список моделей подтягивается по ключу
  (`GET /api/tts/models`), модель выбирается из списка.
- **Громкость TTS** (`tts_volume`, 0–100): применяется и к системному
  (`PlaySound`/MCI), и к нейро-TTS (масштабирование WAV перед воспроизведением).
- **Защита секретов в озвучке**: TTS не произносит пароли, PIN-коды, токены,
  ключи и т.п. — фрагменты с секретами заменяются заглушкой.
- **Планировщик + исполнитель**: включается опцией `planner_enabled`
  (`planner_model` — отдельная модель плана). Перед работой модель получает
  план действий отдельным вызовом; план показывается в таймлайне задачи
  (запись `plan`) и передаётся исполнителю в контексте. Ошибка планировщика не
  валит задачу — она просто выполняется без плана.
- **Fallback-цепочка моделей**: если основная модель недоступна или вернула
  ошибку, запрос автоматически уходит к следующей модели из списка
  (`fallback_models`).
- **Шифрование API-ключей**: `api_key` и `tts_api_key` в `config.json`
  хранятся в зашифрованном виде (Windows DPAPI, префикс `dpapi:`); открытые
  ключи из старых конфигов шифруются при сохранении. В API/UI ключи не
  отдаются открыто.
- **Параметры и переменные пресетов**: у пресета появились собственные
  параметры/переменные, подставляемые в промпт и команды.
- **Триггеры пресетов**: запуск пресета по горячей клавише (`hotkey ctrl+alt+1`)
  или по расписанию (`schedule 09:00`, `schedule 09:00 mon-fri`).
- **Ответы с вариантами и голосовой выбор**: когда Sky задаёт уточняющий вопрос
  («точно ли удалить файл?», «нашёл несколько файлов, какой удалить?»), варианты
  показываются кнопками в UI и их можно выбрать голосом; для опасных действий
  (`run`, `confirm`) подтверждение можно дать голосом.
- **Системный трей**: иконка в трее (меню: открыть, остановить, пауза/продолжить,
  выход), иконка генерируется автоматически (`%USERPROFILE%\.sky\tray.ico`).
- **Запуск без консоли**: `sky.py` на Windows при обычном запуске сам
  перезапускается под `pythonw.exe` без окна консоли (`SKY_NO_RELAUNCH=1`
  защищает от зацикливания); `start.bat` запускает через `pythonw`, если не
  передан `--console`/`--no-tray`; `start.vbs` — запуск двойным кликом совсем без
  окна. Флаги: `--console` — оставить консоль с логом, `--no-tray` — без иконки
  и без ухода в фон. Критические ошибки без консоли показываются окном
  `MessageBoxW`.
- **Экспорт/импорт настроек и пресетов** (без облака): кнопки «Экспорт» и
  «Импорт» в настройках, один JSON-файл (`format: "sky-export"`, `version: 1`);
  ключ по умолчанию не экспортируется (есть «Экспортировать вместе с ключом» —
  `GET /api/export?key=1`). Импорт: `POST /api/import`, режимы `merge`/`replace`,
  валидация чисел, битый ключ не ломает импорт.
- **Проверка и установка обновлений**: `GET /api/update/check` и
  `POST /api/update/apply` — Sky запрашивает манифест или GitHub-релиз,
  показывает текущую/новую версию, список изменений и ссылку на релиз, по кнопке
  **«Обновить»** скачивает zip (до 200 МБ), устанавливает файлы проекта (не
  перезаписывая пользовательские данные) и перезапускается. По умолчанию
  используется GitHub-репозиторий `https://github.com/KailHet/sky-assistant`
  (API последнего релиза).
- **Локализация**: все новые строки добавлены в `localization/ru.json` и
  `localization/en.json`.