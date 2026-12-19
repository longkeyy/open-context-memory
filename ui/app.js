const el = id => document.getElementById(id);
const paths = {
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
  el('logout').hidden = !account;
  el('dashboard').hidden = !account || consent!==null;
  el('consent').hidden = !account || consent===null;
  el('consent-detail').hidden = el('home').hidden = true;
  el('apps').replaceChildren();
  tab(false);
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
async function request(action,body,method=body?'POST':'GET') {
  const res = await fetch('/account/'+action,{
    method, cache:'no-store',
    headers:{'X-OCM':'1','Content-Type':'application/json'},
    body:JSON.stringify(body)
  });
  const data = await res.json();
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

function tab(apps) {
  el('keys-tab').setAttribute('aria-pressed',String(!apps));
  el('apps-tab').setAttribute('aria-pressed',String(apps));
  el('key-panel').hidden=apps;
  el('apps-panel').hidden=!apps;
  message();
  if (apps) {
    reveal(document.querySelector('[data-view=key]'),false);
    loadApps();
  }
}
el('keys-tab').onclick=()=>tab(false);
el('apps-tab').onclick=()=>tab(true);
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
