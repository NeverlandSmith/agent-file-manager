'use strict';

const $ = id => document.getElementById(id);
const icons = {
  tune: 'M3 6h4m4 0h10M3 18h10m4 0h4M9 4a2 2 0 1 0 0 4 2 2 0 1 0 0-4M15 16a2 2 0 1 0 0 4 2 2 0 1 0 0-4',
  scan: 'M3 9V5q0-2 2-2h4m6 0h4q2 0 2 2v4m0 6v4q0 2-2 2h-4m-6 0H5q-2 0-2-2v-4M3 12h18',
  disc: 'M4 5h16l2 9v5H2v-5zM2 14h20m-5 2.5h1m-13 0h3',
  clock: 'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M12 7v5l3 2',
  refresh: 'M3 11a9 9 0 1 1 2 7M3 5v6h6',
  save: 'M4 3h12l5 5v13H3V3zM8 3v6h8V3M7 21v-7h10v7',
  folder: 'M2 7V5h8l2 2h10v13H2zM2 10h20',
  branch: 'M5 3v14q0 2 2 2h4M5 8h6m2-3h8v6h-8zm0 11h8v6h-8z',
  stack: 'm12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5',
  plus: 'M12 5v14M5 12h14', power: 'M12 2v10m-5-7a9 9 0 1 0 10 0',
  trash: 'M3 6h18m-13 0V3h8v3M5 6l1 15h12l1-15M10 10v7m4-7v7',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  file: 'M5 2h9l5 5v15H5zM14 2v6h5M9 12h6m-6 4h4'
};
function svg(tag, attrs) {
  const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);
  return n;
}
function icon(name) {
  const n = svg('svg', {viewBox:'0 0 24 24', 'aria-hidden':'true', fill:'none', stroke:'currentColor',
    'stroke-width':'1.8', 'stroke-linecap':'round', 'stroke-linejoin':'round'});
  n.append(svg('path', {d:icons[name]}));
  return n;
}
function folder(color=0) {
  const palette = [['#307ecc','#69b8fd'],['#0c856d','#4bc9a6'],['#c48d26','#f1bf5b']][color];
  const node = svg('svg', {viewBox:'0 0 24 20','aria-hidden':'true'});
  node.append(svg('path',{fill:palette[0],d:'M1 3Q1 1 3 1h6l2 2h10q2 0 2 2v12H1Z'}),
    svg('rect',{x:2,y:5,width:20,height:12,rx:2,fill:'white'}),
    svg('rect',{x:1,y:6,width:22,height:13,rx:2,fill:palette[1]}));
  return node;
}
function element(tag, cls='', text='') {
  const n = document.createElement(tag);
  n.className = cls;
  n.textContent = text;
  return n;
}
document.querySelectorAll('[data-icon]').forEach(n=>n.append(icon(n.dataset.icon)));
const key = location.hash.slice(1) || sessionStorage.getItem('key');
if (key) sessionStorage.setItem('key', key);
history.replaceState(null, '', '/');
let state, dirty=false, batch='', selected=0, busy=false, toastTimer, plan, space, job;
const pathFields = [['downloads','来源目录'],['archive','归档目录'],['recovery','恢复目录']];
const fields = ['pattern','project','category','topic'];
const titles = ['文件名匹配','项目','分类','内容简述'];
const samples = [['*海风*','01 海风','01 结构设计','外壳数模'],['*萤火*','02 萤火','02 光源选型','灯板图纸']];
function visiblePath(name) {
  if (!state?.demo || !name) return name;
  const root=state.config.downloads.split('/').slice(0,-1).join('/');
  return name.startsWith(root+'/')?'演示目录'+name.slice(root.length):name;
}
const basename = s => s.split('/').filter(Boolean).pop() || '';
function toast(msg) {
  clearTimeout(toastTimer);
  $('toast').textContent = msg;
  $('toast').hidden = !msg;
  if (msg) toastTimer = setTimeout(()=>toast(''),3500);
}
async function rpc(op, body={}) {
  const response = await fetch('/api',{method:'POST',headers:{'X-Panel-Key':key,'Content-Type':'application/json'},
    body: JSON.stringify({op,revision:state?.revision,...body})});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '操作未完成');
  return result;
}
async function handle(fn) {
  if (busy) return;
  busy = true;
  $('notice').hidden = true;
  const timer = setTimeout(()=>toast('正在处理，请稍候…'),400);
  try {
    await fn();
  } catch (error) {
    toast('');
    $('notice').textContent = error instanceof TypeError && !navigator.onLine ?
      '本地连接中断，请重新打开面板。' : error.message;
    $('notice').hidden = false;
    window.scrollTo(0,0);
  } finally {
    clearTimeout(timer);
    if ($('toast')?.textContent.includes('正在处理')) toast('');
    busy=false;
  }
}
function ask(title, text, label, danger=false) {
  $('question').textContent=title;
  $('reason').textContent=text;
  $('accept').textContent=label;
  $('accept').className=danger?'danger':'primary';
  const d=$('dialog');
  d.returnValue='';
  d.showModal();
  return new Promise(resolve=>d.onclose=()=>resolve(d.returnValue==='ok'));
}
function bind(id, fn) { $(id).onclick=()=>handle(fn); }
function dirtyState(value) {
  dirty=value;
  $('saved').textContent = dirty?'有尚未保存的更改':state.revision?'已载入本机配置':'首次使用，保存后生效';
  drawTree();
}
function addRule(values=[]) {
  const row=element('div','rule');
  fields.forEach((field,i)=>{
    const label=element('label');
    label.dataset.name=titles[i];
    const input=element('input');
    input.setAttribute('aria-label',titles[i]);
    input.value=values[i]||'';
    input.placeholder=samples[0][i];
    input.required=true;
    if (i===1 || i===2) input.pattern='[0-9]{2} .+';
    label.append(input);
    row.append(label);
  });
  const remove=element('button','icon');
  remove.type='button';
  remove.setAttribute('aria-label','移除此规则');
  const glyph=element('i');
  glyph.dataset.icon='trash';
  glyph.append(icon('trash'));
  remove.append(glyph);
  remove.onclick=()=>{row.remove();selected=0;dirtyState(true);};
  row.onfocusin=()=>{selected=Array.from($('rows').children).indexOf(row);drawTree();};
  row.append(remove);
  $('rows').append(row);
  return row;
}
function rules() {
  return Array.from($('rows').children, row=>Object.fromEntries(
    Array.from(row.querySelectorAll('input'),(input,i)=>[fields[i],input.value.trim()])));
}
function drawTree() {
  const list=rules();
  $('count').textContent=list.length;
  $('noRules').hidden=!!list.length;
  $('emptyRules').textContent=$('archive_unmatched').checked?'当前无规则，独立文件将纳入待归类流程。':'当前没有规则，文件会保留原位。';
  const rule=list[selected] || list[0] || {};
  const [year,month,day]=state.today.split('-');
  const date=$('date_format').value.replace('%Y',year).replace('%y',year.slice(-2)).replace('%m',month).replace('%d',day);
  const data={project:rule.project||'01 海风',category:rule.category||'01 结构设计',topic:rule.topic||'外壳数模',date};
  const pieces=$('layout').value.split('/').slice(0,5).map(p=>p.replace(/\{(date|project|category|topic)\}/g,(_,k)=>data[k]));
  const names=[basename($('archive').value)||'归档目录',...pieces];
  $('level').textContent=names.length+' 级目录';
  const pattern=rule.pattern||'*海风*';
  const leaf=pattern.includes('*')?pattern.replace('*','').replaceAll('*','样本').replaceAll('?','1'):pattern;
  names.push(leaf.includes('.')?leaf:leaf+'.step');
  $('tree').replaceChildren(...names.map((name,i)=>{
    const file=i===names.length-1;
    const n=element('div','node depth'+i+(file?' leaf':i===names.length-2?' last':''));
    n.append(file?icon('file'):folder(i===names.length-2?1:0),element('span','',name));
    n.title=name;
    return n;
  }));
  $('treeNote').textContent=(list.length?'第 '+(selected+1)+' 条规则':'示例路径')+' · 文件名为示意，日期按北京时间换算';
}
function render(data) {
  state=data;
  const cfg=state.config;
  $('mode').textContent=state.demo?'隔离演示':'本机运行';
  $('version').textContent='Agent File Manager  /  v'+state.version;
  if (state.demo) $('intro').textContent='演示模式 · 仅处理临时样本，退出服务后自动清理。';
  $('locations').replaceChildren();
  pathFields.forEach(([name,title],i)=>{
    const row=element('div','path'), label=element('label','',title), wrap=element('div','field');
    const input=element('input');
    input.value=visiblePath(cfg[name]);
    input.readOnly=data.demo;
    input.id=label.htmlFor=name;
    input.title=input.value;
    input.required=true;
    wrap.append(folder(i),input);
    const pick=element('button','sort','选择');
    pick.type='button';
    pick.setAttribute('aria-label','选择'+title);
    pick.disabled=data.demo;
    pick.onclick=()=>handle(async()=>{
      const p=(await rpc('choose')).path;
      if (p) { input.title=input.value=p; dirtyState(true); }
    });
    row.append(label,wrap,pick);
    $('locations').append(row);
  });
  $('rows').replaceChildren();
  cfg.rules.forEach(r=>addRule(fields.map(f=>r[f])));
  selected=0;
  for (const k of ['date_format','layout','min_age','retention_days']) $(k).value=cfg[k];
  $('preset').value=cfg.layout;
  if (!$('preset').value) $('preset').value='custom';
  $('custom').hidden=$('preset').value!=='custom';
  $('originals').readOnly=data.demo;
  $('originals').value=cfg.originals.join('\n');
  $('archive_unmatched').checked=cfg.archive_unmatched;
  dirtyState(false);
}
async function save() {
  if (!$('editor').reportValidity()) return false;
  const cfg={...state.config, rules:rules(), layout:$('layout').value.trim(), date_format:$('date_format').value,
    retention_days:Number($('retention_days').value),min_age:Number($('min_age').value),
    originals:$('originals').value.split('\n').map(p=>p.trim()).filter(Boolean),
    archive_unmatched:$('archive_unmatched').checked};
  if (!state.demo) pathFields.forEach(([k])=>cfg[k]=$(k).value.trim());
  if (state.revision && pathFields.some(([k])=>cfg[k]!==state.config[k]) &&
      !await ask('切换管理目录？','切换后不会迁移旧归档和恢复记录。请保留原路径，以便撤回之前的批次。','保存新路径')) return false;
  if (cfg.archive_unmatched && !state.config.archive_unmatched &&
      !await ask('纳入未匹配文件？','无匹配和匹配多条规则的文件也会进入整理计划。','允许纳入')) return false;
  $('editor').inert=true;
  try { render(await rpc('save',{config:cfg})); }
  finally { $('editor').inert=false; }
  toast(state.backup?'已保存，旧版配置备份于 '+state.backup:'配置已保存');
  return true;
}
$('preset').onchange=()=>{
  $('custom').hidden=$('preset').value!=='custom';
  if ($('custom').hidden) $('layout').value=$('preset').value;
  drawTree();
};
$('editor').oninput=()=>dirtyState(true);
$('editor').onsubmit=e=>{e.preventDefault();handle(async()=>{if (await save()) await tab('plan');});};
$('add').onclick=()=>{addRule().querySelector('input').focus();dirtyState(true);};
$('example').onclick=()=>{samples.forEach(r=>addRule(r));dirtyState(true);};
bind('save',save);
bind('reload',async()=>{
  if (!dirty || await ask('重新载入配置？','将放弃本页尚未保存的编辑。','重新载入')) render(await rpc('state'));
});

