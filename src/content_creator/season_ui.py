from .casting import LANGUAGES
from .styles import AnimationStyle

SEASON_HTML = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Мини-сериалы · Content Creator</title>
<link rel="stylesheet" href="/ui/theme.css">
<link rel="stylesheet" href="/ui/studio.css">
<script src="/ui/forecast.js"></script>
</head><body>
<header class="mast wrap">
<a class="brand" href="/studio/seasons">Content Creator</a>
<nav aria-label="Студия"><a href="/studio/seasons" aria-current="page">Мини-сериалы</a><a href="/">Один выпуск</a><a href="/admin">Настройки</a></nav>
</header>
<main class="wrap">
<div class="hero">
<div><h1>Мини-<em>сериалы</em></h1>
<p id="mode" data-mode="{{MODE}}" role="status">{{NOTICE}}</p></div>
<img src="/ui/frames.svg" alt="" width="540" height="194">
</div>
<section aria-label="Новый сезон">
<form id="new-season">
<div class="setup">
<h2><span>01</span> Параметры сезона</h2>
<label>Название<input name="title" maxlength="200" placeholder="Например, Последний поезд" required></label>
<div class="fields">
<label>Стиль анимации<select name="animation_style">{{STYLES}}</select></label>
<label>Серий<input name="episode_count" type="number" min="1" max="12" value="3" required></label>
</div>
<label class="language">Язык выпуска<select name="language" aria-describedby="language-help">{{LANGUAGES}}</select></label>
<p class="hint" id="language-help"></p>
<div id="inherit" hidden>
<label class="language">Библиотека сезона<select name="library_from">
<option value="">Новая история</option></select></label>
<p class="hint">Выберите предыдущий сезон, чтобы сохранить стиль, образы, голоса и локации.</p>
</div>
</div>
<div class="story">
<div class="row">
<h2><label for="story"><span>02</span> Рассказ</label></h2>
<label class="upload"><input type="file" id="source-file" accept=".txt,text/plain" aria-describedby="import-help">
<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><path d="M8 11V2m-4 4 4-4 4 4M2 10v4h12v-4"/></svg>Загрузить TXT</label>
</div>
<textarea id="story" name="source_text" maxlength="120000" required
  aria-describedby="import-help source-help" placeholder="Вставьте текст рассказа или загрузите файл…"></textarea>
