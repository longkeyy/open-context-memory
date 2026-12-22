const el = id => document.getElementById(id);
const paths = {
  search: 'M17 10a7 7 0 11-14 0 7 7 0 0114 0ZM15 15l6 6',
  mail: 'M3 5h18v14H3z M3 6l9 7 9-7',
  lock: 'M5 10h14v11H5z M8 10V7a4 4 0 018 0v3 M12 15v2',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  eye: 'M2 12Q12 -3 22 12Q12 27 2 12z M15 12a3 3 0 11-6 0 3 3 0 016 0',
  copy: 'M9 9h12v12H9z M5 15H3V3h12v2',
  rotate: 'M3 11a9 9 0 0116-5l2 3m0-6v6h-6M21 13a9 9 0 01-16 5l-2-3m0 6v-6h6'
};
paths.hide = paths.eye + ' M3 3l18 18';
function icon(node,name) {
  node.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"><path d="'+paths[name]+'"/></svg>';
}
document.querySelectorAll('[data-icon]').forEach(n => icon(n,n.dataset.icon));
const eyes = document.querySelectorAll('[data-view]');
function reveal(button,show) {
  const id = button.dataset.view;
  el(id).type = show ? 'text' : 'password';
  button.ariaLabel = (show?'隐藏':'显示') + (id==='key'?'密钥':id==='confirm'?'确认密码':'密码');
  icon(button,show?'hide':'eye');
}
eyes.forEach(b => b.onclick = () => reveal(b,el(b.dataset.view).type==='password'));
function message(text='',error=false) {
  el('message').textContent = text;
  el('message').className = error?'error':'';
}
const consent = new URLSearchParams(location.search).get('consent');
let registering = consent===null;
let accountState = null;
let revision = 0;
function screen(account=null) {
  el('access').hidden = !!account;
  revision++;
  accountState = account;
  el('dialog').close();
  el('accept').onclick=null;
  el('dialog-copy').textContent='';
  el('logout').hidden = !account;
  el('dashboard').hidden = !account || consent!==null;
  el('consent').hidden = !account || consent===null;
  el('consent-detail').hidden = el('home').hidden = true;
  el('apps').replaceChildren();
  tab('keys');
  chips(el('key-scopes'), account?.scopes || []);
  el('address').textContent = account?.email || '';
  el('context').textContent = account?.context || '';
  el('url').textContent = location.origin;
  el('key').value = consent===null && account?.key || '';
  el('key').placeholder = '密钥已失效，请轮换';
  el('copy').disabled = !account?.key;
  el('password').value = el('confirm').value = '';
  eyes.forEach(b => reveal(b,false));
  el('title').textContent = registering ? '创建账号' : '登录账号';
  el('prompt').textContent = registering ? '已有账号？' : '还没有账号？';
  el('switch').textContent = registering ? '立即登录' : '立即注册';
  el('repeat').hidden = el('confirm').disabled = !registering;
  el('password').autocomplete = registering?'new-password':'current-password';
  el('submit').querySelector('span').textContent = registering?'注册':'登录';
  message();
  if (account && consent!==null) loadConsent(account);
}
async function request(action,body,method=body?'POST':'GET',signal) {
  const res = await fetch('/account/'+action,{
    method, signal, cache:'no-store',
    headers:{'X-OCM':'1','Content-Type':'application/json'},
    body:JSON.stringify(body)
  });
  const data = res.status===204 ? {} : await res.json();
  if (signal?.aborted) throw signal.reason;
  if (!res.ok) {
    if (res.status===401 && accountState) { registering=false; screen(); }
    throw Error(data.message || '请求失败，请重试');
  }
  return data;
}
async function perform(action,body) {
  message();
  const buttons = document.querySelectorAll('button');
  buttons.forEach(b=>b.disabled=true);
  try {
    const data = await request(action,body);
    if (action==='logout') {
      registering=false;
      el('email').value='';
      screen();
    } else {
      screen(data);
      if (action==='rotate') message('密钥已轮换，旧密钥已失效');
    }
  } catch (e) {
    message(e.message,true);
  } finally {
    buttons.forEach(b=>b.disabled=false);
    el('copy').disabled=!el('key').value;
  }
}
el('switch').onclick = () => { registering=!registering; screen(); };
el('form').onsubmit = event => {
  event.preventDefault();
  const body = {email:el('email').value.trim(), password:el('password').value};
  if (registering) {
    body.confirm = el('confirm').value;
    if (body.confirm!==body.password) return message('两次输入的密码不一致',true);
  }
  perform(registering?'register':'login',body);
};
el('logout').onclick = () => perform('logout',{});
el('rotate').onclick = () => {
  const available=accountState.allowedScopes || Object.keys(permissions);
  const selected=accountState.scopes?.length ? accountState.scopes : ['memory:read','memory:write'];
  confirmAction('轮换 API Key？','旧密钥将立即失效。请将使用它的客户端更新为新密钥。','确认轮换',available,selected,
    scopes=>perform('rotate',{scopes}));
};
el('cancel').onclick = () => el('dialog').close();

