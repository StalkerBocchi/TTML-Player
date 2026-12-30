
# TTML-Player

> [!CAUTION]
> ## **Сырой прототип / Proof of Concept.** 
> Это экспериментальный проект, который доказывает лишь теорию о том, что в контейнер **M4A/MP4** можно вшить дорожку **TTML** (`stpp` / `subt`). Файлы могут быть недоработаны, содержать дубликаты, расхождения по тегам `<p>` или вообще не работать так, как задумывалось.

Все файлы с которыми вероятно этот проект работал находятся [здесь](https://drive.google.com/file/d/1OZGeo_IikWPBLu8-rff5Xu_oNUR6AyvM/view?usp=sharing)

Набор скриптов и чернового фреймворка (`ttml_kit`) для нормализации TTML, упаковки аудио + TTML в контейнеры `[ttml].m4a`, проверки таблиц `stbl` и просмотра караоке в десктопе (Tkinter) или браузере.

## Состав проекта (по материалам сессии)

| Компонент | Файлы / пакет | Назначение |
| :--- | :--- | :--- |
| Фреймворк | `ttml_kit/` (`__init__.py`, `models.py`, `normalizer.py`, `muxer.py`, `verifier.py`, `pipeline.py`, `cli.py`, `serve.py`) | Модели манифеста, нормализация, AAC-перекодирование, проверка `stbl` и локальный сервер |
| Сборка (PowerShell) | `build-ttml-aac.ps1` | Перекодирование в AAC (`ffmpeg`), упаковка через `MP4Box`, проверка дампа дорожки |
| Утилиты TTML | `ttml_normalize_2.py`, `ttml_to_text2.py`, `ttml_diag_2.py`, `test_ttml.py` | Нормализация таймингов, конвертация (`plain` / `lrc` / `word`), диагностика `stpp`, тесты |
| Плееры | `ttml_player_2.py`, `ttml_render.py`, `server_2.py`, `index_2.html`, `index_3.html` | Экспериментальные Tkinter- и веб-плееры (включая черновик рендера в стиле Spicy) |

## Требования

- Python 3.x (с `tkinter` для десктоп-плеера и `lxml` при использовании `ttml_to_text2.py`)
- [GPAC `MP4Box`](https://gpac.io/) (по умолчанию ожидается `C:\Program Files\GPAC\mp4box.exe`)
- `ffmpeg` в `PATH` (для перекодирования аудио в AAC с `+faststart` для совместимости с браузером)

## Быстрый старт

### 1. Диагностика и сборка через `ttml_kit`

```powershell
python -m ttml_kit.cli doctor
python -m ttml_kit.cli build "Ado - Show"
python -m ttml_kit.cli manifest
```

### 2. Ручная нормализация и упаковка (PowerShell)

```powershell
python ttml_normalize.py --in "C:\Users\Name\Music\Test\Ado - Show.ttml" --out ".\Ado - Show_normalized.ttml"
.\build-ttml-aac.ps1 -TrackName "Ado - Show" -Lang "eng"
```

### 3. Запуск веб-плеера по манифесту

```powershell
python -m ttml_kit.serve --port 8562 --html index_3.html
```

Откройте `http://127.0.0.1:8562`.

## Известные ограничения и косяки

- **Расхождение счётчика `<p>`:** при выгрузке дорожки через `MP4Box -raw` возможны отличия от исходного XML (например, `56 -> 57`, статус `warn_p_diff`).
- **Разные `hdlr` и `stbl`:** сборки `MP4Box` могут писать разные четырёхбуквенные типы обработчиков (`subt`, `sbtl`, `text` и др.).
- **Дубликаты и легаси-артефакты:** в рабочей директории могут оставаться старые версии серверов/индексов, `*_normalized_normalized.ttml` и дампы `*_track*.xml`.
- **Разбор слогов и пробелов:** не все парсеры одинаково обрабатывают соседние `<span>` и `tail` в TTML.
