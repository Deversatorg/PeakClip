export function initTraining() {
/* Quick review uses the full cached file: expanding never starts a new download job. */
function bindTrainingPreview(video, controls, window) {
  let quick = true;
  let start = Number(window.start);
  let end = Number(window.end);
  const buttons = [...controls.querySelectorAll('[data-preview]')];
  const status = controls.querySelector('[data-preview-status]');

  function updateControls() {
    buttons.forEach(button => {
      button.setAttribute('aria-pressed', String((button.dataset.preview === 'quick') === quick));
    });
    status.textContent = quick
      ? `Короткий просмотр · ${Math.round((end - start) * 10) / 10} с. Нужен контекст? Открой полную версию.`
      : 'Полная версия · с начала момента. Оценивай событие, а не качество обрезки.';
  }

  function onMetadata() {
    if (!Number.isFinite(video.duration) || video.duration <= 0) return;
    end = Math.min(Number(window.end), video.duration);
    start = Math.max(0, Math.min(Number(window.start), end - Math.min(12, end)));
    video.currentTime = quick ? start : 0;
    updateControls();
  }

  function enforceWindow() {
    if (!quick || video.readyState < 1) return;
    if (video.currentTime < start) video.currentTime = start;
    if (video.currentTime >= end) {
      video.pause();
      if (video.currentTime > end) video.currentTime = end;
    }
  }

  video.addEventListener('loadedmetadata', onMetadata);
  video.addEventListener('timeupdate', enforceWindow);
  video.addEventListener('seeking', enforceWindow);
  video.addEventListener('play', () => {
    if (quick && (video.currentTime < start || video.currentTime >= end - 0.05)) {
      video.currentTime = start;
    }
  });
  video.addEventListener('error', () => {
    status.textContent = 'Видео не загрузилось. Не оценивай момент по отсутствующему превью.';
  });
  buttons.forEach(button => button.addEventListener('click', () => {
    quick = button.dataset.preview === 'quick';
    video.pause();
    if (video.readyState >= 1) video.currentTime = quick ? start : 0;
    updateControls();
    const playback = video.play();
    if (playback?.catch) playback.catch(() => {
      status.textContent = 'Нажми воспроизведение в плеере, чтобы начать просмотр.';
    });
  }));
  updateControls();
  if (video.readyState >= 1) onMetadata();
}



/* Shared shape with graded review. Invalid has no numeric relevance. */
function emptyTrainingRating() {
  return {relevance: null, review_status: 'graded', moment_types: [], issue_tags: [],
    known_viral: false, external_url: '', start_delta: 0, end_delta: 0, note: ''};
}

function trainingRatingValue(rating) {
  if (rating.review_status === 'invalid') return 'invalid';
  return Number.isInteger(rating.relevance) && rating.relevance >= 0 && rating.relevance <= 3
    ? String(rating.relevance) : '';
}

function setTrainingRating(rating, value) {
  if (!['0', '1', '2', '3', 'invalid'].includes(value)) throw new Error('Нужна оценка 0–3 или Invalid');
  rating.review_status = value === 'invalid' ? 'invalid' : 'graded';
  rating.relevance = value === 'invalid' ? null : Number(value);
  // Keep editorial issue tags, but clear a technical diagnosis when explicitly regraded.
  rating.issue_tags = (rating.issue_tags || []).filter(tag => !['technical_error', 'no_audio'].includes(tag));
  if (value === 'invalid') rating.issue_tags.push('technical_error');
}

function serializeTrainingRating(candidateId, rating) {
  if (!trainingRatingValue(rating)) throw new Error('Оцени каждый момент');
  // Never send DB metadata, legacy verdicts, source, schema, or weights back as user input.
  return {candidate_id: candidateId, relevance: rating.relevance, review_status: rating.review_status,
    moment_types: rating.moment_types || [], issue_tags: rating.issue_tags || [],
    known_viral: !!rating.known_viral, external_url: rating.external_url || '',
    start_delta: rating.start_delta || 0, end_delta: rating.end_delta || 0, note: rating.note || ''};
}





const $ = id => document.getElementById(id);
const states = new Map();
const renderedRuns = new Set();
let jobId = null;
let poller = null;
let activeCard = null;

function esc(value){return String(value ?? '').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));}
function show(id){$(id).classList.remove('hidden');}function hide(id){$(id).classList.add('hidden');}
function setStats(stats={}){$('statLabels').textContent=stats.labels||0;$('statVods').textContent=stats.vods||0;$('statInvalid').textContent=stats.invalid||0;}
function keyFor(runId,cid){return `${runId}:${cid}`;}
function stateFor(runId,cid){const key=keyFor(runId,cid);if(!states.has(key))states.set(key,emptyTrainingRating());return states.get(key);}

