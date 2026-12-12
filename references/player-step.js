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
  const ui = {view:"player", top, video:node(/\d+ 文本 视频$/), draft:node(/\d+ 文本 文稿$/),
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

async function observePlayer(app, job, q) {
  const e=q.next;
  if (!e) return {action:q.action};
  let calls=0;
  const read=async()=>{
    calls++;
    return inspectPlayer(await app.getAXState({emit:false,disableDiffing:true}),e);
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
      return {action:"submit",event:{fsid:e.fsid,title:e.title,state:"closed",seq:q.seq}};
    if (u.folder!==job.folder || u.file===null) return {action:"locate_folder"};
    u=await act(u.file,2);
  } else if (u.state!=="ready" && u.state!=="incomplete" && q.action==="reopen") {
    if (u.state==="switch" && !isPrevious(u)) return {action:"locate_folder"};
    const closed=await act(u.close);
    if (closed.view!=="folder") return {action:"check_window"};
    return {action:"submit",event:{fsid:e.fsid,title:e.title,state:"closed",seq:q.seq}};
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
  if (u.state==="blank" && u.draft!==null && !u.panel && q.action!=="refresh")
    u=await act(u.draft);
  if (u.view!=="player") return {action:"check_window"};
  // Recheck a newly opened panel for the missing ID or body, without clicking it again.
  if (calls>=3 && calls<8 && u.state==="blank") u=await read();
  if (u.view!=="player") return {action:"check_window"};
  if (u.state==="ready") {
    const again=await read();
    if (again.state!=="ready" || again.body!==u.body) u={state:"blank"};
  }
  const event={fsid:e.fsid,title:e.title,state:u.state,seq:q.seq};
  if (u.state==="ready") Object.assign(event,{body:u.body,panel:u.panel,complete:true});
  return {action:"submit",event};
}

async function syncPlayer(tab,job,observation) {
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

// Keep the cursor in one object. One call observes the app, the next commits to localhost.
function playerRunner(app,tab,job) {
  let q=job, pending=null;
  return async function step() {
    if (!q.next) return q;
    if (!pending) {
      const observation=await observePlayer(app,job,q);
      if (observation.action!=="submit") return {action:observation.action,next:q.next};
      pending=observation;
      return {action:"submit",next:q.next,state:pending.event.state,characters:pending.event.body?.length};
    }
    q=await syncPlayer(tab,job,pending);
    pending=null;
    return q;
  };
}
