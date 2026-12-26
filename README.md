# prognoz-site

Новый сайт «Прогноз солнечной активности по наблюдениям РАТАН-600» (СПбФ САО РАН) — замена страниц ION на старом сервере prognoz.

Сканы на сайте настоящие (level2 РАТАН-600); **прогноз пока демонстрационный** (в `data/forecast.json` стоит `"demo": true`, и сайт показывает плашку). Формат данных совпадает с выдачей новой системы прогноза `ratan-forecast`.

## Устройство

Статический сайт без сборки: HTML, CSS и JavaScript-модули (ES modules), графики рисуются в SVG без сторонних библиотек. Данные берутся из JSON-файлов в `data/`, поэтому сайт может раздавать любой веб-сервер (nginx, GitHub Pages).

| Файл | Что это | Замена на старом сайте |
| --- | --- | --- |
| `index.html` | главная: прогноз на 3 суток, последние сканы, разделы | `index.html`, `rat_sao.ion` |
| `forecast.html` | итог дня, таблица Танаки–Эноме, методика | `inf_method.html`, `rat2_tanaka.ion` |
| `data.html` | архив level2 по HTTP (год → месяц → день → файл) и режимы просмотра (`assets/views.js`): картинка прогноза, скан, наложение, разнесение, сетка, цветная и контурная карта, 3D; спектр в точке, соседние волны, гаусс-анализ, Фурье, вейвлет, азимуты дня. В режимах «Скан», «Наложение», «Разнесение», «Сетка» — опции: шаблон спокойного Солнца (показать или вычесть) и снимок Солнца SDO с Helioviewer, повёрнутый как в sunview. Параметры I, V, R, L, p и пары I+V (V — своя шкала справа), R+L, участок (диск, ±2R, вся запись, увеличение протягиванием), вычитание спокойного Солнца (подгонка физической модели диска по нижней огибающей — `assets/quietsun.js`, по WorkScanJ; скользящая огибающая; медиана), масштаб без выбросов | `rat1_top.ion`, `rat2_plot.ion` и `rat2_*`, `rat3_*`, `rat4_*` |
| `search.html` | поиск наблюдений по дате, азимуту, числу наблюдений в день | `rat_search`, `db.html` |
| `archive.html` | архив прогнозов: календарь итогов, таблица дня, вспышки через 12–84 ч, оправдываемость (TSS, HSS, POD, FAR) за год и по месяцам | `rat_prognoz`, `rat2_tanaka`, `tanaka/ГГГГ.html`, `tanaka_stat_plot` |
| `summary.html` | сводки: неделя (сканы и F3/k областей), месяц (источники на диске по дням), цикл (среднемесячные потоки, вспышки), сравнение с NoRP и F10.7 | `rat1_weekly`, `rat2_weekly`, `rat2_monthly`, `rat2_cycle`, `rat2_norp`, `rat2_rstn`, `rat_penticton` |
| `region.html` | история области NOAA: потоки 2/3/10 см по дням, спектр, вспышки, ход потока в многоазимутальной серии | `rat2_tanaka_dia`, `rat2_tanaka_t`, `rat3_azim_timeser` |
| `tables.html` | журнал наблюдений, таблица источников по дням, список файлов JSON (API) | `j20ГГ.txt`, `journal.html`, `rat_dbtables` |
| `feed.xml` | RSS-лента прогноза (пишет `tools/make_feed.py`, в Pages — при каждой публикации) | рассылка `rat_alert`/`sendnotice1.pl` |
| `assets/` | стили, общие функции, построение графиков | |
| `data/` | JSON с прогнозом, списком наблюдений и сканами | Oracle (`RAT_*`) |

Ссылка на наблюдение: `data.html#2026/11/20261106_115716_sun0_out.fits`.

## Разработка

Сайт не требует сборки для посетителей, но общие части страниц (шапка, подвал, метаданные для поисковиков и соцсетей, `sitemap.xml`) хранятся в одном месте и вставляются в страницы скриптом:

```sh
python3 tools/build_pages.py            # после правки partials/ или словаря PAGES в скрипте
python3 tools/build_pages.py --check    # то же, но только проверка (её запускает CI)
python3 tools/validate_site.py          # форматы data/*.json, локальные ссылки и якоря, h1/lang/title
node --test tests/*.test.mjs            # модульные тесты геометрии, шкал и предупреждения об устаревшем прогнозе
python3 -m http.server                  # посмотреть сайт локально
```

