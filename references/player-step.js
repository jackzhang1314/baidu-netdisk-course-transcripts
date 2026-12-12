// Copy these function declarations into Computer Use. Only use the current MCP plan and visible UI.
function inspectPlayer(state, target) {
  const lines = state.split("\n");
  const first = lines.findIndex(s => /\/aidraft\?/.test(s) && /HTML|web area/i.test(s));
  const frame = lines.slice(0, first < 0 ? lines.length : first);
  const filename = target.filename;
  const matches = name => filename ? name === filename : name.replace(/\.[^.]+$/, "") === target.title;
  const node = re => {
    const line = frame.find(s => re.test(s));
    return line ? parseInt(line.trim(), 10) : null;
  };
  const fileNode = rows => {
    const line = rows.find(s => {
      const text = s.match(/^\s*\d+ (?:文本|text) (.+)$/)?.[1];
      return text && matches(text) && /\.[a-z0-9]{2,5}$/i.test(text);
    });
    return line ? parseInt(line.trim(), 10) : null;
  };
  if (!/^Window: "视频播放"/.test(state)) {
    const path = frame.find(s => s.includes("index.html#/?"))?.match(/[?&]path=([^&]+)/)?.[1];
    return {view:"folder", folder:path ? decodeURIComponent(path) : null, file:fileNode(frame)};
  }
  const top = frame.slice(0, 12).map(s =>
    s.match(/^\s*\d+ (?:container|文本|text) (.+?\.[a-z0-9]{2,5})$/i)?.[1]
  ).find(Boolean)?.replace(/ +(?=\.[a-z0-9]{2,5}$)/i, "");
  const list = frame.findIndex(s => /(?:text|文本) 选集 查看全部$/.test(s));
  const end = frame.findIndex((s,i) => i > list && /(?:文本|text) (?:精选|推荐|最近)(?: |$)/.test(s));
  const clock=frame.slice(0,list<0?64:Math.min(list,64)).map(s=>s.match(/^\s*\d+ (?:文本|text) (\d{2}:[0-5]\d:[0-5]\d)(?: |$)/)?.[1]).filter(Boolean);
  const seconds=clock.length===2 ? clock[1].split(":").reduce((a,b)=>a*60+Number(b),0) : 0;
  const ui = {view:"player", top,seconds, video:node(/\d+ 文本 视频$/), draft:node(/\d+ 文本 文稿$/),
    close:parseInt(lines.find(s=>/\d+ 关闭按钮$/.test(s))?.trim() ?? ""), adjacent:list < 0 ? null : fileNode(frame.slice(list+1,end<0?undefined:end))};
  if (!top || !matches(top)) return {...ui,state:"switch"};
  if (first < 0) return {...ui,state:ui.draft === null && ui.video !== null &&
    frame.some(s=>/文本 (?:正在播放|课件)$/.test(s)) ? "no_entry" : "blank"};
  const panel = lines[first].match(/[?&]fsid=(\d+)(?:&|$)/)?.[1];
  if (panel !== target.fsid) return {...ui,state:"stale"};
  const parts = [], depth=lines[first].search(/\S/);
  let cut = false;
  for (const line of lines.slice(first+1)) {
    if (!line.trim()) continue;
    if (line.search(/\S/) <= depth) break;
    const range = line.match(/showing (\d+)-(\d+) of (\d+) items/i);
    if (range && (+range[1] > 0 || +range[2] < +range[3])) cut = true;
    const text = line.match(/^\s*\d+ (?:text|文本) (.+)$/)?.[1].trim();
    if (!text || /^(SVIP|复制(?:全文)?|导出(?:文稿)?|下载(?:文稿)?)$/.test(text)) continue;
    if (/^(暂无文稿|暂无内容|正在生成|生成中|正在加载|加载中|加载失败|文稿生成失败|立即生成|生成文稿|文稿加载中|文稿生成中|该视频暂不支持|暂不支持|网络异常|请稍后重试)/.test(text)
        && text.length < 25) return {...ui,state:"blank",panel};
    parts.push(text);
  }
  const body = parts.join("\n\n");
  if (!body) return {...ui,state:"blank",panel};
  if (cut || !/[。！？.!?”」』）)]$/.test(body) || body.endsWith("...")) return {...ui,state:"incomplete"};
  return {...ui,state:"ready",panel,body};
}

