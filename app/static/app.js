'use strict';
const $ = id => document.getElementById(id);
const PAGE = 10;
const state = { token: null, user: null, tasks: [], offset: 0, selected: null, busy: false };
const labels = {created:'待执行', queued:'排队 / 执行中', succeeded:'成功', failed:'失败', renamed:'修改名称', deleted:'删除'};
const actions = {created:'创建任务', queued:'提交执行', succeeded:'执行成功', failed:'执行失败', renamed:'修改名称', deleted:'逻辑删除'};
const formData = form => Object.fromEntries(new FormData(form));
const formatDate = value => value ? new Date(value).toLocaleString('zh-CN', {hour12:false}) : '—';
function element(tag, text, cls) { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; if (cls) el.className = cls; return el; }
function badge(status) { return element('span', labels[status] || status, 'status ' + (Object.hasOwn(labels,status) ? status : '')); }
function notice(text, bad=false) { $('notice').textContent = text; $('notice').className = 'notice' + (bad?' bad':''); $('notice').hidden = !text; }
function logout(reason='') {
  state.token = null; state.user = null; state.tasks = []; state.offset = 0; state.selected = null;
  $('dashboard').hidden = true; $('login-view').hidden = false; $('identity').hidden = true; $('logout').hidden = true;
  $('identity').textContent = ''; $('login-form').reset(); $('user-form').reset(); $('login-error').textContent = reason;
  for (const id of ['create-dialog','rename-dialog']) if ($(id).open) $(id).close();
  $('create-form').reset(); $('rename-form').reset(); $('task-rows').replaceChildren(); clearDetail(); notice(''); $('request-info').textContent = '请求 ID 与耗时将在这里显示';
}
async function api(path, method='GET', body) {
  const headers = {}; if (state.token) headers.Authorization = 'Bearer ' + state.token;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch('/api/v1' + path, {method, headers, body: body === undefined ? undefined : JSON.stringify(body), cache:'no-store'});
  $('request-info').textContent = `Request ID: ${response.headers.get('X-Request-ID') || '—'} · ${response.headers.get('X-Process-Time-Ms') || '—'} ms · HTTP ${response.status}`;
  if (response.status === 204) return null;
  const data = await response.json();
  if (!response.ok) {
    if (response.status === 401 && state.token) logout('登录已失效，请重新登录。');
    const detail = Array.isArray(data.detail) ? data.detail.map(e => `${e.loc.slice(1).join('.')}: ${e.msg}`).join('；') : data.detail;
    throw new Error(detail || `请求失败（${response.status}）`);
  }
  return data;
}
// 交互和轮询串行执行，避免旧请求覆盖新选择；锁定期间不会重复提交。
async function execute(fn, errorTarget=null) {
  if (state.busy) return;
  state.busy = true;
  const buttons = [...document.querySelectorAll('button')].filter(b=>!b.disabled);
  buttons.forEach(b=>b.disabled=true);
  try { if(errorTarget) $(errorTarget).textContent=''; await fn(); }
  catch (e) { if(errorTarget) $(errorTarget).textContent=e.message; else if(state.token) notice(e.message,true); }
  finally { state.busy=false; buttons.forEach(b=>b.disabled=false); syncButtons(); }
}
function can(permission) { return state.user?.permissions.includes(permission) || false; }
function syncButtons() {
  $('prev').disabled = state.offset===0;
  $('next').disabled = state.tasks.length<PAGE;
  $('open-create').disabled = !can('task:create');
  $('run-task').disabled = !state.selected || state.selected.status==='succeeded' || !can('task:run');
  $('rename-task').disabled = !state.selected || !can('task:update');
  $('delete-task').disabled = !state.selected || state.selected.status==='queued' || !can('task:delete');
}
function renderList() {
  const rows = $('task-rows'); rows.replaceChildren();
  for (const task of state.tasks) {
    const tr = element('tr'); if(state.selected?.id===task.id) tr.className='selected';
    const td = element('td'); const btn = element('button',task.title,'task-link'); btn.type='button'; btn.addEventListener('click',()=>execute(async()=>{await showDetail(task.id); renderList();}));
    td.append(element('span','#'+task.id,'task-id'),btn); const status = element('td'); status.append(badge(task.status));
    tr.append(td,element('td','#'+task.owner_id),status,element('td',formatDate(task.updated_at))); rows.append(tr);
  }
  $('empty').hidden=state.tasks.length>0;
  $('page-label').textContent=`第 ${state.offset/PAGE+1} 页`;
  $('stat-total').textContent=state.tasks.length;
  $('stat-pending').textContent=state.tasks.filter(t=>['created','queued'].includes(t.status)).length;
  $('stat-done').textContent=state.tasks.filter(t=>t.status==='succeeded').length;
  $('stat-failed').textContent=state.tasks.filter(t=>t.status==='failed').length;
}
function clearDetail() {
  state.selected=null; $('detail-title').textContent='任务详情'; $('detail-status').replaceChildren(); $('detail-body').hidden=true; $('detail-empty').hidden=false;
  for(const id of ['detail-meta','detail-text','detail-result','events']) $(id).replaceChildren();
}
async function showDetail(id) {
  const task = await api('/tasks/'+id); const events = await api('/tasks/'+id+'/events');
  state.selected=task; $('detail-title').textContent=task.title; $('detail-status').replaceChildren(badge(task.status));
  $('detail-meta').textContent=`任务 #${task.id} · 用户 #${task.owner_id} · 创建于 ${formatDate(task.created_at)}`;
  $('detail-text').textContent=task.text;
  $('detail-result').textContent=task.result ? JSON.stringify(task.result,null,2) : '暂无结果';
  $('run-task').textContent=task.status==='queued'?'重新投递':task.status==='failed'?'重新执行':'执行任务';
  $('events').replaceChildren(); for(const event of events){const li=element('li',actions[event.action]||event.action); li.append(element('time',formatDate(event.created_at))); $('events').append(li);}
  $('detail-empty').hidden=true; $('detail-body').hidden=false;
}
async function refresh(selectId=state.selected?.id) {
  let tasks = await api(`/tasks?offset=${state.offset}&limit=${PAGE}`);
  if(!tasks.length && state.offset>0){state.offset-=PAGE; tasks=await api(`/tasks?offset=${state.offset}&limit=${PAGE}`);}
  state.tasks=tasks;
  if(selectId && tasks.some(t=>t.id===selectId)) await showDetail(selectId);
  else if(tasks.length) await showDetail(tasks[0].id);
  else clearDetail();
  renderList();
}
$('login-form').addEventListener('submit',e=>{e.preventDefault(); const data=formData(e.currentTarget); execute(async()=>{
  const token=await api('/auth/login','POST',data); state.token=token.access_token;
  try { state.user=await api('/auth/me'); await refresh(); } catch(e){logout();throw e;}
  $('login-view').hidden=true; $('dashboard').hidden=false; $('identity').hidden=false; $('logout').hidden=false;
  $('identity').textContent=`${state.user.username} · ${state.user.role}`;
  $('scope').textContent=can('task:all')?'管理员视角：可查看所有用户的任务。':'普通用户视角：仅可管理自己的任务。';
  $('user-panel').hidden=!can('user:manage'); $('login-form').elements.password.value='';
},'login-error');});
$('logout').onclick=()=>logout();
$('refresh').onclick=()=>execute(async()=>{await refresh();notice('已刷新。');});
$('prev').onclick=()=>execute(async()=>{state.offset=Math.max(0,state.offset-PAGE);await refresh(null);});
$('next').onclick=()=>execute(async()=>{state.offset+=PAGE;await refresh(null);});
$('open-create').onclick=()=>{$('create-form').reset();$('create-error').textContent='';$('create-dialog').showModal();};
$('fill-example').onclick=()=>{const f=$('create-form');f.elements.title.value='文本分析演示';f.elements.text.value='hello world\nhello';};
for(const b of document.querySelectorAll('[data-close]')) b.onclick=()=>$(b.dataset.close).close();
$('create-form').addEventListener('submit',e=>{e.preventDefault(); const data=formData(e.currentTarget);execute(async()=>{const task=await api('/tasks','POST',data); $('create-dialog').close();state.offset=0;await refresh(task.id);notice(`任务 #${task.id} 创建成功。`);},'create-error');});
$('run-task').onclick=()=>execute(async()=>{const id=state.selected.id;try{await api(`/tasks/${id}/run`,'POST');notice('已提交执行，页面将自动刷新状态。');}catch(e){if(state.token)notice(e.message,true);}if(state.token)await refresh(id);});
$('rename-task').onclick=()=>{$('rename-form').elements.title.value=state.selected.title;$('rename-error').textContent='';$('rename-dialog').showModal();};
$('rename-form').addEventListener('submit',e=>{e.preventDefault();const data=formData(e.currentTarget);execute(async()=>{const id=state.selected.id;await api(`/tasks/${id}`,'PUT',data);$('rename-dialog').close();await refresh(id);notice('名称已修改。');},'rename-error');});
$('delete-task').onclick=()=>{if(!state.selected||!confirm(`确定删除任务 #${state.selected.id}？`))return;execute(async()=>{await api(`/tasks/${state.selected.id}`,'DELETE');await refresh(null);notice('任务已删除。');});};
$('user-form').addEventListener('submit',e=>{e.preventDefault();const data=formData(e.currentTarget);execute(async()=>{const user=await api('/users','POST',data);$('user-form').reset();notice(`用户 ${user.username} 已创建（${user.role}）。退出登录后可切换该账号。`);});});
setInterval(()=>{if(state.token&&!state.busy&&!document.querySelector('dialog[open]')&&state.tasks.some(t=>t.status==='queued')) execute(()=>refresh());},2500);