function metrics(items) {
  const grid=element('div','metrics');
  for (const [label,value,note] of items) {
    const block=element('article','metric');
    block.append(element('p','',label),element('strong','',value),element('span','hint',note));
    grid.append(block);
  }
  return grid;
}
function table(title, headings, rows, empty) {
  const section=element('article','reports');
  section.append(element('h2','',title));
  if (!rows.length) {
    section.append(element('p','hint',empty));
    return section;
  }
  const t=element('table'), head=element('tr');
  headings.forEach(h=>head.append(element('th','',h)));
  t.createTHead().append(head);
  const body=t.createTBody();
  for (const [name,label,reason,skip,extra] of rows) {
    const tr=element('tr'), cell=element('td','',name), status=element('td');
    if (extra) cell.append(element('p','',extra));
    status.append(element('span','tag'+(skip?' keep':''),label));
    tr.append(cell,status,element('td','',reason));
    body.append(tr);
  }
  section.append(t);
  return section;
}
async function loadPlan() {
  const root=$('planResult');
  root.replaceChildren();
  $('apply').disabled=true;
  plan=await rpc('plan');
  const list=plan.actions.filter(a=>a.op!=='root');
  const duplicates=list.filter(a=>['duplicate','reference'].includes(a.op)).length;
  $('apply').disabled=!list.length;
  $('apply').textContent=list.length?'执行整理（'+list.length+'）':'暂无待整理文件';
  root.append(metrics([['待整理文件',list.length,'不含新增的归档目录入口'],
    ['复用原件',duplicates,'相同内容的下载副本暂存于恢复区'],
    ['保持原位',plan.skipped.length,'未命中规则、正在使用或跳过的项目']]));
  const notes=[...plan.warnings,...plan.broken_links.map(p=>'失效链接 '+p),
               ...plan.version_hints.map(v=>'版本线索 '+v.map(basename).join('  /  '))];
  if (notes.length) root.append(element('p','warning',notes.join('\n')));
  const names={archive:'归档',reference:'复用原件',duplicate:'暂存副本',retire:'移出旧版',old_download:'暂存旧版',root:'创建入口'};
  const rows=plan.actions.map(a=>{
    const old=['retire','old_download'].includes(a.op);
    const target=old?'恢复区 / 已替换旧版 · 旧入口仍指向旧件 · 终版 '+visiblePath(a.keeper):visiblePath(a.target||a.keeper);
    return [basename(a.path), names[a.op], [target,a.op==='reference'?visiblePath(a.row[8]):'',a.reason].filter(Boolean).join(' · '),
      false,visiblePath(a.path)];
  });
  rows.push(...plan.skipped.map(s=>[basename(s.path),'保持原位',s.reason,true,visiblePath(s.path)]));
  root.append(table('文件去向',['来源','操作','目标或原因'],rows,'没有待处理的文件。'));
}
bind('replan',loadPlan);
bind('apply',async()=>{
  if (!await ask('执行已预览的整理？','文件将按列表移动并保留符号链接。链接会直接打开原件。检测到计划变化时将停止。','确认整理')) return;
  $('apply').disabled=true;
  const data=await rpc('apply',{plan_id:plan.plan_id});
  batch=data.batch;
  $('receipt').hidden=!batch;
  $('receiptText').textContent='已整理 · 批次 '+batch;
  await loadPlan();
});
bind('undo',async()=>{
  await rpc('check',{batch});
  if (!await ask('撤回这次整理？','已检查批次 '+batch+'。撤回将恢复整理前的文件和索引。','撤回整理')) return;
  await rpc('undo',{batch});
  $('receipt').hidden=true;
  toast('已撤回本次整理');
  await loadPlan();
});
function bytes(n) {
  const units=['B','KB','MB','GB','TB'];
  let i=0;
  while (n>=1000 && i<4) {i++;n/=1000;}
  return n.toLocaleString('zh-CN',{maximumFractionDigits:2})+' '+units[i];
}
function meter(title, parts, note) {
  const area=element('article','reports');
  area.append(element('h2','',title));
  const body=element('div','meter'), legend=element('div','legend');
  const sum=parts.reduce((a,b)=>a+b[1],0);
  const ring=svg('svg',{viewBox:'0 0 100 100','aria-hidden':'true'});
  function arc(color,percent,offset) {
    ring.append(svg('circle',{cx:50,cy:50,r:40,fill:'none',stroke:color,'stroke-width':13,
      transform:'rotate(-90 50 50)',pathLength:100,'stroke-dasharray':percent+' '+(100-percent),'stroke-dashoffset':-offset}));
  }
  arc('#ecf0ef',100,0);
  let offset=0;
  parts.forEach(([name,size],i)=>{
    const pct=sum?100*size/sum:0;
    if (pct) arc(['#128169','#d89b38','#91a9ba'][i],pct,offset);
    offset+=pct;
    const row=element('div','bar-key');
    row.append(element('i','key'+i),element('span','',name),element('strong','',bytes(size)));
    legend.append(row);
  });
  body.append(ring,legend);
  area.append(body,element('p','hint',note));
  return area;
}
async function loadSpace() {
  const root=$('storage');
  root.replaceChildren();
  $('clean').disabled=true;
  space=await rpc('space');
  const s=space;
  $('clean').disabled=!s.eligible_count || state.demo;
  root.append(metrics([['本地卷可用',bytes(s.free_bytes),'总容量 '+bytes(s.total_bytes)],
    ['恢复区占用',bytes(s.recovery_bytes),'逻辑大小 · 保留期 '+s.retention_days+' 天'],
    ['可移入废纸篓',bytes(s.eligible_bytes),s.eligible_count+' 份符合条件 · '+s.protected_count+' 份受保护']]));
  const grid=element('div','grid');
  grid.append(meter('恢复区构成',[['重复副本',s.duplicate_bytes],['已替换旧版',s.history_bytes],['索引与其他',s.other_bytes]],
    '旧版、照片和无法核实的副本不会被清理。可在归档设置中修改保留期。'));
  const stats=element('article','reports');
  stats.append(element('h2','','归档与来源目录'));
  for (const [name,value] of [['归档文件及索引',bytes(s.archive_bytes)],['来源重复组',s.duplicate_groups+' 组'],['潜在重复内容',bytes(s.potential_bytes)]]) {
    const row=element('p','bar-key hint',name);
    row.append(element('strong','',value));
    stats.append(row);
  }
  stats.append(element('p','hint','副本移入废纸篓后仍占用磁盘。文件逻辑大小与最终释放空间可能不同。'));
  grid.append(stats);
  root.append(grid);
  if (s.warnings.length) root.append(element('p','warning',s.warnings.join('\n')));
  if (state.demo) root.append(element('p','hint','演示模式禁用废纸篓操作。'));
  root.append(table('恢复区重复副本',['文件与大小','状态','原因及原件'],s.items.map(i=>[basename(i.path),
    i.eligible?'可移入':'受保护',[i.reason,visiblePath(i.keeper)].filter(Boolean).join(' · '),!i.eligible,
    bytes(i.size)+' · '+i.batch]),'恢复区目前没有重复副本。'));
}
bind('refreshSpace',loadSpace);
bind('clean',async()=>{
  if (!await ask('将 '+space.eligible_count+' 份副本移入废纸篓？','涉及 '+bytes(space.eligible_bytes)+'。移入后需先放回副本才能整批撤回。清空后该批次无法完整撤回，也可能影响更早的批次。程序不会自动清空废纸篓。','移入废纸篓',true)) return;
  $('clean').disabled=true;
  const result=await rpc('clean',{plan_id:space.plan_id});
  toast(result.status+' · '+bytes(result.moved_bytes));
  await loadSpace();
});
async function loadJob() {
  job=state.demo?{at:'09:00',mode:'preview'}:await rpc('schedule-status');
  $('at').value=job.at;
  $('jobMode').value=job.mode;
  $('at').disabled=$('jobMode').disabled=!!job.enabled;
  $('toggleJob').disabled=!!(state.demo||job.conflict||(!job.enabled && !job.installed));
  $('toggleJob').textContent=job.enabled?'停用每日任务':'启用每日任务';
  $('jobStatus').textContent=job.conflict?'存在冲突':job.paused?'已暂停':job.enabled?'已启用':'未启用';
  $('scheduleHint').textContent=state.demo?'演示模式不会注册系统任务。':job.conflict?'已有同名任务，不能覆盖。':
    job.paused?'配置或安装已变化，请停用后重新启用。':job.enabled?'当前任务使用 '+job.config:
    job.installed?'请选择运行时间。请勿让多个任务同时管理相同文件夹。':'请先运行 install.command 安装到本机用户目录。';
  $('last').textContent=job.last?'最近运行 '+job.last.time+' · '+job.last.status+' · '+job.last.files+' 份文件':'';
}
bind('toggleJob',async()=>{
  const on=!job.enabled, mode=$('jobMode').value, at=$('at').value;
  if (on && !$('at').reportValidity()) return;
  if (!await ask(on?'启用本机每日任务？':'停用本机每日任务？',on?'每天 '+at+' '+(mode==='preview'?'仅预览，不修改文件。':'自动按当前配置整理匹配项并移动文件。')+'请确认没有其他任务管理同一目录。':'仅停用本程序创建的每日任务。',on?'确认启用':'确认停用')) return;
  await rpc(on?'schedule-on':'schedule-off',{at,mode});
  await loadJob();
});
async function tab(name) {
  if (name!=='config' && (dirty || !state.revision)) {
    if (!await ask('需要先保存配置','查看此页需要使用已保存的项目规则。保存配置不会执行整理。','保存并继续') || !await save()) return;
  }
  document.querySelectorAll('nav button').forEach(b=>{
    const active=b.dataset.tab===name;
    $(b.dataset.tab).hidden=!active;
    if (active) b.setAttribute('aria-current','page'); else b.removeAttribute('aria-current');
  });
  window.scrollTo(0,0);
  if (name==='plan') await loadPlan();
  if (name==='space') await loadSpace();
  if (name==='schedule') await loadJob();
}
document.querySelectorAll('nav button').forEach(b=>bindTab(b));
function bindTab(button) {button.onclick=()=>handle(()=>tab(button.dataset.tab));}
bind('quit',async()=>{
  if (!await ask('关闭面板服务？','尚未保存的更改会丢失。已保存的本机配置不受影响。','关闭服务')) return;
  await rpc('quit');
  dirty=false;
  clearTimeout(toastTimer);
  sessionStorage.removeItem('key');
  document.body.replaceChildren(element('article','','服务已关闭，可以关闭此页面。'));
});
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
handle(async()=>render(await rpc('state')));