async function loadStats(){try{setStats(await (await fetch('/api/training/stats')).json());}catch(_error){}}

function parseUrls(){return [...new Set($('vodUrls').value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean))];}

function updateSelectionMode(){
  const mode=$('selectionMode').value;const fast=mode==='active12';
  $('previewCount').disabled=fast;$('previewCount').value=fast?'12':'10';
  $('candidateCount').value=fast?'40':'20';
  $('selectionHelp').textContent=fast
    ?'3 лидера чата · 2 лидера модели · 3 расхождения · 2 около границы top-10 · 1 необычный · 1 случайный из нижней половины. Без повторов. Порядок перемешан, оценки алгоритмов скрыты. При маленьком пуле или недоступной модели часть квот заменяется.'
    :mode==='informative'?'Прежний отбор: сильные кандидаты, расхождения алгоритмов и пограничные примеры. Сразу показывается полное превью.'
    :'Обычный отбор лучших моментов по рейтингу чата. Сразу показывается полное превью.';
}

async function startTraining(){
  const urls=parseUrls();hide('formError');
  if(!urls.length){$('formError').textContent='Добавь хотя бы одну Twitch VOD-ссылку.';show('formError');$('vodUrls').focus();return;}
  if(urls.length>10){$('formError').textContent='За один запуск можно добавить не больше 10 VOD.';show('formError');return;}
  $('startBtn').disabled=true;$('startBtn').textContent='Запускаю…';$('vodResults').innerHTML='';renderedRuns.clear();states.clear();activeCard=null;
  const response=await fetch('/api/training/jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({urls,preview_count:+$('previewCount').value,candidate_count:+$('candidateCount').value,max_duration:+$('maxDuration').value,refine:$('refine').checked,signal_mode:$('signalMode').value,selection_mode:$('selectionMode').value})});
  const body=await response.json();
  if(!response.ok){$('formError').textContent=body.detail||'Не удалось начать подготовку.';show('formError');$('startBtn').disabled=false;$('startBtn').textContent='Подготовить превью';return;}
  jobId=body.job_id;sessionStorage.setItem('peakclipTrainingJob',jobId);
  show('statusPanel');poller=setInterval(pollTraining,1000);await pollTraining();
}

function updateStatus(data){
  const p=data.progress||{};const total=Math.max(1,data.total||1);const current=Math.max(1,data.current_index||1);
  const overall=data.status==='done'?100:Math.min(99,Math.round(((current-1)+(p.percent||0)/100)/total*100));
  $('statusPercent').textContent=`${overall}%`;$('statusBar').style.width=`${overall}%`;
  $('statusTitle').textContent=data.status==='done'?'Превью готовы':`Обрабатываю стрим ${current} из ${total}`;
  const cutting=p.cutting||{};
  $('statusText').innerHTML=`<strong>${esc(p.label||'Подготовка')}</strong>${cutting.total?` · превью ${cutting.current||0} из ${cutting.total}`:''}`;
  $('log').textContent=data.log||'';$('log').scrollTop=$('log').scrollHeight;
}

async function pollTraining(){
  let response,data;
  try{response=await fetch(`/api/training/jobs/${jobId}`);data=await response.json();}
  catch(_error){$('formError').textContent='Сервер временно недоступен. Повторю проверку автоматически.';show('formError');return;}
  if(!response.ok){clearInterval(poller);sessionStorage.removeItem('peakclipTrainingJob');$('startBtn').disabled=false;$('startBtn').textContent='Подготовить превью';$('formError').textContent=data.detail||'Не удалось получить статус.';show('formError');return;}
  hide('formError');
  updateStatus(data);setStats(data.dataset);
  (data.vods||[]).forEach(renderVod);
  if(data.status==='done'||data.status==='error'){
    clearInterval(poller);$('startBtn').disabled=false;$('startBtn').textContent='Подготовить ещё превью';
    if(data.error){$('formError').textContent=data.error;show('formError');}
  }
}

function renderVod(vod){
  const identity=vod.run_id||`error-${vod.vod_id}`;if(renderedRuns.has(identity))return;renderedRuns.add(identity);
  if(vod.status==='error'){$('vodResults').insertAdjacentHTML('beforeend',`<section class="vod-section"><div class="empty"><b>${esc(vod.title)}</b><br>${esc(vod.error||'Не удалось подготовить VOD')}</div></section>`);return;}
  const clips=vod.clips||[];
  if(!clips.length){$('vodResults').insertAdjacentHTML('beforeend',`<section class="vod-section"><div class="empty"><b>${esc(vod.title)}</b><br>Алгоритм не нашёл моментов, пригодных для превью.</div></section>`);return;}
  (vod.labels||[]).forEach(label=>Object.assign(stateFor(vod.run_id,label.candidate_id),label));
  const section=document.createElement('section');section.className='vod-section';section.id=`run-${vod.run_id}`;
  const context=vod.context?.twitch||{};const contextText=context.status==='disabled'?'контекст выключен':`${context.effective_mode||'early'} · Twitch ${context.complete?'полный':'частичный'}`;
  const selection=vod.selection||{};const selectionText=selection.mode==='active12'?`быстрый режим · ${clips.length} из ${selection.pool_count||clips.length}`:selection.mode==='informative'?`информативный отбор ${clips.length} из ${selection.pool_count||clips.length}`:`обычный top-${clips.length}`;
  section.innerHTML=`<div class="vod-head"><div><span class="vod-kicker">VOD ${esc(vod.vod_id)} · ${esc(selectionText)} · ${esc(contextText)}</span><h2>${esc(vod.title)}</h2></div><div class="vod-progress"><b id="count-${vod.run_id}">0 из ${clips.length}</b><span>моментов оценено · клавиши 0 / 1 / 2 / 3 · I — Invalid</span></div></div><div class="clip-grid">${clips.map((clip,index)=>clipCard(vod,clip,index)).join('')}</div><div class="save-row"><p id="saveText-${vod.run_id}" role="status">Оцени каждый момент по шкале 0–3. Invalid — только для технически испорченного материала.</p><button class="btn" id="save-${vod.run_id}" disabled>Сохранить разметку VOD</button></div>`;
  $('vodResults').appendChild(section);bindVod(vod);
  if(vod.legacy_labels_present&&!vod.labels_submitted){
    const notice=document.createElement('p');notice.className='notice';
    notice.textContent='У этого VOD есть старые бинарные оценки. Они сохранены, но не подставлены в новую шкалу: оцени моменты заново, чтобы уточнить их.';
    section.querySelector('.vod-head').after(notice);
  }
  if(selection.mode==='active12'&&(!selection.model_available||Object.keys(selection.unfilled_quotas||{}).length||clips.length<12)){
    const warning=document.createElement('p');warning.className='notice';
    warning.textContent=!selection.model_available?'Модель недоступна: её квоты заменены разнообразными примерами. Это не выбор модели.':`Не все квоты удалось заполнить: доступны ${clips.length} уникальных превью. Состав выборки может отличаться от 3 / 2 / 3 / 2 / 1 / 1.`;
    section.querySelector('.vod-head').after(warning);
  }
}

function clipCard(vod,clip,index){
  const c=(vod.candidates||{})[clip.candidate_id]||{};const id=`${vod.run_id}-${index}`;
  const badges={heuristic_top:['Сильный кандидат',''],model_top:['Альтернативный кандидат',''],rank_disagreement:['Расхождение алгоритмов','selection-badge--difference'],middle_example:['Пограничный пример','selection-badge--middle'],baseline_top:['Контрольный пример',''],stable_fill:['Дополнительный пример','']};const badge=badges[c.selection_reason]||['Учебный пример',''];
  const fast=vod.selection?.mode==='active12';
  const quick=fast&&clip.quick_preview;
  const previewControls=quick?`<div class="preview-controls"><button type="button" class="btn btn--ghost" data-preview="quick" aria-pressed="true">Повторить 12 с</button><button type="button" class="btn btn--ghost" data-preview="full" aria-pressed="false">Полная версия · ${esc(clip.duration_s)} с</button><p class="preview-status" data-preview-status aria-live="polite"></p></div>`:'';
  const grades=[['0','Мимо'],['1','Слабый'],['2','Хороший'],['3','Очень сильный'],['invalid','Invalid · видео / звук сломаны']];
  const gradeControls=grades.map(([value,label])=>`<label><input class="vh" type="radio" name="grade-${esc(id)}" value="${value}"><span>${value==='invalid'?'':`${value} · `}${label}</span></label>`).join('');
  return `<article class="clip-card" data-run="${esc(vod.run_id)}" data-candidate="${esc(clip.candidate_id)}" tabindex="-1"><video controls preload="metadata" playsinline src="${esc(encodeURI(clip.url))}#t=${quick?Number(quick.start):0.1}" aria-label="Превью ${index+1}: таймкод ${esc(c.time||clip.event_time)}"></video>${previewControls}<div class="clip-meta"><b>#${index+1} · ${esc(c.time||clip.event_time)}</b><span class="selection-badge ${fast?'':badge[1]}">${fast?'Учебный пример':badge[0]}</span><span>${esc(clip.duration_s)} с · 720p${fast?'':` · chat ${Math.round(100*(c.rank_percentile||0))}%`}</span></div><div class="clip-body"><div class="question">Насколько хорош этот момент?</div><div class="grades" role="radiogroup" aria-label="Оценка момента ${esc(c.time||clip.event_time)}">${gradeControls}</div><p class="rating-hint">0 — нечего публиковать; 1 — интересное есть, но слабо; 2 — оставил бы; 3 — один из лучших моментов. Если не уверен, ${quick?'открой полную версию или ':''}вернись к оценке позже. Invalid — не «не уверен».</p><details class="clip-details"><summary>Границы и заметка</summary><p class="rating-hint">Оцени событие отдельно от обрезки. Поправки относятся к началу и концу полной версии, не 12-секундного просмотра.</p><div class="edit-grid"><div><label for="start-${esc(id)}">Начало, ±с</label><input id="start-${esc(id)}" type="number" min="-30" max="30" value="0" data-field="start_delta"></div><div><label for="end-${esc(id)}">Конец, ±с</label><input id="end-${esc(id)}" type="number" min="-30" max="30" value="0" data-field="end_delta"></div><div><label for="note-${esc(id)}">Заметка</label><input id="note-${esc(id)}" type="text" maxlength="2000" placeholder="Почему такая оценка" data-field="note"></div></div></details></div></article>`;
}

function bindVod(vod){
  const section=$(`run-${vod.run_id}`);const cards=[...section.querySelectorAll('.clip-card')];
  cards.forEach(card=>{
    const cid=card.dataset.candidate;const state=stateFor(vod.run_id,cid);
    const video=card.querySelector('video');const clip=vod.clips.find(item=>item.candidate_id===cid);
    if(vod.selection?.mode==='active12'&&clip.quick_preview)bindTrainingPreview(video,card.querySelector('.preview-controls'),clip.quick_preview);
    video.addEventListener('play',()=>{document.querySelectorAll('.clip-card video').forEach(other=>{if(other!==video)other.pause();});setActive(card);});
    const value=trainingRatingValue(state);if(value){const radio=card.querySelector(`input[value="${value}"]`);if(radio)radio.checked=true;}
    card.querySelectorAll('[data-field]').forEach(input=>{input.value=state[input.dataset.field]??'';});
    card.addEventListener('pointerdown',()=>setActive(card));card.addEventListener('focusin',()=>setActive(card));
    card.querySelectorAll('input[type=radio]').forEach(input=>input.addEventListener('change',()=>{setTrainingRating(state,input.value);markUnsaved(vod.run_id);updateVod(vod,cards);}));
    card.querySelectorAll('[data-field]').forEach(input=>input.addEventListener('input',()=>{const field=input.dataset.field;state[field]=field==='note'?input.value:(+input.value||0);markUnsaved(vod.run_id);}));
  });
  $(`save-${vod.run_id}`).onclick=()=>saveVod(vod,cards);if(cards.length)setActive(cards[0]);updateVod(vod,cards);
  if(vod.labels_submitted){const text=$(`saveText-${vod.run_id}`);text.textContent='Разметка уже сохранена. Ответы можно исправить и сохранить ещё раз.';text.classList.add('saved');$(`save-${vod.run_id}`).textContent='Обновить разметку';}
}

function setActive(card){document.querySelectorAll('.clip-card.is-active').forEach(x=>x.classList.remove('is-active'));activeCard=card;card.classList.add('is-active');}
function markUnsaved(runId){const text=$(`saveText-${runId}`);text.classList.remove('saved');text.textContent='Есть несохранённые оценки или правки. После разметки всех карточек нажми «Сохранить».';}
function updateVod(vod,cards){const rated=cards.filter(card=>trainingRatingValue(stateFor(vod.run_id,card.dataset.candidate))).length;$(`count-${vod.run_id}`).textContent=`${rated} из ${cards.length}`;$(`save-${vod.run_id}`).disabled=rated!==cards.length;}

async function saveVod(vod,cards){
  const button=$(`save-${vod.run_id}`);button.disabled=true;button.textContent='Сохраняю…';
  const text=$(`saveText-${vod.run_id}`);text.classList.remove('saved');
  try{
    const ratings=cards.map(card=>serializeTrainingRating(card.dataset.candidate,stateFor(vod.run_id,card.dataset.candidate)));
    const response=await fetch(`/api/training/runs/${vod.run_id}/annotations`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ratings})});const body=await response.json();
    if(!response.ok)throw new Error(typeof body.detail==='string'?body.detail:'Не удалось сохранить оценки. Проверь заполнение карточек.');
    setStats(body.dataset);button.textContent='Обновить разметку';
    const current=cards.map(card=>serializeTrainingRating(card.dataset.candidate,stateFor(vod.run_id,card.dataset.candidate)));
    if(JSON.stringify(current)!==JSON.stringify(ratings))markUnsaved(vod.run_id);
    else{text.textContent=`Сохранено ${body.saved} оценок 0–3 / Invalid. Можно исправить ответы и сохранить ещё раз.`;text.classList.add('saved');}
  }catch(error){button.textContent='Повторить сохранение';text.textContent=`Не сохранено: ${error.message}`;}
  finally{updateVod(vod,cards);}
}