el('copy').onclick = async () => {
  try {
    await navigator.clipboard.writeText(el('key').value);
    message('密钥已复制');
  } catch {
    reveal(document.querySelector('[data-view=key]'),true);
    el('key').select();
    message('请手动复制已选中的密钥');
  }
};
window.addEventListener('pageshow',()=>request('me').then(screen).catch(e=>{
  screen();
  if(e.message!=='请先登录') message(e.message,true);
}));

const permissions = {
  'memory:read':['读取','检索记忆、查看文档和上下文（必选）'],
  'memory:write':['写入','保存新记忆和上传文档'],
  'memory:forget':['删除','遗忘或永久删除记忆']
};

function node(tag, text, style) {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (style) item.className = style;
  return item;
}

function chips(container, scopes) {
  container.replaceChildren();
  for (const scope of scopes) {
    if (!permissions[scope]) continue;
    container.append(node('span', permissions[scope][0], scope==='memory:forget' ? 'danger' : ''));
  }
  if (!scopes.length) container.textContent='未启用';
}

function options(container, available, selected) {
  container.querySelectorAll('label').forEach(label=>label.remove());
  for (const [scope,[name,detail]] of Object.entries(permissions)) {
    if (!available.includes(scope)) continue;
    const label = node('label');
    const input = node('input');
    input.type = 'checkbox';
    input.value = scope;
    input.disabled = scope==='memory:read';
    input.checked = input.disabled || selected.includes(scope);
    const info = node('span',name+'记忆',scope==='memory:forget'?'danger':'');
    info.append(node('small',detail));
    label.append(input,info);
    container.append(label);
  }
}

function checked(id) {
  return Array.from(el(id).querySelectorAll('input:checked'), input=>input.value);
}

function confirmAction(title, detail, action, available, selected, callback) {
  el('dialog-title').textContent=title;
  el('dialog-copy').textContent=detail;
  el('dialog-scopes').hidden=!available;
  options(el('dialog-scopes'),available || [],selected);
  el('accept').textContent=action;
  el('accept').classList.toggle('danger',!available);
  el('accept').onclick=()=>{
    el('dialog').close();
    callback(checked('dialog-scopes'));
  };
  el('dialog').showModal();
}

function tab(name) {
  revision++;
  clearMemories();
  for (const id of ['keys','memories','apps']) {
    el(id+'-tab').setAttribute('aria-pressed',String(name===id));
    el((id==='keys'?'key':id)+'-panel').hidden=name!==id;
  }
  document.querySelector('main').classList.toggle('browsing',name==='memories');
  message();
  reveal(document.querySelector('[data-view=key]'),false);
  if (name==='apps') loadApps();
  if (name==='memories') {
    el('memory-context').textContent=accountState.context;
    loadMemories();
  }
}
for (const id of ['keys','memories','apps']) el(id+'-tab').onclick=()=>tab(id);
el('refresh').onclick=()=>loadApps();

function application(app) {
  const card=node('article');
  const title=node('h2',app.name);
  title.dir='auto';
  const target=node('small','回调地址 '+app.redirectUri);
  const date=new Date(app.createdAt).toLocaleString('zh-CN',{dateStyle:'medium',timeStyle:'short'});
  const badges=node('span','','chips');
  chips(badges,app.scopes);
  const actions=node('div','','actions');
  if (app.scopes.length>1) {
    const edit=node('button','调整权限','edit');
    edit.onclick=()=>confirmAction('调整权限',app.name+' · 取消勾选即可缩小访问范围。增加权限需要重新授权。','保存权限',
      app.scopes,app.scopes,scopes=>update(app,scopes));
    actions.append(edit);
  }
  const revoke=node('button','撤销授权','danger revoke');
  revoke.onclick=()=>confirmAction('撤销授权？',app.name+' 将立即失去访问权限，已保存的记忆会保留。','确认撤销',
    null,[],()=>update(app,null));
  actions.append(revoke);
  card.append(title,target,node('small','访问资源 '+app.resource),node('small','授权时间 '+date),badges,actions);
  return card;
}

async function loadApps(notice='') {
  const current=++revision;
  const list=el('apps');
  list.replaceChildren(node('p','正在加载应用…'));
  message(notice);
  try {
    const {apps}=await request('apps');
    if (current!==revision) return;
    list.replaceChildren(...apps.map(application));
    if (!apps.length) {
      const info=node('p','','empty');
      info.append(node('strong','暂无已授权应用'),'通过 OAuth 连接的应用会显示在这里。');
      list.append(info);
    }
  } catch (error) {
    if (current===revision) list.replaceChildren(node('p','无法获取授权列表，请刷新重试。','empty'));
    message(error.message,true);
  }
}