async function observePlayer(app, job, q, fast=false) {
  const e=q.next;
  if (!e) return {action:q.action};
  let calls=0;
  const started=Date.now();
  let switched=0, duration=0;
  const read=async()=>{
    calls++;
    const view=inspectPlayer(await app.getAXState({emit:false,disableDiffing:true}),e);
    if (view.view==="player" && !["switch","stale"].includes(view.state) && view.seconds)
      duration=view.seconds;
    return view;
  };
  const act=async(node,count=1)=>{
    if (!Number.isInteger(node)) throw Error("需重新定位当前控件");
    calls++;
    await app.click(node,{clickCount:count});
    return read();
  };
  const isPrevious=u=>q.previous.includes(u.top?.replace(/\.[^.]+$/,""));
  let u=await read();
  if (u.view==="folder") {
    if (q.action==="reopen" && u.folder===job.folder)
      return {action:"submit",calls,event:{fsid:e.fsid,title:e.title,state:"closed",seq:q.seq}};
    if (u.folder!==job.folder || u.file===null) return {action:"locate_folder"};
    u=await act(u.file,2);
  } else if (u.state!=="ready" && u.state!=="incomplete" && q.action==="reopen") {
    if (u.state==="switch" && !isPrevious(u)) return {action:"locate_folder"};
    const closed=await act(u.close);
    if (closed.view!=="folder") return {action:"check_window"};
    return {action:"submit",calls,event:{fsid:e.fsid,title:e.title,state:"closed",seq:q.seq}};
  } else if (u.state==="switch" && q.action==="locate" && u.top) {
    if (!isPrevious(u)) return {action:"locate_folder"};
    if (u.adjacent===null && u.video!==null) u=await act(u.video);
    if (u.view==="player" && u.state==="switch" && isPrevious(u)) {
      if (u.adjacent===null) {
        await act(u.close);
        return {action:"check_window"};
      }
      u=await act(u.adjacent);
      // The old title can linger for one frame after a successful click.
      if (u.state==="switch" && isPrevious(u)) u=await read();
    }
  } else if (["blank","stale"].includes(u.state) && q.action==="refresh" && u.video!==null) {
    u=await act(u.video);
    if (u.view==="player" && ["blank","stale"].includes(u.state) && u.draft!==null)
      u=await act(u.draft);
  }
  if (u.view!=="player") return {action:"check_window"};
  if (q.action==="locate") switched=Date.now()-started;
  // The controller can spend additional internal rounds on a click. Leave
  // room for those and never reuse a control ID from a previous step.
  const loading=()=>u.view==="player" && (u.state==="no_entry" ||
    (u.state==="switch" && (!u.top || isPrevious(u))) ||
    (u.state==="blank" && u.draft===null && !u.panel));
  while (fast && calls>=3 && calls<5 && loading() && Date.now()-started<2500)
    u=await read();
  if (u.view!=="player") return {action:"check_window"};
  if (calls<=5 && u.state==="blank" && u.draft!==null && !u.panel && q.action!=="refresh")
    u=await act(u.draft);
  if (u.view!=="player") return {action:"check_window"};
  if (calls>=3 && calls<6 && u.state==="blank") u=await read();
  if (u.view!=="player") return {action:"check_window"};
  if (u.state==="ready") {
    if (calls>=7) u={state:"blank"};
    else {
      const again=await read();
      if (again.state!=="ready" || again.body!==u.body) u={state:"blank"};
    }
  }
  const event={fsid:e.fsid,title:e.title,state:u.state,seq:q.seq};
  if (u.state==="ready") Object.assign(event,{body:u.body,panel:u.panel,complete:true,duration_s:duration});
  return {action:"submit",event,calls,switched,duration};
}