function handleKeydown(event){
  if(!activeCard||event.ctrlKey||event.metaKey||event.altKey||event.repeat||document.activeElement?.matches('textarea,select,video,input:not([type=radio]),[contenteditable=true]'))return;
  const value={Digit0:'0',Digit1:'1',Digit2:'2',Digit3:'3',Numpad0:'0',Numpad1:'1',Numpad2:'2',Numpad3:'3',KeyI:'invalid'}[event.code];if(value===undefined)return;event.preventDefault();
  const runId=activeCard.dataset.run;const input=activeCard.querySelector(`input[value="${value}"]`);if(input){input.checked=true;input.dispatchEvent(new Event('change',{bubbles:true}));}
  const cards=[...($(`run-${runId}`)?.querySelectorAll('.clip-card')||[])];const next=cards[cards.indexOf(activeCard)+1];if(next){activeCard.querySelector('video')?.pause();setActive(next);next.focus({preventScroll:true});next.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'center'});}
}

document.addEventListener('keydown',handleKeydown);

const selectionModeEl = $('selectionMode');
const startBtnEl = $('startBtn');
if (selectionModeEl) selectionModeEl.addEventListener('change',updateSelectionMode);
if (startBtnEl) startBtnEl.addEventListener('click',startTraining);
loadStats();
const savedJob=sessionStorage.getItem('peakclipTrainingJob');
if(savedJob){jobId=savedJob;show('statusPanel');if(startBtnEl){startBtnEl.disabled=true;startBtnEl.textContent='Подготовка идёт…';}poller=setInterval(pollTraining,1000);pollTraining();}

return () => {
  document.removeEventListener('keydown',handleKeydown);
  if(poller) clearInterval(poller);
  if(selectionModeEl) selectionModeEl.removeEventListener('change',updateSelectionMode);
  if(startBtnEl) startBtnEl.removeEventListener('click',startTraining);
};
}