async function update(app,scopes) {
  const current=++revision;
  el('apps-panel').inert=true;
  try {
    await request('apps/'+encodeURIComponent(app.id),scopes?{scopes}:undefined,scopes?'PUT':'DELETE');
    if (current===revision) await loadApps(scopes?'权限已更新':'授权已撤销');
  } catch (error) {
    message(error.message,true);
  } finally {
    el('apps-panel').inert=false;
  }
}

async function loadConsent(account) {
  const current=revision;
  el('consent-account').textContent=account.email;
  try {
    if (!/^[A-Za-z0-9_-]+$/.test(consent)) throw Error('无效的授权请求，请从应用重新连接');
    const path='consent/'+consent;
    const app=await request(path);
    if (current!==revision) return;
    el('client-name').textContent=app.name;
    el('client-target').textContent='回调地址 '+app.redirectUri;
    el('client-resource').textContent='访问资源 '+app.resource;
    options(el('consent-scopes'),app.scopes,app.scopes.filter(s=>s!=='memory:forget'));
    el('allow').onclick=()=>decide(path,true);
    el('deny').onclick=()=>decide(path,false);
    el('consent-detail').hidden=false;
  } catch (error) {
    el('home').hidden=false;
    message(error.message,true);
  }
}

async function decide(path,allow) {
  el('consent').inert=true;
  el('logout').disabled=true;
  try {
    const scopes=allow?checked('consent-scopes'):[];
    const {redirect}=await request(path,{allow,scopes});
    const target=new URL(redirect);
    if (!['http:','https:'].includes(target.protocol)) throw Error('回调地址无效');
    location.replace(target.href);
  } catch (error) {
    message(error.message,true);
    el('home').hidden=false;
  } finally {
    el('consent').inert=false;
    el('logout').disabled=false;
  }
}

const memoryTypes = new Map([
  ['', '全部'], ['attribute','属性'], ['relation','关系'], ['action','事件'],
  ['memory_chunk','原文'], ['entity','实体'], ['uncertainty','待确认']
]);
const categories = new Map([['identity','身份'],['knowledge','知识'],['context','上下文']]);
const memories = el('memories-panel');
const memoryList = el('memory-list');
const detail = el('memory-detail');
const search = el('memory-search');
const more = el('memory-more');
const narrow = matchMedia('(max-width: 800px)');
let kind='', cursor, timer, listController, detailController, selected;

function clearMemories() {
  clearTimeout(timer);
  listController?.abort();
  detailController?.abort();
  memories.classList.remove('reading');
  selected=null;
  detail.hidden=more.hidden=true;
  memoryList.replaceChildren();
  detail.replaceChildren();
  el('memory-status').textContent='';
  el('memory-count').textContent='';
  search.value=kind='';
  cursor=null;
}

function dateLabel(when,full=false) {
  const d=new Date(when);
  if (!when || isNaN(d)) return '时间未知';
  return d.toLocaleString('zh-CN',{dateStyle:'medium',timeStyle:full?'short':undefined});
}

function memoryMeta(item,full=false) {
  const meta=node('span','','memory-meta');
  const cat=categories.get(item.memoryCategory);
  meta.append(node('span',(memoryTypes.get(item.kind)||item.kind)+(full && cat?' · '+cat:'')),
              node('time',dateLabel(item.createdAt,full)));
  return meta;
}

function retry(container,reason,callback) {
  const button=node('button','重试');
  button.onclick=callback;
  container.replaceChildren(node('p',reason,'danger'),button);
}

function memoryButton(item) {
  const button=node('button','','memory-item');
  button.setAttribute('aria-controls','memory-detail');
  button.append(memoryMeta(item),node('strong',item.text),node('small',item.source||'来源未记录'));
  button.onclick=()=>openMemory(button,item.id,true);
  return button;
}

