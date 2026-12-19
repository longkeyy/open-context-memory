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
let registering = true;
function screen(account=null) {
  el('access').hidden = !!account;
  el('dashboard').hidden = el('logout').hidden = !account;
  el('address').textContent = account?.email || '';
  el('context').textContent = account?.context || '';
  el('url').textContent = location.origin;
  el('key').value = account?.key || '';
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
}
async function request(action,body) {
  const res = await fetch('/account/'+action,{
    method:body?'POST':'GET', cache:'no-store',
    headers:{'X-OCM':'1','Content-Type':'application/json'},
    body:JSON.stringify(body)
  });
  const data = await res.json();
  if (!res.ok) {
    if (res.status===401 && action!=='login') screen();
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
el('rotate').onclick = () => el('dialog').showModal();
el('cancel').onclick = () => el('dialog').close();
el('accept').onclick = () => { el('dialog').close(); perform('rotate',{}); };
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
