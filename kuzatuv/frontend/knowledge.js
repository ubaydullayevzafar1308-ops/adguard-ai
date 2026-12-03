/* База знаний: документы из любых источников и списки проверенных организаций. Подключается после index.html. */
(() => {
const KB = { groups: [], docs: [] };
const dt = s => s ? new Date(s).toLocaleDateString('ru-RU') : '';
const words = (n, a, b, c) => n % 10 === 1 && n % 100 !== 11 ? a : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? b : c;
const note = (cls, html) => `<div class="note ${cls}" style="margin-top:12px">${html}</div>`;
const head = t => `<div class="panel-h"><h2>${t}</h2><div class="sp"></div><button class="btn btn-sm" type="button" onclick="closeModal()">Закрыть</button></div>`;
const field = (label, html, hint = '') => `<label class="lb" style="display:block;margin-top:12px">${label}${html}</label>${hint ? `<div class="small mut" style="margin-top:4px">${hint}</div>` : ''}`;

VIEWS.laws = async function(v, alive){
  v.innerHTML = `
  <div class="ph"><div><h1>База знаний</h1><p>Законы, разъяснения и списки проверенных организаций, по которым система оценивает рекламу.</p></div><div class="sp"></div>
    <button class="btn btn-pri" id="kb-upload">Загрузить документ</button></div>
  <div id="kb-msg" role="status"></div>
  <div class="panel"><div class="panel-h"><h2>Проверенные организации</h2><div class="sp"></div><button class="btn btn-sm" id="kb-group">Создать список</button></div>
    <div class="panel-b"><p class="small mut" style="margin:0 0 6px">Если в посте рекламируют тему из списка, а организации в нём нет, пост получает +60 баллов и попадает к инспектору.</p>
      <div id="kb-groups">${loadingHTML()}</div></div></div>
  <div class="panel" style="margin-top:16px"><div class="panel-h"><h2>Документы</h2><div class="sp"></div>
    <form id="kb-q"><input class="f" name="q" type="search" placeholder="Поиск по тексту" aria-label="Поиск по документам" style="width:240px"></form></div>
    <div class="panel-b" id="kb-docs">${loadingHTML()}</div></div>`;
  $('#kb-upload').onclick = uploadForm;
  $('#kb-group').onclick = () => groupForm();
  $('#kb-q').onsubmit = e => { e.preventDefault(); search(e.target.q.value.trim()); };
  await Promise.all([loadGroups(), loadDocs()]);
};

/* ---------- проверенные организации ---------- */
async function loadGroups(){
  const box = $('#kb-groups'); if(!box) return;
  try { KB.groups = arr(await api('/v1/org-groups')); }
  catch(e){ if(e.kind === 'notoken') throw e; box.innerHTML = errorHTML(e, 'списки'); return; }
  box.innerHTML = KB.groups.map(g => `<details style="border-top:1px solid var(--line2);padding:10px 0"><summary style="cursor:pointer"><b>${esc(g.title)}</b>
      <span class="mut small">${g.members.length} ${words(g.members.length, 'организация', 'организации', 'организаций')}</span>
      ${g.applied ? '<span class="st g"><i></i>действует</span>' : '<span class="st y"><i></i>ещё не применён</span>'}</summary>
    <div class="orgs">${g.members.map((m, i) => `<button type="button" data-org="${+g.id}:${i}"><b>${esc(m.name.split('/')[0].trim())}</b><span>${esc(m.city || 'Город не указан')}</span></button>`).join('')}</div>
    <p class="small mut" style="margin:0 0 10px">Слова темы: ${g.topics.map(esc).join(', ')}. Обновлён ${dt(g.updated_at)}.${safeUrl(g.source) ? ` <a href="${esc(g.source)}" target="_blank" rel="noopener noreferrer">Источник</a>` : g.source ? ' Источник: ' + esc(g.source) : ''}</p>
    <button class="btn btn-sm" data-edit="${+g.id}">Изменить</button> <button class="btn btn-sm btn-danger" data-del="${+g.id}">Удалить</button>
    ${g.applied ? '' : ' <button class="btn btn-sm btn-pri" data-apply>Применить</button>'}</details>`).join('') || emptyHTML('Списков пока нет', 'Создайте первый список проверенных организаций.');
  box.querySelectorAll('[data-org]').forEach(b => b.onclick = () => { const [gid, i] = b.dataset.org.split(':'), g = KB.groups.find(x => x.id === +gid); orgCard(g, g.members[+i]); });
  box.querySelectorAll('[data-edit]').forEach(b => b.onclick = () => groupForm(KB.groups.find(g => g.id === +b.dataset.edit)));
  box.querySelectorAll('[data-del]').forEach(b => b.onclick = () => removeGroup(KB.groups.find(g => g.id === +b.dataset.del)));
  box.querySelectorAll('[data-apply]').forEach(b => b.onclick = () => publish('Список применён.'));
}
/* карточка организации: всё, что о ней известно из официальных источников */
const tel = p => { const d = String(p).replace(/\D/g, ''); return d.length === 12 ? `+${d.slice(0, 3)} ${d.slice(3, 5)} ${d.slice(5, 8)}-${d.slice(8, 10)}-${d.slice(10)}` : p; };
const since = v => { const m = /^(\d{4})-(\d{2})/.exec(v || ''); return m ? new Date(+m[1], +m[2] - 1, 1).toLocaleDateString('ru-RU', { month: 'long', year: 'numeric' }).replace(/\s?г\.$/, '') : v; };
function orgCard(g, m){
  const [name, ...other] = m.name.split('/').map(x => x.trim()), none = '<span class="mut">нет данных</span>';
  const rows = [['ИНН', m.inn ? `<b>${esc(m.inn)}</b>` : none],
    ['Телефоны', (m.contacts || []).map(p => `<a href="tel:+${esc(String(p).replace(/\D/g, ''))}">${esc(tel(p))}</a>`).join('<br>') || none],
    ['Город', esc(m.city || '') || none], ['Адрес', esc(m.address || '') || none], ['Лицензия с', esc(since(m.licensed) || '') || none],
    ['Telegram', (m.channels || []).map(c => `<a href="https://t.me/${esc(c)}" target="_blank" rel="noopener noreferrer">@${esc(c)}</a>`).join('<br>') || none],
    ...(other.length ? [['Другие названия', esc(other.join(', '))]] : []), ...(m.note ? [['Примечание', esc(m.note)]] : [])];
  modal(`${head(esc(name))}<div class="panel-b"><div class="kv" style="font-size:15px;gap:12px 16px">${rows.map(([k, v]) => `<div>${k}</div><div>${v}</div>`).join('')}</div>
    ${safeUrl(g.source) ? `<p class="small" style="margin:18px 0 0"><a href="${esc(g.source)}" target="_blank" rel="noopener noreferrer">Открыть официальный реестр</a></p>` : ''}</div>`);
}
/* список влияет на баллы после публикации набора правил, её делает администратор */
async function publish(done){
  let html;
  try { await api('/v1/rule-sets/publish', { method: 'POST', body: { comment: 'Списки проверенных организаций' } }); html = note('ok', `<b>${esc(done)}</b> Уже собранные посты пересчитываются.`); }
  catch(e){ html = e.status === 403 ? note('', `<b>Сохранено.</b> На баллы изменения повлияют, когда администратор нажмёт «Применить».`) : note('bad', esc(e.message)); }
  if($('#kb-msg')) $('#kb-msg').innerHTML = html + '<div style="height:14px"></div>';
  await loadGroups();
}
const COLS = ['name', 'city', 'address', 'licensed', 'note'];
const line = m => COLS.map(c => m[c] || '').join('; ').replace(/(; )+$/, '');
function groupForm(g){
  modal(`${head(g ? 'Изменить список' : 'Новый список организаций')}<form class="panel-b" id="kb-gf">
    ${field('Название', `<input class="f" name="title" required style="width:100%" placeholder="Лицензия на микрозаймы" value="${esc(g ? g.title : '')}">`)}
    ${field('Слова темы через запятую', `<input class="f" name="topics" required style="width:100%" placeholder="mikroqarz, микрозайм" value="${esc(g ? g.topics.join(', ') : '')}">`, 'По ним система узнаёт рекламу этой темы.')}
    ${field('Организации: по одной в строке', `<textarea class="f" name="members" required rows="9" style="width:100%;height:auto;padding:8px 10px">${esc(g ? g.members.map(line).join('\n') : '')}</textarea>`, 'Через точку с запятой: название; город; адрес; дата лицензии; примечание. Обязательно только название. Другое написание — через косую черту: Namuna Travel / Namuna Tour')}
    ${field('Источник', `<input class="f" name="source" style="width:100%" placeholder="Ссылка или название документа" value="${esc(g && g.source || '')}">`)}
    <div id="kb-ge"></div><button class="btn btn-pri" type="submit" style="margin-top:14px">Сохранить</button></form>`);
  $('#kb-gf').onsubmit = async e => {
    e.preventDefault();
    const f = e.target, body = {
      title: f.title.value.trim(), source: f.source.value.trim() || null,
      topics: f.topics.value.split(',').map(x => x.trim()).filter(Boolean),
      members: f.members.value.split('\n').map(l => l.split(';').map(x => x.trim())).filter(p => p[0]).map(p => { const old = g && g.members.find(m => m.name === p[0]) || {};  // телефоны и каналы в форме не видны, сохраняем
        return { ...Object.fromEntries(COLS.map((c, i) => [c, p[i] || null])), phones: old.phones || [], contacts: old.contacts || [], inn: old.inn || null, channels: old.channels || [] }; }) };
    try { await api('/v1/org-groups' + (g ? '/' + g.id : ''), { method: g ? 'PUT' : 'POST', body }); closeModal(); await publish('Список сохранён и применён.'); }
    catch(err){ $('#kb-ge').innerHTML = note('bad', esc(err.message)); }
  };
}
async function removeGroup(g){
  if(!confirm(`Удалить список «${g.title}»? Организации из него больше не будут проверяться.`)) return;
  try { await api('/v1/org-groups/' + g.id, { method: 'DELETE' }); await publish('Список удалён.'); } catch(e){ toast(e.message); }
}

/* ---------- документы ---------- */
async function loadDocs(){
  const box = $('#kb-docs'); if(!box) return;
  try { KB.docs = arr(await api('/v1/documents')); }
  catch(e){ if(e.kind === 'notoken') throw e; box.innerHTML = errorHTML(e, 'документы'); return; }
  box.innerHTML = KB.docs.map((d, i) => `<details data-doc="${i}" style="border-top:1px solid var(--line2);padding:10px 0"><summary style="cursor:pointer"><b>${esc(d.title)}</b>
      <span class="mut small">фрагментов: ${d.items} · ${dt(d.updated_at)}</span></summary><div class="kb-body">${loadingHTML()}</div></details>`).join('') || emptyHTML('Документов пока нет', 'Загрузите первый документ.');
  box.querySelectorAll('[data-doc]').forEach(el => el.addEventListener('toggle', async () => {
    const d = KB.docs[+el.dataset.doc], body = el.querySelector('.kb-body');
    if(!el.open || body.dataset.ready) return;
    try { const rows = arr(await api('/v1/legal-texts?limit=500&law=' + encodeURIComponent(d.title))); body.dataset.ready = 1;
      body.innerHTML = (safeUrl(d.url) ? `<p class="small"><a href="${esc(d.url)}" target="_blank" rel="noopener noreferrer">Открыть источник</a></p>` : '') + rows.map(x => row(x, esc(x.text))).join(''); }
    catch(e){ body.innerHTML = errorHTML(e, 'текст'); }
  }));
}
const row = (x, html) => `<details style="padding:5px 0 5px 14px"><summary style="cursor:pointer">${esc(x.article)}${x.part ? ` <span class="mut small">${esc(x.part)}</span>` : ''}</summary><div style="white-space:pre-line;margin:6px 0 8px;font-size:13px">${html}</div></details>`;
async function search(q){
  if(!q) return loadDocs();
  const box = $('#kb-docs');
  try { const hits = arr(await api('/v1/legal-texts/search?limit=50&q=' + encodeURIComponent(q)));
    // сервер выделяет совпадения тегом <b> поверх текста документа: экранируем всё и возвращаем только выделение
    box.innerHTML = hits.map(x => `<div class="mut small" style="margin-top:10px">${esc(x.law)}</div>` + row(x, esc(x.headline).replace(/&lt;(\/?)b&gt;/g, '<$1b>')).replace('<details', '<details open')).join('') || emptyHTML('Ничего не найдено', 'Попробуйте другие слова.'); }
  catch(e){ box.innerHTML = errorHTML(e, 'результаты'); }
}
function uploadForm(){
  modal(`${head('Загрузить документ')}<form class="panel-b" id="kb-uf">
    ${field('PDF-файл', '<input class="f" type="file" name="file" accept="application/pdf,.pdf" required style="width:100%;padding:4px 8px">', 'Закон, постановление, разъяснение или письмо. Скан без текста не подойдёт.')}
    ${field('Название', '<input class="f" name="law" style="width:100%" placeholder="Если пусто, возьмём из файла">')}
    ${field('Ссылка на источник', '<input class="f" name="url" style="width:100%" placeholder="Необязательно">')}
    <div id="kb-ue"></div><button class="btn btn-pri" type="submit" style="margin-top:14px">Загрузить</button></form>`);
  $('#kb-uf').onsubmit = async e => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector('[type=submit]'), fd = new FormData(f);
    ['law', 'url'].forEach(k => { if(!String(fd.get(k) || '').trim()) fd.delete(k); });
    btn.disabled = true; btn.textContent = 'Читаем документ…';
    try {
      const r = await api('/v1/legal-texts/import', { method: 'POST', body: fd }), old = arr(r.quotes_to_check);
      closeModal();
      $('#kb-msg').innerHTML = note('ok', `<b>${esc(r.message)}</b><br>Новых: ${r.added}, изменилось: ${r.changed}, без изменений: ${r.unchanged}.${old.length ? `<br><b>Проверьте цитаты в правилах</b>, их текста нет в этой редакции: ${old.map(x => esc(x.article)).join('; ')}.` : ''}`) + '<div style="height:14px"></div>';
      await loadDocs();
    } catch(err){ $('#kb-ue').innerHTML = note('bad', esc(err.message)); btn.disabled = false; btn.textContent = 'Загрузить'; }
  };
}
if(route === 'laws') render();
})();