<div class="row hint"><span id="import-help">Файл UTF-8 заменит текст в поле.</span>
<span class="counter"><span id="source-count">0</span> / 120 000</span></div>
</div>
<div id="forecast"></div>
<div class="submit-row">
<p id="source-help">Чтобы разделить серии вручную, поставьте <code>---</code> на отдельной строке.</p>
<button type="submit">Спланировать сезон <span aria-hidden="true">→</span></button>
</div>
</form>
<p id="error" role="alert"></p></section>
<section class="library" id="library" tabindex="-1" aria-labelledby="library-heading">
<h2 id="library-heading">Мои сезоны <span id="total"></span></h2>
<p id="empty" class="hint" hidden>Здесь появятся раскадровки, сценарии и готовые серии.</p>
<div id="seasons"></div>
</section>
</main>
<dialog id="player-dialog"><h2 id="player-title"></h2>
<video id="player" controls controlslist="nodownload" playsinline preload="none"></video>
<form method="dialog"><button class="secondary">Закрыть</button></form></dialog>
<script>
const form = document.querySelector('#new-season');
const modeNotice = document.querySelector('#mode');
const studioMode = modeNotice.dataset.mode;
const language = form.elements.language;
function languageHint() {
  document.querySelector('#language-help').textContent = language.value === 'source'
    ? 'Сценарий и речь на языке рассказа. Для казахской озвучки выберите «Казахский».'
    : studioMode === 'mock' ? 'В MOCK перевод и озвучка не выполняются.'
    : 'OpenAI переведёт рассказ до планирования. Перевод оплачивается отдельно.' +
      (language.value === 'kk' ? ' Для речи используется Eleven v3.' : '');
}
language.addEventListener('change', languageHint);
languageHint();
const error = document.querySelector('#error');
const feed = document.querySelector('#seasons');
const dialog = document.querySelector('#player-dialog');
const player = document.querySelector('#player');
const source = form.elements.source_text;
const count = document.querySelector('#source-count');
const episodeCount = form.elements.episode_count;
const parentSeason = form.elements.library_from;
const style = form.elements.animation_style;
function inheritStyle() {
  style.disabled = !!parentSeason.value;
  if (style.disabled) style.value = parentSeason.selectedOptions[0].dataset.style;
}
parentSeason.addEventListener('change', inheritStyle);
function previewCost() {
  videoForecast.render(episodeCount.valueAsNumber, null, Array.from(source.value).length);
}
episodeCount.addEventListener('input', previewCost);
videoForecast.init(previewCost);
function updateCount() {
  count.textContent = source.value.length.toLocaleString('ru-RU');
  previewCost();
}
source.addEventListener('input', () => {
  document.querySelector('#source-file').value = '';
  updateCount();
});
document.querySelector('#source-file').addEventListener('change', async event => {
  const input = event.target;
  const file = input.files[0];
  if (!file) return;
  error.textContent = '';
  if (file.size > 4 * source.maxLength + 3) {
    error.textContent = 'Файл слишком большой. Выберите текст до 120 000 символов.';
    input.value = '';
    return;
  }
  const submit = form.querySelector('button');
  submit.disabled = true;
  try {
    const decoded = new TextDecoder('utf-8', {fatal:true}).decode(await file.arrayBuffer());
    const text = decoded.replaceAll('\r\n', '\n');
    if (!text.trim() || text.length > source.maxLength) {
      error.textContent = 'Выберите непустой файл до 120 000 символов. Текст в форме сохранён.';
      input.value = '';
      return;
    }
    if (source.value && !confirm('Заменить текущий текст содержимым файла?')) {
      input.value = '';
      return;
    }
    source.value = text;
    updateCount();
  } catch {
    error.textContent = 'Не удалось прочитать файл. Сохраните его в UTF-8 и попробуйте снова.';
    input.value = '';
  } finally {
    submit.disabled = false;
  }
});
dialog.addEventListener('close', () => {
  player.pause();
  player.removeAttribute('src');
  player.replaceChildren();
  player.load();
});
let busy = false;
const versions = new Map();
const drafts = new Map();
let refreshing = false;
const states = {
  pending:'В очереди', planning:'Планируется', planned:'План готов',
  plan_failed:'Ошибка планирования', previewing:'Собирается аниматик',
  preview_failed:'Ошибка аниматика', preview_ready:'Аниматики готовы',
  rendering:'Генерация эпизодов', render_failed:'Ошибка генерации', completed:'Готово'
};
function add(parent, type, value) {
  const element = document.createElement(type);
  element.textContent = value;
  parent.append(element);
  return element;
}
async function request(path, options) {
  const url = new URL(path, location.origin);
  if (options?.method) url.searchParams.set('studio_mode', studioMode);
  const response = await fetch(url, options);
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Ошибка запроса');
  return body;
}
async function submit(path, data, method = 'POST') {
  busy = true;
  error.textContent = '';
  try {
    await request(path, {method, headers:{'Content-Type':'application/json'},
                         body:data === undefined ? undefined : JSON.stringify(data)});
    return true;
  } catch (failure) {
    error.textContent = failure.message;
    return false;
  } finally {
    busy = false;
  }
}
form.addEventListener('submit', async event => {
  event.preventDefault();
  const button = form.querySelector('button');
  button.disabled = true;
  const data = Object.fromEntries(new FormData(form));
  data.episode_count = Number(data.episode_count);
  const created = await submit('/seasons', data);
  if (created) {
    form.reset();
    inheritStyle();
    languageHint();
    updateCount();
  }
  button.disabled = false;
  await refresh();
  if (created) document.querySelector("#library").focus();
});
function action(card, season, label, path) {
  const button = add(card, 'button', label);
  if (path === 'render' && season.status === 'planned') button.className = 'secondary';
  button.onclick = async () => {
    button.disabled = true;
    await submit('/seasons/' + season.id + '/' + path);
    await refresh();
    button.disabled = false;
  };
}
function libraryPanel(card, season) {
  const panel = add(card, 'details', '');
  add(panel, 'summary', 'Библиотека · Образы, локации и кадры');
  const gallery = add(panel, 'div', '');
  gallery.className = 'gallery';
  function tile(title, url, description) {
    const item = add(gallery, 'div', '');
    if (url) {
      const link = add(item, 'a', '');
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener';
      const img = add(link, 'img', '');
      img.alt = title;
      img.loading = 'lazy';
      img.src = url;
    }
    add(item, 'strong', title);
    add(item, 'p', description).className = 'hint';
  }
  panel.ontoggle = async () => {
    if (!panel.open || gallery.childElementCount) return;
    try {
      const data = await request('/studio/seasons/' + season.id + '/library');
      if (season.art_direction) tile('Стиль сезона', null, season.art_direction);
      for (const e of data.entities) {
        const type = e.kind === 'character' ? 'Персонаж' : 'Локация';
        tile(type + ' · ' + e.name, e.image, [
          e.inherited_from && 'Из предыдущего сезона', e.description,
          e.wardrobe && 'Одежда — ' + e.wardrobe, e.expressions && 'Мимика — ' + e.expressions,
          !e.image && season.mode === 'live' && 'Эталон ещё не создан'
        ].filter(Boolean).join(String.fromCharCode(10)));
      }
      for (const f of data.frames) {
        tile('Серия ' + f.episode + ' · План ' + f.shot + (f.ending ? ' · Финал' : ''), f.image,
          [f.reused && 'Из кеша', f.location !== 'unknown' && f.location, f.continuity]
            .filter(Boolean).join(String.fromCharCode(10)));
      }
      if (!gallery.childElementCount) tile('Библиотека пуста', null, 'Кадры появятся после сборки аниматика.');
    } catch (failure) { gallery.textContent = failure.message; }
  };
}
function voices(card, season) {
  const panel = add(card, 'details', '');
  add(panel, 'summary', 'Голоса рассказчика и персонажей');
  const editor = add(panel, 'div', '');
  panel.ontoggle = async () => {
    if (!panel.open || editor.childElementCount) return;
    try {
      const lore = await request('/projects/' + season.id + '/lore');
      const roles = lore.filter(entry => ['narrator','character'].includes(entry.kind))
        .sort((a,b) => Number(b.kind === 'narrator') - Number(a.kind === 'narrator'));
      let catalog = [];
      if (season.mode === 'live') {
        try {
          catalog = await request('/admin/api/voices', {headers:{'X-Studio-Admin':'1'}});
        } catch {
          add(editor, 'p', 'Библиотека ElevenLabs недоступна. Можно ввести Voice ID вручную.').className = 'hint';
        }
      }
      const selectors = new Map();
      function markTaken() {
        for (const [role, select] of selectors) {
          for (const option of select.options) {
            option.disabled = !!option.value && roles.some(other =>
              other !== role && other.voice_id === option.value);
          }
        }
      }
      const player = document.createElement('audio');
      player.controls = true;
      player.preload = 'none';
      for (const entity of roles) {
        const row = add(editor, 'form', '');
        const label = add(row, 'label', entity.name + ' · ' + (entity.voice_name ||
          (entity.voice_id ? 'Назначен вручную' : 'Автоподбор перед озвучкой')));
        if (season.mode === 'mock') continue;
        const select = add(label, 'select', '');
        selectors.set(entity, select);
        select.add(new Option('Ввести Voice ID вручную', ''));
        for (const voice of catalog) select.add(new Option(voice.name, voice.id));
        const input = add(row, 'input', '');
        input.placeholder = 'ElevenLabs Voice ID';
        input.setAttribute('aria-label', 'Voice ID · ' + entity.name);
        input.value = entity.voice_id || '';
        input.required = true;
        const listen = add(row, 'button', 'Прослушать');
        listen.type = 'button';
        listen.className = 'secondary';
        const save = add(row, 'button', 'Сохранить голос');
        const status = add(row, 'p', '');
        status.setAttribute('role','status');
        function choose() {
          player.pause();
          player.remove();
          const voice = catalog.find(v => v.id === select.value);
          input.hidden = !!voice;
          if (voice) input.value = voice.id;
          const sample = catalog.find(v => v.id === input.value)?.sample;
          listen.disabled = !sample;
          listen.textContent = sample ? 'Прослушать' : 'Нет демозаписи';
          status.textContent = '';
          listen.onclick = async () => {
            try {
              player.src = sample;
              row.append(player);
              await player.play();
            } catch { status.textContent = 'Не удалось открыть демозапись ElevenLabs.'; }
          };
        }
        select.value = catalog.some(v => v.id === input.value) ? input.value : '';
        select.onchange = choose;
        input.oninput = choose;
        choose();
        row.onsubmit = async event => {
          event.preventDefault();
          const voiceId = input.value.trim();
          save.disabled = true;
          try {
            await request('/projects/' + season.id + '/lore/' + entity.id + '/voice', {
              method:'PATCH', headers:{'Content-Type':'application/json'},
              body:JSON.stringify({voice_id:voiceId})
            });
            entity.voice_id = voiceId;
            label.firstChild.textContent = entity.name + ' · ' +
              (catalog.find(v => v.id === voiceId)?.name || 'Назначен вручную');
            markTaken();
            status.textContent = 'Сохранено';
          } catch (failure) {
            status.textContent = failure.message;
          } finally { save.disabled = false; }
        };
      }
      markTaken();
      if (!roles.length) add(editor, 'p', 'Голоса пока не назначены.');
    } catch (failure) { editor.textContent = failure.message; }
  };
}
function assetURL(run, path) {
  const filename = path.replaceAll(String.fromCharCode(92), '/').split('/').pop();
  return '/assets/' + encodeURIComponent(run.id) + '/' + encodeURIComponent(filename);
}
function playButton(parent, run, artifact, label) {
  if (!artifact.path.toLowerCase().endsWith('.mp4')) return;
  const button = add(parent, 'button', label);
  button.className = 'secondary';
  button.onclick = () => {
    document.querySelector('#player-title').textContent = run.title + ' · ' + label;
    player.replaceChildren();
    if (artifact.metadata.web_subtitles) {
      const subtitles = document.createElement('track');
      subtitles.kind = 'subtitles';
      subtitles.label = 'Субтитры';
      subtitles.src = assetURL(run, artifact.metadata.web_subtitles);
      player.append(subtitles);
    }
    player.src = assetURL(run, artifact.path);
    dialog.showModal();
    player.play().catch(() => {});
  };
}
function progress(parent, completed, total, label) {
  add(parent, 'p', label);
  if (!total) return;
  const meter = add(parent, 'progress', '');
  meter.max = total;
  meter.value = completed;
  meter.setAttribute('aria-label', label);
}
function reviewShot(parent, season, run, shot, canEdit, state) {
  const block = add(parent, 'div', '');
  block.className = 'shot';
  add(block, 'strong', shot.ordinal + '. ' + shot.title);
  if (shot.narration) add(block, 'p', shot.narration);
  for (const line of shot.dialogue) add(block, 'p', line.character + ': ' + line.text);
  if (shot.camera) add(block, 'p', shot.camera);
  const takes = run.artifacts.filter(a => a.kind === 'video_clip' && a.scene_id === shot.id);
  const current = takes.find(a => a.metadata.qc === 'accepted');
  if (current) playButton(block, run, current, 'Смотреть план');
  const path = 'episodes/' + run.id + '/shots/' + shot.id;
  if (season.status === 'planned' && canEdit) {
    const editor = add(block, 'details', '');
    editor.id = 'edit-' + shot.id;
    add(editor, 'summary', 'Редактировать план');
    const form = add(editor, 'form', '');
    const fields = {
      narration: ['Текст рассказчика', shot.narration || ''],
      visual_prompt: ['Действие и ключевой кадр', shot.visual_prompt],
      end_frame: ['Финальный кадр', shot.end_frame || ''],
      dialogue_text: ['Реплики (Имя: текст)', shot.dialogue.map(
        line => line.character + ': ' + line.text).join(String.fromCharCode(10))]
    };
    for (const [name, [label, value]] of Object.entries(fields)) {
      const input = add(add(form, 'label', label), 'textarea', '');
      input.name = name;
      const key = shot.id + ':' + name;
      input.value = drafts.get(key) ?? value;
      input.oninput = () => drafts.set(key, input.value);
    }
    add(form, 'button', 'Сохранить план');
    form.onsubmit = async event => {
      event.preventDefault();
      if (await submit('/seasons/' + season.id + '/' + path,
                       Object.fromEntries(new FormData(form)), 'PATCH')) {
        for (const name of Object.keys(fields)) drafts.delete(shot.id + ':' + name);
        editor.open = false;
        await refresh();
      }
    };
  }
  const canReview = ['completed','render_failed'].includes(season.status)
    && !run.approved && canEdit && run.status === 'completed';
  const pending = run.pending_manual_shots.includes(shot.id);
  for (const take of takes.filter(a => ['candidate','replaced'].includes(a.metadata.qc))) {
    const row = add(block, 'div', '');
    const candidate = take.metadata.qc === 'candidate';
    add(row, 'p', (candidate ? 'Новый дубль ' : 'Предыдущий дубль ') + take.metadata.attempt);
    playButton(row, run, take, 'Смотреть дубль ' + take.metadata.attempt);
    if (canReview) {
      action(row, season, 'Использовать этот дубль', path + '/takes/' + take.metadata.attempt + '/select');
      if (candidate) action(row, season, 'Оставить текущий', path + '/takes/' + take.metadata.attempt + '/discard');
    }
  }
  if (current && canReview && state.enable_video) {
    const available = Math.max(0, state.manual_budget - run.manual_video_seconds);
    add(block, 'p', 'Осталось на новые дубли: ' + available + ' с');
    if (!pending && available < state.clip_seconds) return;
    const correction = add(block, 'input', '');
    correction.placeholder = 'Что изменить в новом дубле (необязательно)';
    correction.maxLength = 700;
    correction.value = drafts.get(shot.id) || '';
    correction.oninput = () => drafts.set(shot.id, correction.value);
    correction.setAttribute('aria-label', 'Правка для нового дубля');
    const button = add(block, 'button', pending ? 'Продолжить попытку' : 'Перегенерировать план');
    button.className = 'secondary';
    button.onclick = async () => {
      button.disabled = true;
      if (await submit('/seasons/' + season.id + '/' + path + '/regenerate', {note:correction.value})) {
        drafts.delete(shot.id);
      }
      await refresh();
      button.disabled = false;
    };
  }
}
const phases = {
  keyframes:'Подготовка ключевых кадров', generating:'Видеомодель генерирует план',
  regenerating:'Генерация нового дубля', quality:'Проверка клипа', montage:'Монтаж эпизода'
};
const stages = {
  ingest:'Ожидает', storyboard:'Раскадровка', focus_group:'Проверка сценария', lore:'Референсы',
  audio:'Озвучка', video:'Подготовка видео', quality:'Проверка', edit:'Монтаж', complete:'Собран'
};
async function refresh() {
  if (busy || refreshing) return;
  refreshing = true;
  try {
    const index = await request('/studio/state');
    if (index.mode !== studioMode) {
      modeNotice.textContent = 'Режим студии изменился. Обновите страницу перед запуском.';
      form.querySelector('button').disabled = true;
      return;
    }
    document.querySelector('#total').textContent = index.seasons.length;
    document.querySelector('#empty').hidden = !!index.seasons.length;
    for (const entry of [...index.seasons].reverse()) {
      const previous = document.getElementById('card-' + entry.id);
      if (versions.get(entry.id) === entry.version ||
          previous?.contains(document.activeElement) &&
          document.activeElement.matches('input, textarea')) continue;
      const state = await request('/studio/seasons/' + entry.id);
      if (busy || previous?.contains(document.activeElement) &&
          document.activeElement.matches('input, textarea')) continue;
      const {season, episodes} = state;
      const existingOption = Array.from(parentSeason.options).find(option => option.value === season.id);
      if (season.mode === studioMode && ['planned','preview_ready','completed'].includes(season.status)) {
        if (!existingOption) {
          const option = new Option(season.title + ' · ' + state.style_label, season.id);
          option.dataset.style = season.animation_style;
          parentSeason.add(option, 1);
        }
      } else if (existingOption) {
        existingOption.remove();
        inheritStyle();
      }
      document.querySelector('#inherit').hidden = parentSeason.options.length === 1;
      const byID = new Map(episodes.map(run => [run.id, run]));
      const open = new Set([...(previous?.querySelectorAll('details[open]') || [])].map(node => node.id));
      const card = document.createElement('article');
      card.id = 'card-' + entry.id;
      add(card, 'h3', season.title);
      const lang = language.querySelector('option[value="' + season.language + '"]');
      add(card, 'p', state.style_label + ' · ' + (lang?.textContent || 'Как в оригинале')).className = 'hint';
      const mode = season.mode || index.mode;
      const canEdit = !state.busy && mode === index.mode;
      const canGenerate = canEdit && state.enable_video;
      const awaiting = season.status === 'completed' && episodes.some(run => !run.approved);
      add(card, 'p', (awaiting ? 'Эпизоды ждут проверки' : states[season.status] || season.status)
          + (mode === 'mock' ? ' · Тест без генерации медиа' : ''));
      if (mode === 'mixed') {
        add(card, 'p', 'В сезоне есть тестовые и реальные файлы. Доступен только просмотр.');
      } else if (mode !== index.mode) {
        add(card, 'p', 'Чтобы продолжить, запустите студию с CC_MODE=' + mode + '.');
      }
      if (['rendering','render_failed','completed'].includes(season.status)) {
        const done = episodes.filter(run => run.artifacts.some(a => a.kind === 'final_video')).length;
        progress(card, done, season.episode_count, 'Собрано серий: ' + done + ' из ' + season.episode_count);
      }
      if (state.busy) add(card, 'p', 'Задача в очереди или выполняется').setAttribute('role', 'status');
      if (season.error) add(card, 'p', season.error).className = 'error';
      if (season.cast_warning && season.status === 'planned') {
        add(card, 'p', 'Подбор голосов не завершён. ' + season.cast_warning +
          ' Повторим перед озвучкой.').className = 'error';
      }
      if (mode === 'live' && season.language !== 'source' && season.outline.length) {
        add(card, 'a', 'Скачать перевод TXT').href = '/seasons/' + season.id + '/translation.txt';
      }
      if (canEdit && ['pending','planning','plan_failed'].includes(season.status)) {
        action(card, season, 'Продолжить планирование', 'plan');
      }
      if (['planned','preview_ready'].includes(season.status)) {
        const shots = episodes.reduce((total, run) => total + run.scenes.length, 0);
        const speech = episodes.reduce((total, run) => total + run.scenes.reduce((sum, scene) =>
          sum + [...scene.narration].length + scene.dialogue.reduce((n, line) => n + [...line.text].length, 0), 0), 0);
        const money = amount => amount.toLocaleString('ru-RU', {maximumFractionDigits:2}) + ' ₸';
        const estimate = canGenerate ? ' · ' + (shots * state.clip_seconds) + ' с видео без повторов' +
          ' · Видео ≈ ' + money(shots * state.clip_kzt) : '';
        add(card, 'p', 'Серий — ' + episodes.length + ' · Планов — ' + shots + estimate).className = 'summary';
        if (canGenerate && state.enable_audio) {
          const suffix = season.status === 'preview_ready' ? ' · Готовые записи используются повторно.' : '';
          add(card, 'p', 'Озвучка по сценарию · ' + speech.toLocaleString('ru-RU') + ' симв. ≈ ' +
            money(speech * state.speech_kzt) + ' · Видео и речь в LIVE ≈ ' +
            money(shots * state.clip_kzt + speech * state.speech_kzt) + suffix).className = 'summary';
        }
      }
      if (canGenerate && ['planned','previewing','preview_failed'].includes(season.status)) {
        action(card, season, 'Собрать аниматики', 'preview');
      }
      if (canGenerate && ['planned','preview_ready','rendering','render_failed'].includes(season.status)) {
        action(card, season, 'Запустить генерацию эпизодов', 'render');
      }
      if (!['pending','planning','plan_failed'].includes(season.status)) {
        const script = add(card, 'a', 'Скачать сценарий TXT');
        script.href = '/seasons/' + season.id + '/script.txt';
      }
      if (canEdit && state.enable_audio && state.enable_video && season.status === 'planned') voices(card, season);
      if (season.outline.length) libraryPanel(card, season);
      if (season.bible) {
        const bible = add(card, 'details', '');
        bible.id = season.id + '-bible';
        bible.open = open.has(bible.id);
        add(bible, 'summary', 'Мир и персонажи');
        add(bible, 'p', season.bible);
      }
      season.episode_ids.forEach((id, index) => {
        const run = byID.get(id);
        if (!run) return;
        const episode = add(card, 'details', '');
        episode.id = id;
        episode.open = open.has(id) || (run.media_phase && run.stage !== 'complete');
        const phase = season.status === 'planned' ? 'План готов' :
          season.status === 'preview_ready' ? 'Аниматик готов' :
          phases[run.media_phase] || stages[run.stage] || run.stage;
        const title = mode === 'mock' && run.title === 'Episode ' + (index + 1)
          ? 'Серия ' + (index + 1) : (index + 1) + '. ' + run.title;
        add(episode, 'summary', title + ' · ' + phase);
        if (run.error) add(episode, 'p', run.error).className = 'error';
        for (const job of run.uncertain_fal_jobs || []) {
          if (!canEdit) continue;
          const row = add(episode, 'div', '');
          add(row, 'p', 'Проверьте историю fal: ' + job.label);
          const field = add(add(row, 'label', 'ID запроса fal'), 'input', '');
          const attach = add(row, 'button', 'Привязать запрос');
          const reset = add(row, 'button', 'В fal нет запроса — разрешить повтор');
          async function reconcile(requestId) {
            const endpoint = '/seasons/' + season.id + '/episodes/' + run.id + '/fal/reconcile';
            if (await submit(endpoint, {job_id:job.id, request_id:requestId})) {
              field.blur();
              await refresh();
            }
          }
          attach.onclick = () => { if (field.value.trim()) reconcile(field.value.trim()); };
          reset.onclick = () => reconcile(null);
        }
        if (run.active_shot_id) {
          const active = run.scenes.find(shot => shot.id === run.active_shot_id);
          if (active) add(episode, 'p', phase + ' · план ' + active.ordinal + '. ' + active.title);
        }
        if (['rendering','render_failed','completed'].includes(season.status)) {
          const ready = new Set(run.artifacts.filter(a => a.kind === 'video_clip'
            && a.metadata.qc === 'accepted').map(a => a.scene_id)).size;
          progress(episode, ready, run.scenes.length, 'Готово планов: ' + ready + ' из ' + run.scenes.length);
        }
        add(episode, 'p', season.outline[index].purpose);
        if (mode === 'live' && season.outline[index].closing_state) {
          add(episode, 'p', 'К концу серии — ' + season.outline[index].closing_state);
        }
        const animatic = run.artifacts.find(item => item.kind === 'animatic');
        const final = run.artifacts.find(item => item.kind === 'final_video');
        for (const warning of (final || animatic)?.metadata.dialogue_overruns || []) {
          const shot = run.scenes.find(item => item.id === warning.scene_id);
          if (shot) add(episode, 'p', 'План ' + shot.ordinal + ': реплики ' +
            warning.speech_seconds + ' с при видео ' + warning.clip_seconds + ' с.').className = 'error';
        }
        if (animatic) playButton(episode, run, animatic, 'Смотреть аниматик');
        if (final) {
          playButton(episode, run, final, 'Смотреть эпизод');
          const episodePath = 'episodes/' + run.id;
          if (run.approved) {
            add(episode, 'p', 'Эпизод утверждён');
            if (final.path.toLowerCase().endsWith('.mp4')) {
              const download = add(episode, 'a', 'Скачать MP4');
              download.href = '/seasons/' + season.id + '/' + episodePath + '/download';
            }
          } else if (canEdit && ['completed','render_failed'].includes(season.status) &&
                     !run.artifacts.some(a => a.metadata.qc === 'candidate') &&
                     !run.pending_manual_shots.length) {
            action(episode, season, 'Утвердить эпизод', episodePath + '/approve');
          }
        }
        for (const shot of run.scenes) reviewShot(episode, season, run, shot, canEdit, state);
      });
      if (previous) previous.replaceWith(card);
      else feed.prepend(card);
      versions.set(entry.id, entry.version);
    }
  } catch (failure) {
    error.textContent = failure.message;
  } finally {
    refreshing = false;
  }
}
refresh();
function refreshVisible() {
  if (!document.hidden) refresh();
}
document.addEventListener('visibilitychange', refreshVisible);
setInterval(refreshVisible, 3000);
</script></body></html>""".replace("{{LANGUAGES}}", "".join(
    f'<option value="{code}">{name}</option>' for code, name in LANGUAGES.items()
)).replace("{{STYLES}}", "".join(
    f'<option value="{style.value}">{style.label}</option>' for style in AnimationStyle
))