Новая страница: создайте `имя.html` с `<html lang>`, `<title>` и одним `<h1>`, добавьте её описание в `PAGES` в `tools/build_pages.py` и запустите скрипт.

CI (`.github/workflows/checks.yml`) повторяет эти проверки при каждом push и pull request, а раз в неделю проверяет внешние ссылки (lychee). Публикация на Pages — `pages.yml`.

Если прогноз не обновлялся больше 36 часов (`generated_at` в `data/forecast.json`), сайт показывает красную плашку «Прогноз устарел» (`assets/app.js`, `warnIfStale`). У демонстрационного прогноза (`"demo": true`) плашки нет.

Шрифты (Manrope, Inter, JetBrains Mono, лицензия SIL OFL) лежат в `assets/fonts/`, внешних запросов к Google Fonts нет.

## Формат данных

`data/forecast.json` — выдача `ratan-forecast forecast --json` плюс строки расчёта:

```json
{"day": "2026-11-09", "data_day": "2026-11-07", "age_days": 2, "label": "positive?",
 "quality": "B", "rule_version": "idl-2026-10", "generated_at": "2026-11-09T09:30:00Z",
 "last_scan": {"id": "20261107-az0", "time_ut": "09:05", "az": 0},
 "rows": [{"noaa": "14268_14269", "location": "N08W12", "flux2": 63.0, "flux3": 58.2,
           "flux10": 41.5, "beam": 0.99, "flux3_corr": 57.62, "label": "positive?"}]}
```

`label`: `positive`, `positive?`, `negative`, `negative?`, `no data`.

`data/observations.json` — список наблюдений: `{"observations": [{"id", "date", "time_ut", "az", "channels", "removed", "n_per_day"}]}`; `id` вида `20261106-085716-az0` (дата и время UT, азимут).

`data/scans/<id>.jpg` и `<id>-small.jpg` — картинки скана 663×450 и 221×150, те же, что в прогнозе (`sunsao1.jpg`, `sunsao0.jpg`): их рисует `ratan_forecast.scanplot` (`ratan-forecast scanplot --level2 … --out-dir …`). Страница анализа показывает её по умолчанию.

`data/scans/<id>.json` — скан level2: `x_arcsec` (`start`, `step`, `n`) и `channels` — `[{"freq_ghz", "I": [...], "V": [...]}]`.

Для настоящих данных эти файлы будет писать новая система прогноза (по расписанию, после обработки скана); поле `demo` тогда не ставится.

## Архив сканов на странице анализа

`data.html` читает дерево каталогов архива level2 по HTTP, как sunview (`remote_catalog.py`): берёт страницы Apache autoindex (`/data/ratan/ГГГГ/ММ/`), собирает ссылки `<a href>` и отбрасывает родительский каталог, ссылки сортировки и чужие адреса; имя с `/` — каталог. Листинги кэшируются в `sessionStorage` на 5 минут (кнопка «Обновить» сбрасывает кэш). Выбранный `*_out.fits` читается прямо в браузере (`assets/fits.js`), картинка скана рисуется на canvas портом `ratan_forecast/scanplot.py` (`assets/scanplot.js`: то же окно, масштабы, цвета и стили линий; подписи — шрифтом браузера, а не Hershey).

Источник выбирается списком над деревом (`assets/archive.js`, выбор запоминается в браузере):
1. **site copy** — `data/ratan/`, копия на сайте с реальным сканом level2 (листинги в формате autoindex делает `tools/make_mirror_index.py`);
2. **spbf.sao.ru — level2** — обработанный архив `http://spbf.sao.ru/data/level2/ГГГГ/ММ/*_out.fits`, и другие адреса из `data/config.json` (`"archives": [{"id": …, "name": …, "url": …}]`). Если сайт открыт с того же сервера, архив читается по пути на этом сервере и выбирается по умолчанию;
3. **SSPC level1 с solar.sao.ru** — `"sspc": {"name": …, "url": …}` в `data/config.json`, по умолчанию `https://solar.sao.ru/data/sspc/` (на сервере `/data/obs/ratan-600/sspc/sun/level1/ГГГГ/ММ/*sun*.fits`, откуда их забирает `wg_rat`; страница сама спускается в `sun/` и `level1/`). Читается так же, как в sunview (`remote_catalog.py`): листинги autoindex, затем сам FITS. Если в корне нет каталогов `ГГГГ/`, но есть `level1/` или `sun/`, страница спускается в него сама. `"sspc": null` убирает источник;
4. **this computer** — папка или файлы, выбранные кнопками «Folder…»/«Files…» или перетащенные на панель архива. Файлы читаются в браузере и никуда не отправляются; дерево `ГГГГ/ММ` строится по именам. Подходят и level2, и SSPC level1, в том числе `.fits.gz`.