async function loadMemories(append=false,notice='') {
  clearTimeout(timer);
  listController?.abort();
  listController=new AbortController();
  const {signal}=listController;
  if (!append) {
    detailController?.abort();
    memories.classList.remove('reading');
    selected=null;
    detail.hidden=true;
    detail.replaceChildren();
    memoryList.replaceChildren(node('p','正在加载记忆…'));
    el('memory-count').textContent='';
  }
  const params=new URLSearchParams({limit:'15'});
  if (search.value.trim()) params.set('q',search.value.trim());
  if (kind) params.set('kind',kind);
  if (append) params.set('cursor',cursor);
  more.hidden=true;
  const status=el('memory-status');
  status.replaceChildren(append?'正在加载…':notice);
  for (const b of el('memory-filters').children) b.setAttribute('aria-pressed',String(b.dataset.kind===kind));
  try {
    const {items,page}=await request('memories?'+params,undefined,'GET',signal);
    if (signal.aborted) return;
    if (!append) memoryList.replaceChildren();
    memoryList.append(...items.map(memoryButton));
    cursor=page.nextCursor;
    more.hidden=!cursor;
    status.replaceChildren(notice);
    const count=memoryList.childElementCount;
    el('memory-count').textContent=page.totalSize==null?'已加载 '+count+' 条':'共 '+page.totalSize+' 条';
    if (!count) {
      const filtered=kind||search.value.trim();
      const empty=node('p','','blank');
      empty.append(node('strong',filtered?'没有匹配的记忆':'还没有记忆'),
        filtered?'请换个关键词或筛选条件。':'通过 MCP 或 REST API 保存记忆后，就可以在这里查看。');
      memoryList.append(empty);
    } else if (!append && !narrow.matches) {
      openMemory(memoryList.firstElementChild,items[0].id,false);
    } else if (append && items.length) {
      memoryList.children[count-items.length].focus({preventScroll:true});
    }
  } catch (error) {
    if (!signal.aborted) retry(append?status:memoryList,'加载失败，请稍后重试。',()=>loadMemories(append));
  }
}

async function openMemory(button,id,focus) {
  detailController?.abort();
  detailController=new AbortController();
  const {signal}=detailController;
  selected?.removeAttribute('aria-current');
  selected=button;
  button.setAttribute('aria-current','true');
  memories.classList.toggle('reading',focus && narrow.matches);
  detail.hidden=false;
  detail.replaceChildren(node('p','正在加载详情…'));
  if (focus) {
    detail.focus({preventScroll:true});
    if (narrow.matches) el('memory-back').scrollIntoView({block:'start'});
    else detail.scrollIntoView({block:'nearest'});
  }
  try {
    const item=await request('memories/'+encodeURIComponent(id),undefined,'GET',signal);
    if (!signal.aborted) renderMemory(item);
  } catch (error) {
    if (!signal.aborted) retry(detail,'暂时无法获取详情。',()=>openMemory(button,id,true));
  }
}

function renderMemory(item) {
  detail.replaceChildren(memoryMeta(item,true),node('h2',item.text),node('h3','来源与原文'));
  if (item.original) detail.append(node('blockquote',item.original));
  else detail.append(node('p','没有可查看的原文。'));
  detail.append(node('small',item.source||'来源未记录'));
  if (item.history?.length) {
    const timeline=node('ol');
    for (const row of [item,...item.history]) {
      const li=node('li');
      li.append(node('time',dateLabel(row.createdAt,true)),node('span',row.text));
      timeline.append(li);
    }
    detail.append(node('h3','变更历史'),timeline);
  }
  if (item.relations?.length) {
    const edges=node('ul','','edges');
    for (const {from,label,to} of item.relations) {
      const edge=node('li');
      edge.append(node('span',from),node('small',label+' →'),node('span',to));
      edges.append(edge);
    }
    detail.append(node('h3','关联实体'),edges);
  }
  if (accountState.allowedScopes?.includes('memory:forget')) {
    const remove=node('button','删除记忆','danger');
    remove.id='memory-delete';
    remove.onclick=()=>{
      const note='将移除当前记忆、依赖它的派生记忆及同一属性的旧版本。会话和原始文档会保留，原文仍可能被检索到。';
      confirmAction('删除这条记忆？',note,'确认删除',null,[],()=>deleteMemory(item.id,remove));
    };
    detail.append(remove);
  }
}

async function deleteMemory(id,button) {
  const current=revision;
  button.disabled=true;
  try {
    await request('memories/'+encodeURIComponent(id),undefined,'DELETE');
    if (current===revision) loadMemories(false,'记忆已删除');
  } catch (error) {
    if (current===revision) {
      el('memory-status').textContent=error.message || '删除失败，请重试。';
      button.disabled=false;
    }
  }
}

for (const [value,label] of memoryTypes) {
  const b=node('button',label);
  b.dataset.kind=value;
  b.onclick=()=>{kind=value;loadMemories()};
  el('memory-filters').append(b);
}
search.oninput=()=>{
  clearTimeout(timer);
  listController?.abort();
  more.hidden=true;
  timer=setTimeout(()=>loadMemories(),250);
};
more.onclick=()=>loadMemories(true);
el('memory-refresh').onclick=()=>loadMemories();
el('memory-back').onclick=()=>{
  memories.classList.remove('reading');
  selected?.focus();
};
memories.onkeydown=event=>{
  if (event.key==='Escape' && narrow.matches && memories.classList.contains('reading')) el('memory-back').click();
};
narrow.onchange=()=>{
  memories.classList.remove('reading');
  if (!narrow.matches && !selected) memoryList.querySelector('button.memory-item')?.click();
};
