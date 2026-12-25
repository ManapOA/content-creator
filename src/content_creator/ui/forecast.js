'use strict';
// Recalculate locally. Never send the story, credentials or draft settings.
const videoForecast = (() => {
  let box;
  const fmt = new Intl.NumberFormat('ru-RU', {maximumFractionDigits:2});
  const tenge = n => fmt.format(n) + ' ₸';
  let data;
  function init(refresh) {
    box = document.getElementById('forecast');
    box.innerHTML = `<details class="cost">
      <summary><span>Бюджет сезона <small></small></span><strong></strong></summary>
      <div class="cost-body">
        <p class="breakdown"></p>
        <dl></dl>
        <p class="comparison"></p>
        <p class="hint">Озвучка до планирования оценена по длине исходника. Сценарий, перевод, изображения и проверка кадров оплачиваются отдельно.</p>
      </div></details><p class="cost-status" role="status"></p><p class="balance"></p>`;
    async function load() {
      try {
        const response = await fetch('/admin/api/forecast', {headers:{'X-Studio-Admin':'1'}, cache:'no-store'});
        if (!response.ok) throw new Error();
        data = await response.json();
      } catch {
        data = null;
      }
      refresh();
    }
    load();
    document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
    setInterval(() => { if (!document.hidden) load(); }, 30000);
  }
  function render(count, draft, characters = 0) {
    const get = selector => box.querySelector(selector);
    const s = draft || data?.settings;
    const details = get('details');
    const balance = get('.balance');
    details.hidden = true;
    get('.cost-status').textContent = '';
    balance.classList.remove('warning');
    if (!data) {
      balance.textContent = 'Прогноз недоступен. Проверьте подключение к локальной студии.';
      return;
    }
    if (!s.enable_video) {
      balance.textContent = 'Видео отключено. Генерация клипов — 0 ₸.';
      return;
    }
    const length = s.video_clip_seconds;
    const fx = s.usd_kzt;
    const limit = s.monthly_budget_kzt;
    const rate = data.rates[s.fal_resolution];
    if (!Number.isInteger(count) || count < 1 || count > 12) {
      balance.textContent = 'Для расчёта выберите от 1 до 12 серий.';
      return;
    }
    if (!(fx > 0 && limit >= 0 && rate && length > 0 && length <= 15 && s.max_scenes >= 1) ||
        ![length,s.max_scenes,s.max_qc_retries,s.max_video_seconds,s.max_manual_video_seconds]
          .every(n => Number.isSafeInteger(n) && n >= 0)) {
      balance.textContent = 'Для расчёта проверьте курс, длительность и лимиты.';
      return;
    }
    const slots = Math.floor(s.max_video_seconds / length);
    const shots = Math.min(slots, s.max_scenes);
    if (!shots) {
      balance.classList.add('warning');
      balance.textContent = 'Лимита не хватит на один клип. Увеличьте бюджет видео до ' + length + ' с на серию.';
      return;
    }
    const seconds = shots * length * count;
    const video = seconds * rate;
    const speech = s.enable_audio ? characters * data.speech / 1000 : 0;
    const base = video + speech;
    const retries = Math.min(slots - shots, shots * s.max_qc_retries) * count;
    const manual = Math.floor(s.max_manual_video_seconds / length) * count;
    const reserve = base + (retries + manual) * length * rate;
    const price = usd => tenge(usd * fx) + ' · $' + fmt.format(usd);
    details.hidden = false;
    get('small').textContent = s.fal_resolution + ' · ' + seconds + ' с';
    get('strong').textContent = '≈ ' + price(base);
    get('.cost-status').textContent = (s.mode === 'mock' ? 'MOCK — 0 ₸. ' : '') +
      'LIVE без повторов' + (reserve > base ? ' · Со всеми дублями ' + tenge(reserve * fx) : '');
    get('.breakdown').textContent = count + ' сер. × ' + shots + ' пл. × ' + length +
      ' с × $' + fmt.format(rate) + '/с. Курс 1 $ = ' + tenge(fx) + '.';
    const list = get('dl');
    list.replaceChildren();
    function row(name, cost) {
      const label = document.createElement('dt');
      const value = document.createElement('dd');
      label.textContent = name;
      value.textContent = price(cost);
      list.append(label, value);
    }
    row('Видео · одна серия', video / count);
    row('Видео · весь сезон', video);
    if (s.enable_audio) row('Речь · ' + fmt.format(characters) + ' симв.', speech);
    row('Сезон без дублей', base);
    row('Автоповторы · ' + retries, retries * length * rate);
    row('Ручные дубли · ' + manual, manual * length * rate);
    row('Сезон со всеми дублями', reserve);
    get('.comparison').textContent = 'Без повторов при другом качестве: ' +
      Object.entries(data.rates).filter(([res]) => res !== s.fal_resolution)
        .map(([res, r]) => res + ' — ' + tenge((seconds * r + speech) * fx)).join(' · ');
    const left = limit - data.spent * fx;
    let text = 'Месячный лимит не задан.';
    if (limit) {
      text = 'Остаток на месяц — ' + tenge(Math.max(0,left)) + '. ';
      if (left <= 0) text += 'Лимит исчерпан.';
      else if (base * fx > left + 1e-7) text += 'Сверх остатка без дублей — ' + tenge(base * fx - left) + '.';
      else if (reserve * fx > left + 1e-7) text += 'На все дубли не хватит ' + tenge(reserve * fx - left) + '.';
      else text += 'Без дублей останется ' + tenge(Math.max(0,left - base * fx)) + '.';
    }
    if (data.unpriced) text += ' Запросов без известной цены: ' + data.unpriced + '.';
    balance.textContent = text;
    balance.classList.toggle('warning', !!limit && reserve * fx > left + 1e-7 || !!data.unpriced);
  }
  return {init, render};
})();