Форматы (`assets/fits.js`, `readLevel2`): куб `(каналы, 2, отсчёты)` и бинарная таблица с `FREQ`, `TQSUN`. В level2 `*_out.fits` плоскости — I и V (таблица `Scan_params`). В SSPC level1 (`ГГГГММДД_ччммсс_sun±AZ.fits`, а также `ГГГГ-ММ-ДД_ччммсс_sun±AZ.fits`, как в sunview) плоскости — правая и левая поляризация (IDL `rat_read.pro`: «0 — правая круговая, 1 — левая»), таблица без имени; страница переводит их в I = (R + L)/2, V = (R − L)/2, так что R = I + V и L = I − V, как для level2, и сортирует каналы по частоте. В дереве level1 помечены «L1», level2 — «LT» (местное время в имени). Level1 — это сырые сканы до обработки (фон, калибровка, плохие каналы — шаги level1 → level2 ещё не перенесены), поэтому они шумнее.

**Что нужно на solar.sao.ru.** Браузер даёт странице с другого сайта читать файлы только при заголовке CORS. Для `/data/sspc/` нужны листинг каталогов (Apache `Options +Indexes` или nginx `autoindex on`) и заголовок:

```apache
<Directory "/data/obs/ratan-600/sspc">
    Options +Indexes
    Header set Access-Control-Allow-Origin "*"
</Directory>
```

(nginx: `add_header Access-Control-Allow-Origin * always;`). Без него страница показывает, что сервер не разрешает чтение, и предлагает открыть скачанные файлы через «this computer». Если сайт размещён на самом solar.sao.ru, CORS не нужен. Проверка без сервера: `tests/sspc.test.mjs` (чтение level1, имена файлов, локальные файлы).

