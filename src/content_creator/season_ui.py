from .styles import AnimationStyle

SEASON_HTML = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Мини-сериалы | AI Content Studio</title>
<style>
*{box-sizing:border-box}
:focus-visible{outline:2px solid #a7f36b;outline-offset:3px}
body{background:#101217;color:#f3f4f6;font:16px/1.5 system-ui;margin:0;overflow-wrap:anywhere}
main{max-width:900px;margin:auto;padding:32px 20px}
section,article{background:#16191f;padding:20px;border:1px solid #363945;border-radius:14px;margin:16px 0}
h2{margin-top:0}
.fields{display:grid;grid-template-columns:minmax(0,1fr) 160px;gap:16px}
.hint{font-size:14px;color:#b6bfcc;margin:4px 0 16px}
.summary{font-variant-numeric:tabular-nums;color:#d7dfeb}
@media(max-width:520px){.fields{display:block}main{padding:20px 12px}section,article{padding:14px}}
input,textarea,select{display:block;width:100%;padding:10px;margin:5px 0 14px;
background:#101217;color:inherit;border:1px solid #494d5a;border-radius:6px;font:inherit}
input[type=file]::file-selector-button{cursor:pointer;background:#292e3a;color:inherit;
border:1px solid #494d5a;border-radius:5px;padding:5px 9px;margin-right:10px}
textarea{min-height:180px;resize:vertical}
#new-season textarea{margin-bottom:0}
button{cursor:pointer;background:#a7f36b;color:#15210b;border:0;border-radius:6px;
padding:10px 14px;font:inherit;font-weight:600;margin:4px 8px 4px 0}
button:disabled{opacity:.5;cursor:wait}
a{color:#a7f36b;margin-right:12px;display:inline-block;text-underline-offset:3px}
article>a{margin-block:10px}
summary{cursor:pointer;margin:10px 0}
p{white-space:pre-wrap;overflow-wrap:anywhere}
#mode{color:#a7f36b}
#mode[data-mode="live"]{color:#ffc46b}
#error,.error{color:#ff9d9d}
progress{width:100%;accent-color:#a7f36b;max-width:520px}
.shot{padding:12px 0;border-top:1px solid #363945}
button.secondary{background:#292e3a;color:#f3f4f6;border:1px solid #494d5a}
dialog{width:min(720px,calc(100% - 24px));background:#181c25;color:inherit;
border:1px solid #494d5a;border-radius:14px;padding:16px}
dialog::backdrop{background:#000b}
video{display:block;width:100%;max-height:72vh;background:#000;margin:12px 0}
</style></head><body><main>
<a href="/">AI Content Studio</a><a href="/admin">Админ-панель</a><h1>Мини-сериалы</h1>
<p id="mode" data-mode="{{MODE}}" role="status">{{NOTICE}}</p>
<section>
<form id="new-season">
<div class="fields">
<label>Название<input name="title" maxlength="200" required></label>
<label>Количество серий<input name="episode_count" type="number" min="1" max="12" value="3" required></label>
</div>
<label>Стиль анимации<select name="animation_style">{{STYLES}}</select></label>
<p class="hint">Один стиль для всех серий, от первых кадров до повторных дублей.</p>
<label for="story">Исходный текст</label>
<p class="hint" id="import-help">Вставьте текст вручную или выберите TXT в кодировке UTF-8. Файл заменит текст в поле ниже. Можно внести правки. В работу уйдёт только содержимое поля.</p>
<input type="file" id="source-file" aria-label="Заполнить поле из TXT" accept=".txt,text/plain" aria-describedby="import-help">
<textarea id="story" name="source_text" maxlength="120000" required
  aria-describedby="import-help source-help" placeholder="Вставьте рассказ или выберите TXT выше"></textarea>
<p class="hint" id="source-help"><span id="source-count">0</span> / 120 000 символов · Для ручного деления на серии поставьте --- на отдельной строке.</p>
<button>Спланировать сезон</button>
</form>
<p id="error" role="alert"></p></section>
<div id="seasons"></div>
</main>
<dialog id="player-dialog"><h2 id="player-title"></h2>
<video id="player" controls controlslist="nodownload" playsinline preload="none"></video>
<form method="dialog"><button class="secondary">Закрыть</button></form></dialog>
<script>
const form = document.querySelector('#new-season');
const modeNotice = document.querySelector('#mode');
const studioMode = modeNotice.dataset.mode;
const error = document.querySelector('#error');
const feed = document.querySelector('#seasons');
const dialog = document.querySelector('#player-dialog');
const player = document.querySelector('#player');
const source = form.elements.source_text;
const count = document.querySelector('#source-count');
function updateCount() {
  count.textContent = source.value.length.toLocaleString('ru-RU');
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
  if (await submit('/seasons', data)) {
    form.reset();
    updateCount();
  }
  button.disabled = false;
  await refresh();
});
function action(card, season, label, path) {
  const button = add(card, 'button', label);
  button.onclick = async () => {
    button.disabled = true;
    await submit('/seasons/' + season.id + '/' + path);
    await refresh();
    button.disabled = false;
  };
}
function voices(card, season) {
  const panel = add(card, 'details', '');
  add(panel, 'summary', 'Голоса персонажей');
  const editor = add(panel, 'div', '');
  panel.ontoggle = async () => {
    if (!panel.open || editor.childElementCount) return;
    try {
      const lore = await request('/projects/' + season.id + '/lore');
      for (const entity of lore.filter(entry => entry.kind === 'character')) {
        const row = add(editor, 'form', '');
        const label = add(row, 'label', entity.name);
        const input = add(label, 'input', '');
        input.placeholder = 'ElevenLabs Voice ID';
        input.value = entity.voice_id && !entity.voice_id.startsWith('mock-') ? entity.voice_id : '';
        input.required = true;
        add(row, 'button', 'Сохранить голос');
        row.onsubmit = async event => {
          event.preventDefault();
          const status = add(row, 'span', '');
          try {
            await request('/projects/' + season.id + '/lore/' + entity.id + '/voice', {
              method:'PATCH', headers:{'Content-Type':'application/json'},
              body:JSON.stringify({voice_id:input.value.trim()})
            });
            status.textContent = 'Сохранено';
          } catch (failure) {
            status.textContent = failure.message;
          }
        };
      }
      if (!editor.childElementCount) add(editor, 'p', 'Персонажи пока не найдены.');
    } catch (failure) {
      error.textContent = failure.message;
    }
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
    for (const entry of [...index.seasons].reverse()) {
      const previous = document.getElementById('card-' + entry.id);
      if (versions.get(entry.id) === entry.version ||
          previous?.contains(document.activeElement) &&
          document.activeElement.matches('input, textarea')) continue;
      const state = await request('/studio/seasons/' + entry.id);
      if (busy || previous?.contains(document.activeElement) &&
          document.activeElement.matches('input, textarea')) continue;
      const {season, episodes} = state;
      const byID = new Map(episodes.map(run => [run.id, run]));
      const open = new Set([...(previous?.querySelectorAll('details[open]') || [])].map(node => node.id));
      const card = document.createElement('article');
      card.id = 'card-' + entry.id;
      add(card, 'h2', season.title);
      add(card, 'p', 'Стиль: ' + state.style_label).className = 'hint';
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
      if (canEdit && ['pending','planning','plan_failed'].includes(season.status)) {
        action(card, season, 'Продолжить планирование', 'plan');
      }
      if (['planned','preview_ready'].includes(season.status)) {
        const shots = episodes.reduce((total, run) => total + run.scenes.length, 0);
        const estimate = canGenerate ? ' · ' + (shots * state.clip_seconds) + ' с видео без повторов' : '';
        add(card, 'p', 'Серий — ' + episodes.length + ' · Планов — ' + shots + estimate).className = 'summary';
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
      if (canEdit && state.enable_audio && season.status === 'planned') voices(card, season);
      if (season.bible) {
        const bible = add(card, 'details', '');
        bible.id = season.id + '-bible';
        bible.open = open.has(bible.id);
        add(bible, 'summary', 'Библия сериала');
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
setInterval(refresh, 3000);
</script></body></html>""".replace("{{STYLES}}", "".join(
    f'<option value="{style.value}">{style.label}</option>' for style in AnimationStyle
))

