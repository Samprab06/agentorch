'use strict';
const $ = id => document.getElementById(id);
const node = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};
let state, pending = false, submit, busy = false;
const age = seconds => seconds < 60 ? 'just now' : seconds < 3600 ?
  Math.floor(seconds / 60) + 'm ago' : seconds < 86400 ?
  Math.floor(seconds / 3600) + 'h ago' : Math.floor(seconds / 86400) + 'd ago';
const ago = t => age(Date.now() / 1000 - t);
function reset(t) {
  if (!t) return 'no reset time';
  const mins = Math.ceil((t - Date.now()/1000)/60);
  return mins <= 0 ? 'reset due' : 'resets in ' + (mins < 60 ? mins + 'm' :
    mins < 1440 ? Math.floor(mins/60)+'h '+mins%60+'m' : Math.floor(mins/1440)+'d '+Math.floor(mins%1440/60)+'h');
}
function error(text) {
  $('message').hidden = !text;
  $('message').textContent = text;
}
async function api(path, body) {
  const headers = {'X-AgentOrch':'dashboard'};
  const options = {headers, signal: AbortSignal.timeout(60000)};
  if (body) {
    headers['Content-Type'] = 'application/json';
    Object.assign(options, {method:'POST', body: JSON.stringify(body)});
  }
  const response = await fetch('/api/' + path, options);
  const value = await response.json();
  if (!response.ok) throw Error(value.error || 'Request failed');
  return value;
}
function badge(label, tone) {return node('span','badge '+tone,label);}
function link(text, path, cls='item') {
  const a = node(state.demo ? 'span' : 'a', cls, text);
  if (!state.demo) {
    a.href = 'https://github.com/' + state.repo + '/' + path;
    a.target = '_blank';
    a.rel = 'noreferrer';
  }
  return a;
}
function card(person, index) {
  const c = node('article','card');
  const header = node('div','row');
  const name = node('span','name',person.login+(person.login===state.me?' (you)':''));
  name.title = person.login;
  header.append(node('span','avatar c'+index%4,person.login.slice(0,2).toUpperCase()),
    name,node('span','spacer'),badge(person.status, {available:'good',busy:'warn'}[person.status] || ''));
  c.append(header);
  if (person.laptop) c.append(node('p','metric','BanyanCode · '+(person.laptop.busy?'working':'online')+
    ' · '+(person.laptop.services.join(', ')||'waiting for quota')));
  if (!Object.keys(person.meters).length) c.append(node('p','metric','No usage reported yet.'));
  for (const [service, meter] of Object.entries(person.meters)) {
    const tight = meter.windows.reduce((a,b) => a.used>b.used?a:b);
    const left = Math.round((100-tight.used)*10)/10;
    const m = node('div','metric '+(meter.stale?'stale':left<=5?'out':left<=30?'low':'full'));
    const row = node('div','row');
    row.append(node('b','',service),node('span','spacer'),node('strong','',meter.stale?'Stale':left+'%'));
    const progress = node('progress');
    progress.max = 100;
    progress.value = left;
    progress.setAttribute('aria-label',service+' last reported remaining');
    const detail = node('details');
    detail.dataset.key = person.login+'/'+service;
    const text = (meter.auto ? 'Auto' : 'Manual')+' · '+ago(meter.at);
    detail.append(node('summary','',text+(tight.reset?' · '+reset(tight.reset):'')));
    for (const w of meter.windows) {
      detail.append(node('div','',w.name+' · '+w.used+'% used · '+reset(w.reset)));
    }
    m.append(row,progress,detail);
    c.append(m);
  }
  return c;
}
function owners(selected, auto=false) {
  const select = node('select');
  select.name = 'owner';
  select.add(new Option('Unassigned',''));
  if (auto) select.add(new Option('BanyanCode · auto route',':laptop'));
  if (auto && state.recommended) select.add(new Option('Auto · '+state.recommended,':auto'));
  for (const p of state.people) select.add(new Option(p.login,p.login));
  if (selected && ![...select.options].some(o=>o.value===selected)) select.add(new Option(selected,selected));
  select.value = selected;
  return select;
}
function tasks() {
  const filter = $('filter').value;
  const rows = state.tasks.filter(t => filter==='all'||(filter==='mine'?t.owners.includes(state.me):!t.owners.length));
  $('count').textContent = rows.length;
  $('tasks').replaceChildren();
  if (!rows.length) $('tasks').append(node('p','empty','No open tasks in this view.'));
  for (const t of rows) {
    const r = node('div','row task');
    if (!t.worker) {
      const done = node('button','done','✓');
      done.setAttribute('aria-label','Complete '+t.title);
      done.onclick = () => dialog('Complete task?', [node('p','','#'+t.id+' · '+t.title)],
        'Close issue',()=>({action:'complete',id:t.id,previous:t.owners}));
      r.append(done);
    }
    r.append(node('span','number','#'+t.id),link(t.title,'issues/'+t.id));
    if (t.worker) {
      if (t.pr) r.append(link('PR #'+t.pr,'pull/'+t.pr,'number'));
      r.append(badge((t.laptop||'Worker')+' · '+t.worker,t.worker==='failed'?'bad':t.worker==='passed'?'good':''));
    }
    else {
      const select = owners(t.owners.join(', '));
      select.setAttribute('aria-label','Assign #'+t.id);
      select.onchange = async () => {
        const owner = select.value;
        if (t.owners.length>1 && !confirm('Replace all current owners?')) {
          select.value = t.owners.join(', ');
          return;
        }
        select.disabled = true;
        try {await change({action:'assign',id:t.id,previous:t.owners,owner});}
        catch (e) {error(e.message); tasks();}
      };
      r.append(select);
    }
    $('tasks').append(r);
  }
}
function paint() {
  const open = [...document.querySelectorAll('details[open]')].map(d=>d.dataset.key);
  $('people').replaceChildren(...state.people.map(card));
  for (const d of document.querySelectorAll('details')) d.open = open.includes(d.dataset.key);
  $('repo').textContent = state.repo;
  $('sync').textContent = (state.demo?'Demo · ':'Synced · ')+ago(state.at);
  $('summary').textContent = (state.demo?'Offline demo · ':'') + state.people.length +
    ' teammates · '+state.tasks.filter(t=>!t.owners.length&&!t.worker).length+' unassigned · '+
    (state.recommended?'Next available: '+state.recommended:'No fresh capacity');
  $('foot').textContent = state.demo?'Sample data only. All changes disappear when this demo stops.':
    'Signed in as '+state.me+' · Usage visible to readers of '+state.team+' · Tasks in '+state.repo+' · Updates every 30s';
  tasks();
  $('runs').replaceChildren();
  if (!state.qa.length) $('runs').append(node('p','empty',state.warning || 'No runs yet.'));
  for (const q of state.qa) {
    const r = node('div','row run');
    const a = link(q.branch || 'Workflow','actions/runs/'+q.id);
    a.append(node('span','mono',q.sha+' · '+ago(Date.parse(q.at)/1000)));
    const text = {in_progress:'Running',success:'Passed',failure:'Failed',queued:'Queued'}[q.status] || q.status;
    r.append(a,node('span','spacer'),badge(text, q.status==='success'?'good':q.status==='failure'?'bad':'warn'));
    $('runs').append(r);
  }
  $('run').disabled = !!state.warning;
  $('qaNote').textContent = state.demo?'Demo runs simulate the queue. No workflow starts.':
    'Automatic on pull requests and '+state.branch+' pushes. Open a run for the report.';
  const warnings = [];
  if(state.errors.length) warnings.push('Check local usage access for '+state.errors.join(', ')+'. Showing last readings.');
  if(state.syncError) warnings.push('Could not publish your readings. Check private repository access.');
  error(warnings.join(' '));
}
async function refresh(force=false) {
  if (pending) return;
  pending=true;
  $('refresh').disabled=true;
  try {
    state=await api(force?'refresh':'state');
    paint();
  } catch (e) {
    $('sync').textContent='Disconnected';
    error('Could not sync. '+e.message+(state?' · Last data from '+ago(state.at):''));
  } finally {
    pending=false;
    $('refresh').disabled=false;
    $('add').disabled=$('edit').disabled=!state;
  }
}
async function change(body) {
  if (busy) throw Error('A change is in progress. Try again.');
  busy=true;
  try {
    await api('change',body);
    while (pending) await new Promise(resolve=>setTimeout(resolve,100));
    await refresh(true);
    if (body.action === 'qa' && !state.demo)
      $('qaNote').textContent='Requested a workflow run. Waiting for GitHub to publish the result.';
  } finally {busy=false;}
}
function field(label, control) {
  const el=node('label','',label);
  el.append(control);
  return el;
}
function input(name,type='text',required=true) {
  const el=node('input');
  Object.assign(el,{name,type,required});
  return el;
}
function dialog(title, fields, save, fn) {
  $('modalTitle').textContent=title;
  $('fields').replaceChildren(...fields);
  $('save').textContent=save;
  $('formError').textContent='';
  submit=fn;
  $('modal').showModal();
}
$('cancel').onclick=()=>$('modal').close();
$('form').onsubmit=async e=>{
  e.preventDefault();
  $('save').disabled=true;
  try {
    await change(submit(Object.fromEntries(new FormData(e.target))));
    $('modal').close();
  } catch(e) {$('formError').textContent=e.message;}
  finally {$('save').disabled=false;}
};
$('add').onclick=()=>{
  const title=input('title');
  title.maxLength=200;
  const body=node('textarea');
  Object.assign(body,{name:'body',maxLength:8000,rows:4,placeholder:'Acceptance check, files, dependencies…'});
  dialog('New task',[field('Task title',title),field('Details',body),
    field('Assign to',owners(state.recommended?':auto':'',true)),
    node('p','','Choosing BanyanCode approves this task for a connected laptop, a draft PR and up to two QA repairs. Other choices assign human work.')],
    'Create task',f=>({action:'create',...f}));
};
$('edit').onclick=()=>{
  const mine=state.people.find(p=>p.login===state.me);
  const status=node('select');
  for(const s of ['available','busy','away']) status.add(new Option(s,s));
  status.value=mine.status==='unknown'?'available':mine.status;
  const provider=node('select');
  provider.add(new Option('Availability only',''));
  for(const s of state.services) if(!state.automatic.includes(s)) provider.add(new Option(s,s));
  const left=input('remaining','number',false);
  Object.assign(left,{min:0,max:100,step:0.1,placeholder:'Leave blank to remove reading'});
  const mins=input('minutes','number',false);
  Object.assign(mins,{min:0,max:525600,placeholder:'Optional'});
  const controls=node('div');
  controls.append(field('Remaining (%)',left),field('Minutes until reset',mins));
  controls.hidden=true;
  provider.onchange=()=>{
    controls.hidden=!provider.value;
    const w=mine.meters[provider.value]?.windows[0];
    left.value=w?Math.round((100-w.used)*10)/10:'';
    mins.value=w?.reset?Math.max(0,Math.ceil((w.reset-Date.now()/1000)/60)):'';
  };
  dialog('My quotas',[field('Availability',status),field('Manual reading',provider),controls,
    node('p','',state.demo?'Practice changes only.':'Usage shared in '+state.team+'. Automatic readers: '+(state.automatic.join(', ')||'none')+'.')],
    'Save changes',f=>({action:'status',status:status.value,service:provider.value,
      used:f.remaining===''?null:100-Number(f.remaining), minutes:Number(f.minutes)}));
};
$('filter').onchange=()=>{tasks(); $('filter').blur();};
$('run').onclick=()=>dialog('Run browser QA',[node('p','',state.demo?'Simulate a run on the demo branch.':
  'Start the GitHub Actions workflow on '+state.branch+'? This uses Actions minutes.')],
  'Run now',()=>({action:'qa'}));
$('refresh').onclick=()=>refresh(true);
$('run').disabled=$('edit').disabled=$('add').disabled=true;
refresh();
setInterval(()=>{
  if(!document.hidden && !busy && !$('modal').open && !document.activeElement.matches('select:focus')) refresh(state?.demo);
},30000);
