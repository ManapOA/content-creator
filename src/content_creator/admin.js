'use strict';
const $ = id => document.getElementById(id);
const providers = {
  OPENAI_API_KEY: ['OpenAI · Astra', 'https://platform.openai.com/api-keys'],
  FAL_KEY: ['fal · MiniMax', 'https://fal.ai/dashboard/keys'],
  ELEVENLABS_API_KEY: ['ElevenLabs', 'https://elevenlabs.io/app/developers/api-keys']
};
const roles = {text:'Сценарий', vision:'Проверка кадров', image:'Изображения', video:'Видео', speech:'Озвучка'};
let config;
let saving = false;
let period = 30;
let usageRequest = 0;

function add(parent, tag, text, className = '') {
  const element = document.createElement(tag);
  element.textContent = text;
  if (className) element.className = className;
  parent.append(element);
  return element;
}
function message(id, text) {
  $(id).textContent = text;
  $(id).hidden = !text;
}
async function request(path, data) {
  const options = {cache: 'no-store', headers: {'X-Studio-Admin': '1'}};
  if (data) {
    options.method = 'POST';
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(data);
  }
  let response;
  try {
    response = await fetch('/admin/api/' + path, options);
  } catch {
    throw new Error('Нет связи со студией. Проверьте, запущен ли сервер.');
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Запрос не выполнен.');
  return result;
}

// Usage figures always come from the running server, including the exchange rate.
const number = n => n.toLocaleString('ru-RU', {maximumFractionDigits: 2});
const money = n => (n > 0 && n < 0.01 ? '< 0,01' : number(n)) + ' ₸';
function price(row) {
  if (row.unpriced && row.unpriced === row.requests) return 'Нет цены';
  return (row.unpriced ? 'от ' : '') + money(row.kzt);
}
function media(row) {
  return [row.images && number(row.images) + ' изобр.', row.video_seconds && number(row.video_seconds) + ' с',
          row.characters && number(row.characters) + ' симв.'].filter(Boolean).join(' · ') || '—';
}
function table(id, rows) {
  $(id).replaceChildren();
  const headings = $(id).closest('table').querySelectorAll('th');
  for (const cells of rows) {
    const tr = add($(id), 'tr', '');
    cells.forEach((text, i) => {
      add(tr, 'td', text).dataset.label = headings[i].textContent;
    });
  }
}
function renderReport({totals, month, monthly_budget_kzt: budget, usd_kzt: rate, models, recent}) {
  $('kzt').textContent = price(totals);
  $('usd').textContent = totals.requests && totals.requests === totals.unpriced ? 'Нет данных для расчёта'
    : '$' + totals.usd.toLocaleString('ru-RU', {maximumFractionDigits:6}) + ' · курс ' + number(rate) + ' ₸';
  $('tokens').textContent = number(totals.total_tokens);
  $('split').textContent = 'Вход ' + number(totals.input_tokens) + ' · выход ' + number(totals.output_tokens);
  $('requests').textContent = number(totals.requests);
  $('images').textContent = 'Изображений ' + number(totals.images) + ' · клипов ' + number(totals.videos);
  $('seconds').textContent = number(totals.video_seconds);
  $('speech').textContent = 'Озвучено символов ' + number(totals.characters);
  $('budget-label').textContent = price(month) + (budget
    ? ' из ' + money(budget) + (month.kzt >= budget ? ' · Лимит достигнут'
      : month.unpriced ? '' : ' · Доступно по оценке ' + money(budget-month.kzt))
    : ' · Лимит не задан');
  $('meter').hidden = !budget;
  $('meter').max = budget || 1;
  $('meter').value = month.kzt;
  $('meter').classList.toggle('full', month.kzt >= budget);
  message('unpriced', totals.unpriced || month.unpriced
    ? 'В сумму не вошли запросы без цены или счётчиков. За выбранный период их ' + totals.unpriced + ', за текущий месяц ' + month.unpriced + '.' : '');
  $('empty').hidden = Boolean(models.length);
  $('history').hidden = $('by-model').hidden = !models.length;
  table('models-body', models.map(row => [
    row.provider + ' / ' + row.model, number(row.requests), number(row.input_tokens), number(row.cached_tokens),
    number(row.output_tokens), media(row), price(row)
  ]));
  table('recent-body', recent.map(row => [
    new Date(row.created_at).toLocaleString('ru-RU'), row.model,
    row.role === 'Series showrunner' ? 'План сезона' : row.role || roles[row.kind],
    row.total_tokens ? number(row.total_tokens) + ' ток.' : media(row), price(row)
  ]));
  $('report').hidden = false;
}
async function loadUsage() {
  const id = ++usageRequest;
  $('refresh').disabled = true;
  message('usage-error', '');
  try {
    const report = await request('usage?days=' + period);
    if (id === usageRequest) renderReport(report);
  } catch (error) {
    if (id === usageRequest) {
      $('report').hidden = true;
      message('usage-error', error.message);
    }
  } finally {
    if (id === usageRequest) $('refresh').disabled = false;
  }
}
document.querySelectorAll('[data-days]').forEach(btn => {
  btn.onclick = () => {
    period = Number(btn.dataset.days);
    for (const option of btn.parentElement.children) option.setAttribute('aria-pressed', option === btn);
    loadUsage();
  };
});
$('refresh').onclick = loadUsage;

// An empty replacement field leaves the stored key untouched. Only the explicit
// delete action stages an empty value. A revealed key never enters the draft.
const removals = new Set();
const replacements = new Map();
const closeReveals = [];
function conceal() {
  for (const hide of closeReveals) hide();
}
function drawProviders() {
  conceal();
  closeReveals.length = 0;
  replacements.clear();
  removals.clear();
  $('providers').replaceChildren();
  for (const [name, [title, url]] of Object.entries(providers)) {
    const exists = config.keys[name].configured;
    const row = add($('providers'), 'div', '', 'key-row');
    const info = add(row, 'div', '');
    add(info, 'strong', title);
    const link = add(info, 'a', 'Кабинет ↗');
    link.href = url;
    link.target = '_blank';
    link.rel = 'noreferrer';
    const status = add(info, 'div', name + ' · ', 'key-meta');
    const badge = add(status, 'span', exists ? 'Есть ключ' : 'Нет ключа', exists ? 'configured' : '');
    if (config.overridden.includes(name)) {
      add(row, 'span', 'Задан в системе', 'key-meta');
      continue;
    }
    const buttons = add(row, 'div', '', 'buttons');
    const show = add(buttons, 'button', 'Показать');
    const replace = add(buttons, 'button', exists ? 'Заменить' : 'Добавить');
    const remove = add(buttons, 'button', 'Удалить', 'quiet remove');
    show.hidden = remove.hidden = !exists;
    const entry = add(row, 'div', '', 'key-entry');
    entry.hidden = true;
    const field = add(entry, 'input', '');
    field.type = 'password';
    field.autocomplete = 'new-password';
    field.spellcheck = false;
    field.setAttribute('aria-label', name);
    field.maxLength = 4096;
    field.placeholder = 'Новый ключ ' + title;
    const toggle = add(entry, 'button', 'Показать ввод');
    const error = add(row, 'span', '', 'error');
    error.hidden = true;
    let timer, version = 0;
    function hide() {
      version++;
      clearTimeout(timer);
      if (field.readOnly) {
        field.value = '';
        field.readOnly = false;
        entry.hidden = true;
      }
      field.type = 'password';
      show.textContent = 'Показать';
      toggle.textContent = 'Показать ввод';
    }
    closeReveals.push(hide);
    function expose() {
      field.type = 'text';
      timer = setTimeout(hide, 20000);
    }
    show.onclick = async () => {
      if (field.readOnly) return hide();
      error.hidden = true;
      const current = ++version;
      show.disabled = true;
      try {
        const response = await request('reveal', {name});
        if (current !== version || document.hidden || !field.isConnected) return;
        if (!response.value) throw new Error('Ключ пуст. Обновите страницу.');
        field.readOnly = true;
        field.value = response.value;
        entry.hidden = false;
        toggle.hidden = true;
        show.textContent = 'Скрыть';
        expose();
      } catch (e) {
        error.textContent = e.message;
        error.hidden = false;
      } finally {
        show.disabled = false;
      }
    };
    toggle.onclick = () => {
      if (field.type === 'text') return hide();
      expose();
      toggle.textContent = 'Скрыть ввод';
    };
    replace.onclick = () => {
      hide();
      error.hidden = true;
      if (replacements.has(name)) {
        field.value = '';
        entry.hidden = true;
        replacements.delete(name);
        replace.textContent = exists ? 'Заменить' : 'Добавить';
        show.hidden = remove.hidden = !exists;
      } else {
        replacements.set(name, field);
        entry.hidden = toggle.hidden = false;
        show.hidden = remove.hidden = true;
        replace.textContent = 'Отмена';
        field.focus();
      }
      updateDraft();
    };
    remove.onclick = () => {
      hide();
      if (removals.has(name)) removals.delete(name);
      else removals.add(name);
      const deleting = removals.has(name);
      show.hidden = replace.hidden = deleting;
      badge.textContent = deleting ? 'Будет удалён при сохранении' : 'Есть ключ';
      remove.textContent = deleting ? 'Вернуть' : 'Удалить';
      updateDraft();
    };
  }
}

const controls = new Map(Array.from(document.querySelectorAll('#editor [name]'), el => [el.name, el]));
function value(el) {
  return el.type === 'checkbox' ? String(el.checked) : el.value.trim();
}
function changes() {
  const patch = {};
  for (const [name, el] of controls) {
    if (!el.disabled && value(el) !== config.values[name]) patch[name] = value(el);
  }
  for (const name of removals) patch[name] = '';
  for (const [name, input] of replacements) {
    if (input.value.trim()) patch[name] = input.value.trim();
  }
  return patch;
}
function dirty() {
  return config && Object.keys(changes()).length > 0;
}
const formats = {
  portrait: {sizes:['720:1280', '1080:1920'], hint:'Для смартфонов, Reels, TikTok и Shorts.'},
  landscape: {sizes:['1280:720', '1920:1080'], hint:'Для YouTube, мониторов и телевизоров.'},
  square: {sizes:['720:720', '1080:1080'], hint:'Для квадратных публикаций в ленте.'}
};
const orientation = $('orientation');
const exportSize = $('export-size');
function fillSizes(index) {
  const format = formats[orientation.value];
  exportSize.replaceChildren(...format.sizes.map((size, i) => {
    const quality = ['square', 'custom'].includes(orientation.value) ? '' : (i ? ' · Full HD' : ' · HD');
    return new Option(size.replace(':', ' × ') + quality, size);
  }));
  exportSize.selectedIndex = index;
  $('platforms').textContent = format.hint;
}
function loadFormat(size, disabled) {
  delete formats.custom;
  const key = Object.keys(formats).find(k => formats[k].sizes.includes(size));
  orientation.querySelector('[value="custom"]')?.remove();
  if (!key) {
    formats.custom = {sizes:[size], hint:'Размер из настроек .env'};
    orientation.add(new Option('Свой формат', 'custom'));
  }
  orientation.value = key || 'custom';
  orientation.disabled = disabled;
  fillSizes(formats[orientation.value].sizes.indexOf(size));
}
orientation.addEventListener('input', () => {
  fillSizes(Math.min(exportSize.selectedIndex, formats[orientation.value].sizes.length - 1));
});
function previewCost() {
  if (!config) return;
  const draft = {};
  for (const [name, el] of controls) {
    const key = name.slice(3).toLowerCase();
    draft[key] = el.type === 'checkbox' ? el.checked : el.type === 'number' ? el.valueAsNumber : el.value;
  }
  videoForecast.render($('forecast-count').valueAsNumber, draft,
    Math.max(0, Math.floor($('forecast-speech').valueAsNumber || 0)));
}
videoForecast.init(previewCost);
function updateDraft() {
  if (!config) return;
  const read = name => value(controls.get('CC_' + name));
  $('video').hidden = read('ENABLE_VIDEO') !== 'true';
  $('video-summary').textContent = orientation.selectedOptions[0].textContent
    + ' · ' + exportSize.value.replace(':', ' × ') + ' · MP4';
  const length = Number(read('VIDEO_CLIP_SECONDS'));
  const capacity = Math.min(Number(read('MAX_SCENES')), Math.floor(Number(read('MAX_VIDEO_SECONDS')) / length));
  $('capacity').textContent = capacity > 0 && length > 0
    ? 'Планов в эпизоде при включённом видео — до ' + capacity + '. Ручных дублей — до ' + Math.floor(Number(read('MAX_MANUAL_VIDEO_SECONDS')) / length) + '.'
    : 'При включённом видео бюджета должно хватить хотя бы на один клип.';
  const count = Object.keys(changes()).length;
  previewCost();
  $('actions').hidden = !count;
  $('changes').textContent = 'Несохранённых изменений — ' + count;
  message('save-error', '');
}
function drawSettings(data) {
  config = data;
  loadFormat(data.values.CC_VIDEO_RATIO, data.overridden.includes('CC_VIDEO_RATIO'));
  const live = data.active.mode === 'live';
  $('mode').textContent = live ? 'LIVE · платные API' : 'MOCK · без оплаты';
  $('mode').classList.toggle('live', live);
  message('pending', data.pending
    ? 'Настройки сохранены в .env. Чтобы применить их, дождитесь завершения задач, запустите stop.cmd, затем start.cmd и обновите вкладки.' : '');
  for (const [name, el] of controls) {
    el.disabled = data.overridden.includes(name);
    if (el.type === 'checkbox') el.checked = data.values[name] === 'true';
    else el.value = data.values[name];
  }
  message('overrides', data.overridden.length
    ? 'Заданы в системе и доступны только для чтения — ' + data.overridden.join(', ') : '');
  $('missing').textContent = data.missing.length
    ? 'Для LIVE с сохранёнными настройками не хватает ' + data.missing.join(', ') + '.'
    : 'Все обязательные параметры для LIVE заполнены.';
  drawProviders();
  updateDraft();
}
$('editor').addEventListener('input', updateDraft);
$('reset').onclick = () => drawSettings(config);
$('save').onclick = async () => {
  if (saving || !dirty()) return;
  const patch = changes();
  for (const [name, el] of controls) {
    if (name in patch && !el.checkValidity()) {
      message('save-error', 'Проверьте ' + name + '. ' + el.validationMessage);
      return;
    }
  }
  if (patch.CC_MODE === 'live' && !confirm('Включить платные API при следующем запуске студии?')) return;
  if (removals.size && !confirm('Удалить из .env следующие ключи?\n' + [...removals].join('\n'))) return;
  saving = true;
  $('editor').inert = true;
  $('save').disabled = $('reset').disabled = true;
  conceal();
  try {
    const result = await request('settings', {revision:config.revision, changes:patch});
    drawSettings(result);
    if (!result.pending) message('pending', 'Настройки сохранены в .env.');
    $('pending').scrollIntoView({block:'center'});
  } catch (e) {
    message('save-error', e.message);
  } finally {
    saving = false;
    $('editor').inert = false;
    $('save').disabled = $('reset').disabled = false;
  }
};
function navigate() {
  conceal();
  const tabs = ['usage','keys','models','limits'];
  const current = tabs.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'usage';
  $('preview-cost').hidden = !['models','limits'].includes(current);
  for (const id of tabs) {
    $(id).hidden = id !== current;
    const a = document.querySelector('nav a[href="#' + id + '"]');
    if (id === current) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  $('editor').hidden = current === 'usage' || !config;
  if (current === 'usage') loadUsage();
  window.scrollTo(0,0);
}
window.addEventListener('hashchange', navigate);
window.addEventListener('beforeunload', event => {
  if (dirty()) {
    event.preventDefault();
    event.returnValue = true;
  }
});
window.addEventListener('pagehide', conceal);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) conceal();
  else if (!$('usage').hidden) loadUsage();
});
setInterval(() => {
  if (!document.hidden && !$('usage').hidden && !$('refresh').disabled) loadUsage();
}, 30000);
request('settings').then(data => {
  drawSettings(data);
  $('editor').hidden = !$('usage').hidden;
}).catch(e => {
  $('mode').textContent = 'Настройки недоступны';
  message('load-error', e.message);
});
navigate();