**spbf.sao.ru и GitHub Pages.** Страница на https (а GitHub Pages всегда https) не может читать http-адреса: браузер блокирует такие запросы при любых настройках сервера (mixed content). Поэтому на stokhch.github.io источник spbf.sao.ru помечен «http: not from https»; при выборе страница объясняет причину и предлагает открыть скачанные файлы через «this computer». Чтобы архив level2 читался прямо с github.io, на spbf.sao.ru нужны https (например, сертификат Let's Encrypt) и заголовок для `/data/level2/`:

```apache
<Directory "/data/level2">            # каталог, который отдаётся как /data/level2/
    Options +Indexes
    Header set Access-Control-Allow-Origin "*"
</Directory>
```

После этого в `data/config.json` поменяйте `http://` на `https://`. Другой путь — разместить сам сайт на spbf.sao.ru (тогда архив читается с того же сервера, и ни https, ни CORS не нужны).

Ссылка на скан: `data.html#ГГГГ/ММ/<файл>_out.fits` для копии на сайте, `data.html#sspc:ГГГГ/ММ/<файл>.fits` для SSPC, `data.html#<id>:…` для других источников (у файлов с компьютера ссылки нет).

## Данные наблюдений

Сканы настоящие: `python3 tools/make_site_data.py --src /путь/к/ratan-forecast/src файл_out.fits …` читает level2, рисует картинки кодом прогноза и пишет `data/scans/` и `data/observations.json` (добавляет к уже выгруженным). Каналы с явно испорченным сигналом (максимум I больше чем в 10 раз выше медианы по каналам) отбрасываются и перечислены в JSON в поле `dropped`. Нужны numpy, matplotlib, opencv-python и Pillow.

## Активные области и снимки Солнца

Номера активных областей NOAA показываются над графиками сканов и на диске: положения из сводки дня (`data/regions/<дата>.json`, иначе список SWPC `solar_regions.json`), доворот дифференциальным вращением к моменту скана. Сводки и снимки SDO для копии на сайте скачивает `tools/make_site_data.py --regions --sun` на машине с интернетом.

## Кэш браузера

При публикации workflow запускает `tools/stamp_version.py <sha>`: к адресам скриптов, стилей и импортов модулей дописывается `?v=<версия>`, чтобы браузер не смешивал новую страницу со старыми модулями.

## Запуск у себя

```
python3 -m http.server 8000
```

и открыть http://localhost:8000/. Открывать файлы напрямую (`file://`) нельзя: браузер не даст загрузить JSON.

## Публикация

При каждом push в `main` GitHub Actions (`.github/workflows/pages.yml`) выкладывает сайт на GitHub Pages: https://stokhch.github.io/prognoz-site/

## Архив и сводки

Страницы `archive.html`, `summary.html`, `region.html`, `tables.html` и лента `feed.xml` читают файлы ниже. Пока это демонстрационные данные (`"demo": true`): их пишет `python3 tools/make_demo_data.py` — синтетическое Солнце с фиксированным зерном, архив кончается днём перед `data/forecast.json`. Настоящая выгрузка из `ratan-forecast` заменяет файлы один к одному, страницы менять не нужно; после неё — `python3 tools/make_feed.py` (в Pages это делает workflow) и `python3 tools/validate_site.py`.

`data/history/index.json` — `{"years": [2025, 2026], "first": "2025-01-01", "last": "2026-11-08"}`.

`data/history/<год>.json` — прогноз каждого дня:

```json
{"year": 2026, "rule_version": "idl-2026-10", "window_h": [12, 84], "flare_min": "M1.0",
 "days": [{"day": "2026-11-05", "data_day": "2026-11-05", "age_days": 0, "label": "positive", "quality": "A",
           "observed": true,
           "rows": [{"noaa": "14342", "location": "N22W29", "x": 426, "y": 360, "flux2": 17.38, "flux3": 24.88,
                     "flux10": 11.6, "beam": 0.951, "flux3_corr": 26.17, "pol": -0.56, "area": 420, "label": "positive"}],
           "flares": [{"class": "M2.6", "peak": "2026-11-06T14:22", "noaa": "14342"}]}]}
```

`rows` — таблица Танаки–Эноме дня (как в `forecast.json`, плюс положение `x`, `y` в угловых секундах от центра диска и `pol` = V/I на 3 см); в дни без наблюдений `rows` пуст, а `rows_from` указывает день, по которому взят итог. `flares` — вспышки GOES не слабее `flare_min` с пиком в окне `window_h` часов от начала дня (одна вспышка попадает в окна трёх соседних дней) и с номером области по сводке NOAA. Из этого считается оправдываемость (`assets/verify.js`).

`data/indices/<год>.json` — полный поток Солнца, с.е.п.: `{"days": [{"date", "f107", "norp": {"1", "2", "3.75", "9.4", "17"}, "ratan": {"2", "3.75", "9.4", "17"}}]}`; `ratan` есть только в дни наблюдений (интеграл скана level2 по диску на ближайшей частоте).

`data/journal/<год>.json` — журнал: `{"entries": [{"date", "n_scans", "az": [-24, …, 24], "first_ut", "last_ut", "mode", "note"}]}`.

`data/sources/<дата>.json` — источники каждого скана дня (формат `tools/sources_to_json.py`, см. ниже); `data/sources/index.json` — `{"dates": [...]}`, список выгруженных дней, его обновляет `sources_to_json.py`. Страница области строит по ним ход потока в многоазимутальной серии.

Общий код: `assets/history.js` (загрузка по годам, области, CSV), `assets/verify.js` (таблица сопряжённости, TSS, HSS — с тестами), `assets/charts.js` (ряды по датам, точечные графики, без библиотек).

## Поиск циклотронных линий

`tools/lines/` — поиск узких спектральных особенностей (циклотронные линии, детали в V) в сканах ССПК level1 и level2; нужен только Python с numpy. На solar после клонирования репозитория в домашний каталог: `bash ~/prognoz-site/tools/lines/run.sh 2014-10-01 2014-10-10` — результаты в `~/lines-out/`. Подробности и описание результатов — `tools/lines/README.md`.

## Что дальше

- Экспорт настоящих данных из `ratan-forecast` (PostgreSQL) в `data/`, включая архив (`data/history`, `indices`, `journal`, `sources`).
- Английская версия.
- Перенос вычислений (EFRAT, ДНА, моделирование) — пока ссылки ведут на старый сайт.

## GOES and the source database on the analysis page

- GOES X-ray flux of the scan day: `data/goes/<date>.json` (written by `tools/make_site_data.py --goes`), otherwise the SWPC 7-day list in the browser.
- RATAN sources from the prognoz database (view `V_RAT_AR_NOAA`): on the prognoz VM
  `ORA_RO_PASS=... bash tools/export_sources.sh 2026-11-01 2026-11-09 > sources.tsv`,
  then anywhere with Python 3 `python3 tools/sources_to_json.py sources.tsv` → `data/sources/<date>.json`.
  Without the file the panel links to the old site table (`dbtables` in `data/config.json`).