async function syncPlayer(tab,job,observation,retry=true) {
  const event=observation.event;
  if (!event || await tab.url()!==job.player_url) throw Error("重新核对本轮页面和课节");
  const plan=async()=>JSON.parse(await tab.playwright.getByRole("status").innerText({timeoutMs:2500}));
  const field=tab.playwright.getByRole("textbox",{name:"当前课节观察"});
  const send=tab.playwright.getByRole("button",{name:"同步课节"});
  const payload=JSON.stringify(event);
  await field.fill(payload,{timeoutMs:3000});
  try {
    await send.click({timeoutMs:4500});
  } catch (error) {
    const after=await plan();
    if (after.receipt?.seq===event.seq && after.receipt.fsid===event.fsid) return after;
    if (!retry) throw error;
    if (after.seq!==event.seq || after.next?.fsid!==event.fsid || await tab.url()!==job.player_url)
      throw error;
    if (!await field.evaluate((el,expected)=>el.value===expected,payload)) throw error;
    await send.click({timeoutMs:4500});
  }
  const after=await plan();
  if (after.receipt?.seq!==event.seq || after.receipt.fsid!==event.fsid)
    throw Error("未收到本集回执，请从磁盘恢复");
  return after;
}

// Spend at most three native operations on a step that also submits.
// Re-read a transient frame once on the next step instead of posting an empty event.
function playerRunner(app,tab,job,fast=true) {
  let q=job, pending=null, transient=0, misses=0, stats=null;
  let observed=null, duration=0;
  return async function step() {
    if (!q.next) return q;
    const e=q.next;
    if (!stats) stats={started:Date.now(),steps:0,calls:0,switch_ms:0,blanks:0,relocations:0};
    stats.steps++;
    if (!pending) {
      const cursor=transient ? {...q,action:"wait"} : q;
      let o;
      try { o=await observePlayer(app,job,cursor,fast); }
      catch (error) {
        if (++misses>1) throw error;
        stats.relocations++;
        return {action:"recheck",next:e};
      }
      if (o.action!=="submit") {
        if (++misses>2) return {action:"resume",next:e};
        return {action:o.action,next:e};
      }
      misses=0;
      stats.calls+=o.calls||0;
      stats.switch_ms+=o.switched||0;
      // When the draft opens the top bar may hide the clock. Never reuse the previous title's clock.
      if (o.duration) duration=o.duration;
      if (o.event.state==="ready" && duration) o.event.duration_s=duration;
      // The entry often appears one step after the title, then the draft loads.
      // Allow one check for each phase, bounded even when the UI oscillates.
      if (["blank","switch","stale","no_entry"].includes(o.event.state)) {
        const phase=["switch","no_entry"].includes(o.event.state) ? 1 : 2;
        if (phase===2) stats.blanks++;
        if (transient<phase && o.calls>=3) {
          transient=phase;
          observed={state:o.event.state,at:Date.now()};
          return {action:"recheck",state:o.event.state,next:e};
        }
        if (observed?.state===o.event.state)
          o.event.observed_ms=Math.min(5000,Math.max(0,Date.now()-observed.at));
      }
      observed=null;
      transient=0;
      pending=o;
      if (!o.calls || o.calls>3)
        return {action:"submit",next:e,state:o.event.state,characters:o.event.body?.length};
    }
    if (!pending.event.timing)
      pending.event.timing={...stats,elapsed_ms:Date.now()-stats.started};
    const before=Date.now();
    q=await syncPlayer(tab,job,pending,false);
    pending=null;
    if (e.fsid!==q.next?.fsid) {
      q.timing={...stats,total_ms:Date.now()-stats.started,submit_ms:Date.now()-before};
      stats=null;
      duration=0;
    }
    return q;
  };
}
