export function initCompare() {
const $ = id => document.getElementById(id);
const TYPES = {humor:'Юмор',reaction:'Реакция',fail:'Фейл',gameplay_skill:'Скилл',story:'История',music_performance:'Музыка / перформанс',relationship_drama:'Отношения / драма',other:'Другое'};
const ISSUES = {bad_start:'Плохое начало',bad_end:'Плохой конец',no_audio:'Нет звука',weak_visual:'Слабый видеоряд',needs_context:'Нужен контекст',duplicate:'Дубликат',technical_error:'Техническая ошибка'};
const state = {jobId:null,runId:null,data:null,ratings:new Map(),cards:new Map(),poller:null,saveTimer:null,currentId:null,jobDone:false,v3Validation:null,v3ComparisonId:null};
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const show = id => $(id).classList.remove('hidden');
const hide = id => $(id).classList.add('hidden');
const scrollTo = id => $(id).scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'});
const vodId = value => (String(value).match(/videos\/(\d+)/)||[])[1] || '';

function setStep(active){
  const order=['prepare','review','compare','reveal']; const at=order.indexOf(active);
  document.querySelectorAll('.steps li').forEach((item,index)=>{item.classList.toggle('is-active',index===at);item.classList.toggle('is-done',index<at);});
}
async function jsonFetch(url, options={}){
  const response=await fetch(url,options); let body={};
  try{body=await response.json();}catch(_error){body={detail:'Сервер вернул пустой ответ'};}
  if(!response.ok){const detail=body.detail;const message=Array.isArray(detail)?detail.map(item=>item?.msg||String(item)).join('; '):(detail&&typeof detail==='object'?(detail.msg||JSON.stringify(detail)):detail);throw new Error(message||'Ошибка запроса');} return body;
}
async function loadModel(){
  const isTest=$('labelSource').value==='test';const track=isTest?'staged_v3':'active';
  try{const model=await jsonFetch(`/api/model/status?track=${track}`);const ready=model.available&&(!isTest||model.eligible_for_test);$('modelPill').textContent=ready?`${isTest?'Frozen v3':'Модель'} готова · ${model.experiment_id||track}`:(isTest&&model.available?'v3 ещё не прошла validation gate':(model.reason||'Модель недоступна'));$('modelPill').classList.toggle('is-ready',!!ready);$('startBtn').disabled=!ready;}
  catch(error){$('modelPill').textContent=error.message;$('startBtn').disabled=true;}
}
function v3MiniCard(item,index,revealed=false){
  const source=item.clip?.url?`<video controls preload="metadata" src="${encodeURI(item.clip.url)}#t=0.1"></video>`:`<div class="video-frame"><div class="video-state" style="display:grid">Превью недоступно</div></div>`;
  const ranks=revealed?`<span class="rank-line">baseline #${escapeHtml(item.baseline_rank||'—')} · v3 #${escapeHtml(item.v3_rank||'—')}</span>`:'';
  return `<article class="mini-card">${source}<div><b>#${index+1}</b><span>${escapeHtml(item.time||'—')}</span>${ranks}</div></article>`;
}
function v3ChoiceResult(comparison){
  if(!comparison?.submitted||!comparison.mapping)return '';
  if(comparison.overall_choice==='tie')return 'Вы выбрали: примерно одинаково.';
  const algorithm=comparison.mapping[comparison.overall_choice];
  return `Вы выбрали набор ${comparison.overall_choice}: это ${algorithm==='v3'?'новая ML v3':'baseline'}.`;
}
function renderV3Validation(data,preferredId=null){
  state.v3Validation=data;if(!data.available){hide('v3ValidationPanel');return;}
  show('v3ValidationPanel');const comparisons=data.comparisons||[];const blind=data.blind_validation||{};const submitted=comparisons.filter(item=>item.submitted).length;const required=blind.required||3;
  $('v3ValidationCounter').textContent=`${submitted} из ${required}`;$('v3ValidationBar').style.width=`${Math.min(100,submitted/Math.max(1,required)*100)}%`;$('v3ValidationStatus').classList.toggle('is-ready',!!data.numeric_gate_passed);
  const statusLabels={awaiting_blind_validation:'Нужен слепой A/B',ready_for_test:'Gate пройден',blind_validation_failed:'Gate не пройден',numeric_validation_failed:'Числовой gate не пройден'};$('v3ValidationStatus').textContent=statusLabels[data.status]||data.status||'Статус неизвестен';
  hide('v3GateSummary');$('v3GateSummary').className='gate-result hidden';
  if(!data.numeric_gate_passed){hide('v3ValidationWork');show('v3GateSummary');$('v3GateSummary').classList.add('is-failed');$('v3GateSummary').textContent='Новая модель не прошла числовую проверку по сохранённым оценкам. Слепое сравнение не открывается и test остаётся заблокирован.';return;}
  if(!comparisons.length){hide('v3ValidationWork');show('v3GateSummary');$('v3GateSummary').textContent='Числовая проверка пройдена, но наборы сравнения ещё не подготовлены.';return;}
  let comparison=comparisons.find(item=>item.comparison_id===preferredId);if(!comparison)comparison=comparisons.find(item=>!item.submitted)||comparisons[comparisons.length-1];state.v3ComparisonId=comparison.comparison_id;show('v3ValidationWork');$('v3ValidationVod').textContent=`VOD ${comparison.vod_id}`;$('v3SetA').innerHTML=comparison.set_a.map((item,index)=>v3MiniCard(item,index,comparison.revealed)).join('');$('v3SetB').innerHTML=comparison.set_b.map((item,index)=>v3MiniCard(item,index,comparison.revealed)).join('');
  document.querySelectorAll('input[name="v3Overall"]').forEach(input=>{input.checked=false;input.disabled=comparison.submitted;});$('v3SubmitBtn').disabled=true;hide('v3NextBtn');hide('v3GateReveal');hide('v3ValidationError');
  if(comparison.revealed){const mapping=comparison.mapping||{};$('v3SetATitle').textContent=`Набор A · ${mapping.A==='v3'?'ML v3':'baseline'}`;$('v3SetBTitle').textContent=`Набор B · ${mapping.B==='v3'?'ML v3':'baseline'}`;show('v3GateReveal');$('v3GateReveal').textContent=v3ChoiceResult(comparison);const next=comparisons.find(item=>!item.submitted);if(next){show('v3NextBtn');$('v3NextBtn').dataset.nextId=next.comparison_id;}}
  else{$('v3SetATitle').textContent='Набор A';$('v3SetBTitle').textContent='Набор B';}
  if(submitted===required){show('v3GateSummary');const passed=!!data.eligible_for_test;$('v3GateSummary').classList.add(passed?'is-success':'is-failed');$('v3GateSummary').textContent=passed?`Gate пройден: v3 победила ${blind.v3_wins||0} раз, baseline — ${blind.baseline_wins||0}. Теперь доступен один новый test VOD.`:`Gate не пройден: v3 — ${blind.v3_wins||0}, baseline — ${blind.baseline_wins||0}, ничьи — ${blind.ties||0}. Модель не допускается к test.`;}
}
async function loadV3Validation(){try{renderV3Validation(await jsonFetch('/api/graded-v3/validation'));}catch(_error){hide('v3ValidationPanel');}}
async function submitV3Validation(){const choice=document.querySelector('input[name="v3Overall"]:checked')?.value;if(!choice||!state.v3ComparisonId)return;$('v3SubmitBtn').disabled=true;$('v3SubmitBtn').textContent='Фиксирую…';hide('v3ValidationError');try{const response=await jsonFetch(`/api/graded-v3/validation/${state.v3ComparisonId}/feedback`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({overall_choice:choice})});renderV3Validation(response.result,response.submitted_comparison_id);}catch(error){$('v3ValidationError').textContent=error.message;show('v3ValidationError');$('v3SubmitBtn').disabled=false;}finally{$('v3SubmitBtn').textContent='Зафиксировать выбор';}}
async function startRun(){
  hide('formError'); const url=$('vodUrl').value.trim();
  if(!vodId(url)){$('formError').textContent='Нужна ссылка вида twitch.tv/videos/12345';show('formError');$('vodUrl').focus();return;}
  state.ratings.clear();state.cards.clear();state.runId=null;state.jobDone=false;setStep('prepare');show('progressPanel');hide('reviewSection');hide('compareSection');hide('revealSection');$('startBtn').disabled=true;$('startBtn').textContent='Запускаю…';
  try{
    const result=await jsonFetch('/api/model-comparison/jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url,candidate_count:40,output_count:10,review_all:true,signal_mode:'early',label_source:$('labelSource').value,streamer_id:'buster',max_duration:40})});
    state.jobId=result.job_id;sessionStorage.setItem('peakclipReviewJob',state.jobId);pollJob();state.poller=setInterval(pollJob,1200);scrollTo('progressPanel');
  }catch(error){$('formError').textContent=error.message;show('formError');hide('progressPanel');$('startBtn').disabled=false;$('startBtn').textContent='Подготовить 40 клипов';}
}
async function pollJob(){
  if(!state.jobId)return;
  try{
    const payload=await jsonFetch(`/api/model-comparison/jobs/${state.jobId}`); updateProgress(payload);
    if(payload.result){state.runId=payload.result.run_id;localStorage.setItem('peakclipReviewRun',state.runId);applyData(payload.result);}
    if(payload.status==='done'||payload.status==='error'){
      clearInterval(state.poller);state.poller=null;sessionStorage.removeItem('peakclipReviewJob');state.jobDone=payload.status==='done';$('startBtn').disabled=false;$('startBtn').textContent='Подготовить 40 клипов';
      if(payload.status==='error'){$('formError').textContent=payload.error||'Подготовка завершилась с ошибкой';show('formError');}
      else if(payload.result){applyData(payload.result);hide('progressPanel');}
    }
  }catch(_error){/* краткий сетевой сбой не должен сбрасывать локальный прогресс */}
}
function updateProgress(payload){
  const data=payload.result||{};const ready=data.ready_count||0;const expected=data.review_count||40;const pipeline=payload.progress||{};
  const pct=Math.round(Math.max(pipeline.percent||0,ready/Math.max(1,expected)*100));$('progressValue').textContent=`${ready} / ${expected}`;$('progressBar').style.width=`${Math.min(100,pct)}%`;
  $('progressTitle').textContent=ready?'Превью появляются постепенно':'Анализирую VOD';$('progressText').textContent=ready?`Уже можно оценивать ${ready} готовых клипов. Остальные появятся автоматически.`:(pipeline.label||'Ищу чатовые пики и формирую кандидатов…');$('log').textContent=payload.log||'';
}
function hydrateDraft(draft){
  for(const item of draft||[]){if(!state.ratings.has(item.candidate_id))state.ratings.set(item.candidate_id,item);}
}
function setSaveState(text){const el=$('saveState');if(el)el.textContent=text;}
function applyData(data){
  state.data=data;state.runId=data.run_id;state.jobDone=data.status!=='running';hydrateDraft(data.draft);$('reviewVod').textContent=`VOD ${data.vod_id}`;show('reviewSection');setStep('review');
  renderReview(data);updateReviewProgress();setSaveState(data.submitted?'Оценка отправлена':(data.draft_updated_at?'Черновик восстановлен':'Черновик будет сохранён автоматически'));
  if(data.submitted)renderReveal(data);
}
function ensureRating(candidateId){
  if(!state.ratings.has(candidateId))state.ratings.set(candidateId,{candidate_id:candidateId,relevance:null,review_status:'graded',moment_types:[],issue_tags:[],known_viral:false,external_url:'',start_delta:0,end_delta:0,note:''});
  return state.ratings.get(candidateId);
}
function tagsHtml(candidateId, values, selected, group){
  return Object.entries(values).map(([value,label])=>`<label class="tag"><input type="checkbox" data-candidate="${escapeHtml(candidateId)}" data-group="${group}" value="${value}" ${selected.includes(value)?'checked':''}><span>${escapeHtml(label)}</span></label>`).join('');
}
function createReviewCard(item,index){
  const templateEl=$('reviewCardTemplate');
  let fragment;
  if(templateEl?.content?.children?.length){
    fragment=templateEl.content.cloneNode(true);
  } else if(templateEl && templateEl.children.length){
    fragment=templateEl.cloneNode(true);
  } else {
    const div=document.createElement('div');
    div.innerHTML=`<article class="clip-card"><div class="clip-card__head"><span class="clip-number"></span><span class="clip-time"></span></div><div class="video-frame"><video controls preload="metadata"></video><div class="video-state"></div></div><div class="grade-row" role="group" aria-label="Оценка клипа"></div><details class="details"><summary>Тип, проблемы и границы</summary><div class="details__body"></div></details></article>`;
    fragment=div;
  }
  const card=fragment.querySelector('.clip-card') || fragment.firstElementChild;
  card.dataset.candidate=item.candidate_id;card.tabIndex=-1;card.querySelector('.clip-number').textContent=`Клип ${String(index+1).padStart(2,'0')}`;card.querySelector('.clip-time').textContent=item.time||'таймкод готовится';
  const video=card.querySelector('video');const videoState=card.querySelector('.video-state');
  if(item.preview_status==='ready'&&item.clip?.url){video.src=`${encodeURI(item.clip.url)}#t=0.1`;video.setAttribute('aria-label',`Клип ${index+1}, ${item.time||''}`);}else{card.classList.add(item.preview_status==='error'?'is-error':'is-pending');video.removeAttribute('src');videoState.textContent=item.preview_status==='error'?(item.preview_error||'Превью создать не удалось'):' ';}
  const gradeRow=card.querySelector('.grade-row');const isReady=item.preview_status==='ready';const isError=item.preview_status==='error';gradeRow.innerHTML=[0,1,2,3].map(value=>`<button type="button" class="grade-button" data-grade="${value}" aria-pressed="false" title="Оценка ${value}" ${isReady?'':'disabled'}>${value}</button>`).join('')+`<button type="button" class="grade-button invalid" data-grade="invalid" aria-pressed="false" title="Технически сломан" ${isReady||isError?'':'disabled'}>I</button>`;
  const rating=ensureRating(item.candidate_id);card.querySelector('.details__body').innerHTML=`<span class="tag-label">Тип момента</span><div class="tag-grid">${tagsHtml(item.candidate_id,TYPES,rating.moment_types||[],'moment_types')}</div><span class="tag-label">Что мешает клипу</span><div class="tag-grid">${tagsHtml(item.candidate_id,ISSUES,rating.issue_tags||[],'issue_tags')}</div><div class="detail-grid"><label class="field">Сдвиг начала, сек<input type="number" min="-30" max="30" step="1" data-field="start_delta" value="${Number(rating.start_delta||0)}"></label><label class="field">Сдвиг конца, сек<input type="number" min="-30" max="30" step="1" data-field="end_delta" value="${Number(rating.end_delta||0)}"></label></div><label class="known"><input type="checkbox" data-field="known_viral" ${rating.known_viral?'checked':''}> Уже видел этот момент опубликованным / вирусным</label><label class="field">Ссылка<input data-field="external_url" value="${escapeHtml(rating.external_url||'')}" placeholder="TikTok или Twitch Clip"></label><label class="field">Заметка<textarea data-field="note" placeholder="Почему момент сильный или слабый">${escapeHtml(rating.note||'')}</textarea></label>`;
  card.addEventListener('pointerdown',()=>setCurrent(item.candidate_id));gradeRow.addEventListener('click',event=>{const button=event.target.closest('[data-grade]');if(button)rate(item.candidate_id,button.dataset.grade);});
  card.querySelector('.details__body').addEventListener('input',event=>updateDetail(item.candidate_id,event.target));card.querySelector('.details__body').addEventListener('change',event=>updateDetail(item.candidate_id,event.target));
  state.cards.set(item.candidate_id,card);syncCard(item.candidate_id);return fragment;
}
function renderReview(data){
  const grid=$('reviewGrid');const incoming=new Set((data.candidates||[]).map(item=>item.candidate_id));
  for(const [candidateId,card] of state.cards){if(!incoming.has(candidateId)){card.remove();state.cards.delete(candidateId);state.ratings.delete(candidateId);}}
  (data.candidates||[]).forEach((item,index)=>{let card=state.cards.get(item.candidate_id);if(!card){grid.appendChild(createReviewCard(item,index));card=state.cards.get(item.candidate_id);}else if(item.preview_status==='ready'&&card.classList.contains('is-pending')){card.classList.remove('is-pending');const video=card.querySelector('video');video.src=`${encodeURI(item.clip.url)}#t=0.1`;card.querySelector('.video-state').textContent='';card.querySelectorAll('[data-grade]').forEach(button=>{button.disabled=false;});}else if(item.preview_status==='error'&&card.classList.contains('is-pending')){card.classList.remove('is-pending');card.classList.add('is-error');card.querySelector('.video-state').textContent=item.preview_error||'Превью создать не удалось';card.querySelector('[data-grade="invalid"]').disabled=false;}card.querySelector('.clip-number').textContent=`Клип ${String(index+1).padStart(2,'0')}`;});
  if(!state.currentId){const firstReady=(data.candidates||[]).find(item=>item.preview_status==='ready');if(firstReady)setCurrent(firstReady.candidate_id);}
}
function setCurrent(candidateId){state.currentId=candidateId;for(const [id,card] of state.cards)card.classList.toggle('is-current',id===candidateId);}
function rate(candidateId,value){
  const rating=ensureRating(candidateId);if(value==='invalid'){rating.review_status='invalid';rating.relevance=null;if(!(rating.issue_tags||[]).length)rating.issue_tags=['technical_error'];}else{rating.review_status='graded';rating.relevance=Number(value);}
  syncCard(candidateId);scheduleDraft();updateReviewProgress();const ids=[...state.cards.keys()];const next=ids[ids.indexOf(candidateId)+1];if(next)setCurrent(next);
}
function syncCard(candidateId){
  const card=state.cards.get(candidateId);if(!card)return;const rating=ensureRating(candidateId);const isRated=rating.review_status==='invalid'||Number.isInteger(rating.relevance);card.classList.toggle('is-rated',isRated);card.querySelectorAll('[data-grade]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.grade==='invalid'?rating.review_status==='invalid':rating.review_status==='graded'&&Number(button.dataset.grade)===rating.relevance)));
}
function updateDetail(candidateId,target){
  const rating=ensureRating(candidateId);
  if(target.dataset.group){rating[target.dataset.group]=[...state.cards.get(candidateId).querySelectorAll(`[data-group="${target.dataset.group}"]:checked`)].map(input=>input.value);}
  else if(target.dataset.field){if(target.type==='checkbox')rating[target.dataset.field]=target.checked;else if(target.type==='number')rating[target.dataset.field]=Math.max(-30,Math.min(30,Number(target.value)||0));else rating[target.dataset.field]=target.value;}
  scheduleDraft();
}
function serializedRatings(){return [...state.ratings.values()].filter(item=>item.review_status==='invalid'||Number.isInteger(item.relevance));}
function scheduleDraft(){clearTimeout(state.saveTimer);setSaveState('Сохраняю черновик…');state.saveTimer=setTimeout(saveDraft,450);}
async function saveDraft(){if(!state.runId||state.data?.submitted)return;try{await jsonFetch(`/api/model-comparison/runs/${state.runId}/draft`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({ratings:serializedRatings()})});setSaveState('Черновик сохранён');const hint=$('draftHint');if(hint)hint.textContent='Черновик сохранён';}catch(error){setSaveState('Не удалось сохранить');const hint=$('draftHint');if(hint)hint.textContent=error.message;}}
function updateReviewProgress(){
  const expected=state.data?.review_count||0;const terminal=(state.data?.candidates||[]).filter(item=>item.preview_status==='ready'||item.preview_status==='error');const rated=terminal.filter(item=>{const rating=state.ratings.get(item.candidate_id);return rating&&(rating.review_status==='invalid'||Number.isInteger(rating.relevance));}).length;
  const rc=$('ratedCount');if(rc)rc.textContent=`${rated} из ${terminal.length}`;const complete=state.jobDone&&terminal.length===expected&&rated===expected&&expected>0;const toComp=$('toCompareBtn');if(toComp){toComp.disabled=!complete;toComp.textContent=complete?'Перейти к сравнению A/B':state.jobDone?`Осталось оценить ${Math.max(0,expected-rated)}`:'Дождитесь всех превью';}
}
function miniCard(item,index,revealed=false){const rating=state.ratings.get(item.candidate_id);const grade=rating?.review_status==='invalid'?'invalid':(Number.isInteger(rating?.relevance)?rating.relevance:'—');const ranks=revealed?`<span class="rank-line">baseline #${escapeHtml(item.baseline_rank||'—')} · ML #${escapeHtml(item.ml_rank||'—')}</span>`:'';return `<article class="mini-card"><video controls preload="metadata" src="${encodeURI(item.clip?.url||'')}#t=0.1"></video><div><b>#${index+1} · оценка ${grade}</b><span>${escapeHtml(item.time||'—')}</span>${ranks}</div></article>`;}
function openComparison(){
  if($('toCompareBtn')?.disabled)return;hide('reviewSection');show('compareSection');setStep('compare');$('setA').innerHTML=(state.data.set_a||[]).map((item,index)=>miniCard(item,index)).join('');$('setB').innerHTML=(state.data.set_b||[]).map((item,index)=>miniCard(item,index)).join('');scrollTo('compareSection');
}
async function submitReview(){
  const choice=document.querySelector('input[name="overall"]:checked')?.value;if(!choice)return;hide('submitError');$('submitBtn').disabled=true;$('submitBtn').textContent='Сохраняю…';
  try{const response=await jsonFetch(`/api/model-comparison/runs/${state.runId}/submit`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({overall_choice:choice,ratings:serializedRatings()})});state.data=response.result;localStorage.setItem('peakclipReviewRun',state.runId);hide('compareSection');renderReveal(response.result);}
  catch(error){$('submitError').textContent=error.message;show('submitError');$('submitBtn').disabled=false;$('submitBtn').textContent='Отправить и раскрыть';}
}
function metricCard(value,label){return `<div class="metric"><b>${value}</b><span>${escapeHtml(label)}</span></div>`;}
function percent(value){return value===null||value===undefined?'—':`${Math.round(Number(value)*100)}%`;}
function renderReveal(data){
  hide('setupPanel');hide('progressPanel');hide('reviewSection');hide('compareSection');show('revealSection');setStep('reveal');setSaveState('Оценка отправлена');const mapping=data.mapping||{};const report=data.report||{};const metrics=report.metrics||{};
  $('revealedATitle').textContent=`Набор A · ${mapping.A==='baseline'?'baseline':'ML'}`;$('revealedBTitle').textContent=`Набор B · ${mapping.B==='baseline'?'baseline':'ML'}`;$('revealedA').innerHTML=(data.set_a||[]).map((item,index)=>miniCard(item,index,true)).join('');$('revealedB').innerHTML=(data.set_b||[]).map((item,index)=>miniCard(item,index,true)).join('');
  $('revealSummary').textContent=report.preferred_algorithm==='tie'?'Вы оценили наборы примерно одинаково.':`Ваш выбор: ${report.preferred_algorithm==='baseline'?'baseline':'ML'}. Ниже метрики считают качество по всем оценённым кандидатам, а не только по top-10.`;
  $('metricGrid').innerHTML=metricCard(percent(metrics.baseline?.ndcg_at_10),'baseline NDCG@10')+metricCard(percent(metrics.ml?.ndcg_at_10),'ML NDCG@10')+metricCard(percent(metrics.baseline?.precision_at_10_strong),'baseline Precision@10')+metricCard(percent(metrics.ml?.precision_at_10_strong),'ML Precision@10')+metricCard(report.known_viral_count??0,'известных вирусных')+metricCard((report.strong_only_baseline||[]).length,'сильных только baseline')+metricCard((report.strong_only_ml||[]).length,'сильных только ML')+metricCard(report.invalid_count??0,'invalid превью');scrollTo('revealSection');
  const candidateById=new Map((data.candidates||[]).map(item=>[item.candidate_id,item]));const disagreements=(report.key_disagreements||[]).slice(0,6);$('disagreementSection').classList.toggle('hidden',!disagreements.length);$('disagreementGrid').innerHTML=disagreements.map(item=>{const clip=candidateById.get(item.candidate_id)||{};const grade=item.review_status==='invalid'?'invalid':item.relevance;return `<article class="disagreement-card"><video controls preload="metadata" src="${encodeURI(clip.clip?.url||'')}#t=0.1"></video><div><b>${item.favored_by==='baseline'?'Только baseline top-10':'Только ML top-10'}</b><span>оценка ${escapeHtml(grade??'—')} · baseline #${escapeHtml(item.baseline_rank||'—')} · ML #${escapeHtml(item.ml_rank||'—')}</span><span>${escapeHtml(clip.time||'')}</span></div></article>`;}).join('');
}
async function restoreRun(runId, schedule=true){
  try{const data=await jsonFetch(`/api/model-comparison/runs/${runId}`);state.runId=runId;state.jobDone=data.status!=='running';applyData(data);if(data.status==='running'&&schedule){show('progressPanel');const resumed=await jsonFetch(`/api/model-comparison/runs/${runId}/resume`,{method:'POST'});state.jobId=resumed.job_id;sessionStorage.setItem('peakclipReviewJob',state.jobId);pollJob();if(!state.poller)state.poller=setInterval(pollJob,1200);}else if(data.status!=='running'&&state.poller){clearInterval(state.poller);state.poller=null;hide('progressPanel');}}
  catch(_error){localStorage.removeItem('peakclipReviewRun');}
}
async function saveMissed(){
  const eventSeconds=Number($('missedEvent').value);if(!Number.isFinite(eventSeconds)||eventSeconds<0){$('missedResult').textContent='Укажите таймкод в секундах.';show('missedResult');return;}
  const note=$('missedNote').value.trim();const externalUrl=/^https?:\/\//i.test(note)?note:'';
  try{const response=await jsonFetch(`/api/model-comparison/runs/${state.runId}/missed-moments`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({event_seconds:eventSeconds,start_seconds:$('missedStart').value===''?null:Number($('missedStart').value),end_seconds:$('missedEnd').value===''?null:Number($('missedEnd').value),relevance:Number($('missedGrade').value),external_url:externalUrl,note})});$('missedResult').textContent=response.moment.matched_candidate_id?`Момент совпал с кандидатом ${response.moment.matched_candidate_id}: это ranking/boundary miss.`:'Совпадения среди 40 нет: это candidate miss.';show('missedResult');}
  catch(error){$('missedResult').textContent=error.message;show('missedResult');}
}
function handleKeydown(event){if(event.ctrlKey||event.metaKey||event.altKey||['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName))return;if(!state.currentId)return;const key=event.key.toLowerCase();if(['0','1','2','3'].includes(key)){event.preventDefault();rate(state.currentId,key);}else if(key==='i'){event.preventDefault();rate(state.currentId,'invalid');}}
document.addEventListener('keydown',handleKeydown);
$('startBtn')?.addEventListener('click',startRun);
$('labelSource')?.addEventListener('change',loadModel);
$('toCompareBtn')?.addEventListener('click',openComparison);
$('backToReviewBtn')?.addEventListener('click',()=>{hide('compareSection');show('reviewSection');setStep('review');scrollTo('reviewSection');});
document.querySelectorAll('input[name="overall"]').forEach(input=>input.addEventListener('change',()=>{$('submitBtn').disabled=false;}));
$('submitBtn')?.addEventListener('click',submitReview);
$('saveMissedBtn')?.addEventListener('click',saveMissed);
$('newRunBtn')?.addEventListener('click',()=>{localStorage.removeItem('peakclipReviewRun');location.reload();});
document.querySelectorAll('input[name="v3Overall"]').forEach(input=>input.addEventListener('change',()=>{$('v3SubmitBtn').disabled=false;}));
$('v3SubmitBtn')?.addEventListener('click',submitV3Validation);
$('v3NextBtn')?.addEventListener('click',event=>renderV3Validation(state.v3Validation,event.currentTarget.dataset.nextId));
loadModel();loadV3Validation();
const savedJob=sessionStorage.getItem('peakclipReviewJob');
const savedRun=localStorage.getItem('peakclipReviewRun');
if(savedJob){state.jobId=savedJob;show('progressPanel');pollJob();state.poller=setInterval(pollJob,1200);}
else if(savedRun){restoreRun(savedRun);}

return () => {
  document.removeEventListener('keydown', handleKeydown);
  if(state.poller) clearInterval(state.poller);
  if(state.saveTimer) clearTimeout(state.saveTimer);
};
}
