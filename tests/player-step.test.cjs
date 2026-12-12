const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const helpers = {};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../references/player-step.js"),"utf8"),helpers);
const {inspectPlayer,observePlayer,syncPlayer}=helpers;
const e={title:"第二讲",filename:"第二讲.mp4",fsid:"22"};
const q={next:e,previous:["第一讲"],action:"locate",seq:"seq"};
const job={folder:"/课程",player_url:"http://127.0.0.1:3000/sample/player"};
const view=(title,extra="",draft=true)=>[
  'Window: "视频播放", App: 百度网盘.',
  '  5 container '+title+' .mp4',
  '  7 文本 视频',
  '  8 文本 课件',
  draft?'  9 文本 文稿':'  9 文本 笔记',
  extra,'  20 关闭按钮'
].join("\n");
const entries='  10 text 选集 查看全部\n  11 文本 第二讲.mp4\n  12 文本 精选';
const panel=(id,body)=>'  30 HTML 内容 /aidraft?fsid='+id+'&a=3\n    31 文本 '+body;
const ready=view('第二讲',panel('22','完整稿。'));
const folder='Window: "百度网盘"\n  1 HTML 内容 index.html#/?path=%2F课程&x=y\n  12 文本 第二讲.mp4';
function fake(...frames){
  const clicks=[];
  return {clicks, async click(id,{clickCount}){clicks.push([id,clickCount])},
    async getAXState(){assert.ok(frames.length);return frames.shift()}};
}
test("rejects unrelated windows, thumbnails, stale IDs, loading and truncated panels",()=>{
  const inspect=state=>inspectPlayer(state,e).state;
  assert.equal(inspect(view("第一讲",panel("22","正文。"))),"switch");
  assert.equal(inspect(view("第二讲","  4 图像 /thumbnail?fsid=22",false)),"no_entry");
  assert.equal(inspect(view("第二讲",panel("12","正文。"))),"stale");
  for (const text of ["加载中…","正在加载。","该视频暂不支持此功能。"])
    assert.equal(inspect(view("第二讲",panel("22",text))),"blank");
  assert.equal(inspect(view("第二讲",panel("22","文稿，"))),"incomplete");
  assert.equal(inspect(view("第二讲",panel("22","文稿。")+"\n    32 container showing 0-100 of 110 items")),"incomplete");
});
test("skips recommendation, uses only exact folder",async()=>{
  const app=fake(view("第一讲"),view("第一讲", "  10 text 选集 查看全部\n  11 文本 精选\n  12 文本 第二讲.mp4"),folder);
  assert.equal((await observePlayer(app,job,q)).action,"check_window");
  assert.deepEqual(app.clicks,[[7,1],[20,1]]);
  const wrong=fake(folder.replace("课程","别处"));
  assert.equal((await observePlayer(wrong,job,q)).action,"locate_folder");
  assert.deepEqual(wrong.clicks,[]);
});
test("a delayed switch defers the draft click before exhausting the control budget",async()=>{
  const app=fake(view("第一讲"),view("第一讲",entries),view("第一讲",entries),view("第二讲"),view("第二讲"),ready,ready);
  const first=await observePlayer(app,job,q,true);
  assert.equal(first.event.body,undefined);
  assert.equal(first.calls,6);
  assert.deepEqual(app.clicks,[[7,1],[11,1]]);
  const second=await observePlayer(app,job,{...q,action:"wait"},true);
  assert.equal(second.event.body,"完整稿。");
  assert.equal(second.event.panel,"22");
  assert.deepEqual(app.clicks,[[7,1],[11,1],[9,1]]);
});
test("a seventh call cannot substitute for two stable reads",async()=>{
  const app=fake(view("第一讲"),view("第一讲",entries),view("第二讲"),ready);
  const obs=await observePlayer(app,job,q,true);
  assert.equal(obs.calls,7);
  assert.equal(obs.event.body,undefined);
  const time=ready.replace("  7 文本 视频","  5 文本 00:00:01\n  6 text 00:32:40 x\n  7 文本 视频");
  assert.equal((await observePlayer(fake(time,time),job,q,true)).event.duration_s,1960);
});
test("keeps changing text out of archive and refreshes stale panel only once",async()=>{
  const changed=await observePlayer(fake(ready,view("第二讲",panel("22","变了。"))),job,q);
  assert.equal(changed.event.state,"blank");
  assert.equal(changed.event.body,undefined);
  const app=fake(view("第二讲",panel("11","旧稿。")),view("第二讲"),view("第二讲",panel("22","加载中")),ready,ready);
  assert.equal((await observePlayer(app,job,{...q,action:"refresh"})).event.body,"完整稿。");
  assert.deepEqual(app.clicks,[[7,1],[9,1]]);
});
test("acknowledges closing the player before reopening from the directory",async()=>{
  const app=fake(view("第二讲","",false),folder,folder,ready,ready);
  assert.equal((await observePlayer(app,job,{...q,action:"reopen"})).event.state,"closed");
  assert.equal((await observePlayer(app,job,q)).event.body,"完整稿。");
  assert.deepEqual(app.clicks,[[20,1],[12,2]]);
});
test("lost acknowledgement rechecks sequence, never advances twice",async()=>{
  for(const lost of [true,false]){
    let count=0, value="";
    const api={async url(){return job.player_url},playwright:{getByRole(){return {
      async fill(v){value=v},async click(){if(++count===1)throw Error("timeout")},
      async evaluate(fn,arg){return fn({value},arg)},
      async innerText(){return JSON.stringify(lost||count===2?{receipt:{seq:q.seq,fsid:e.fsid}}:q)}
    }}}};
    const obs=await observePlayer(fake(ready,ready),job,q);
    assert.equal((await syncPlayer(api,job,obs)).receipt.fsid,"22");
    assert.equal(count,lost?1:2);
  }
});
test("runner keeps event private, updates cursor and stops without rereading the app",async()=>{
  let saved;
  const tab={async url(){return job.player_url},playwright:{getByRole(){return {
    async fill(v){saved=JSON.parse(v)},async click(){},
    async innerText(){return JSON.stringify({receipt:{seq:q.seq,fsid:e.fsid},saved:1,next:null,action:"stop"})}
  }}}};
  const step=helpers.playerRunner(fake(ready,ready),tab,{...job,...q});
  const first=await step();
  assert.equal(first.action,"stop");
  assert.ok(!JSON.stringify(first).includes("完整稿"));
  assert.equal((await step()).saved,1);
  assert.equal(saved.body,"完整稿。");
  assert.equal((await step()).action,"stop");
});
test("delayed entry then blank uses three short steps and a single submission",async()=>{
  const loading=view("第二讲",panel("22","加载中"));
  const app=fake(view("第一讲"),view("第一讲",entries),view("第二讲","",false),
    view("第二讲"),loading,loading,ready,ready);
  const events=[];
  const tab={async url(){return job.player_url},playwright:{getByRole(){return {
    async fill(v){events.push(JSON.parse(v))},async click(){},
    async innerText(){return JSON.stringify({receipt:{seq:q.seq,fsid:e.fsid},saved:1,next:null,action:"stop"})}
  }}}};
  const step=helpers.playerRunner(app,tab,{...job,...q},false);
  for(const state of ["no_entry","blank"]){
    const result=await step();
    assert.equal(result.action,"recheck");
    assert.equal(result.state,state);
    assert.equal(events.length,0);
  }
  const result=await step();
  assert.equal(result.saved,1);
  assert.equal(events.length,1);
  assert.equal(events[0].timing.steps,3);
  assert.equal(events[0].timing.blanks,1);
  assert.equal(events[0].body,"完整稿。");
  assert.deepEqual(app.clicks,[[7,1],[11,1],[9,1]]);
});
test("a persistent missing entry reaches the server and window failures stay bounded",async()=>{
  const absent=view("第二讲","",false);
  const app=fake(folder,absent,absent);
  let sent;
  const tab={async url(){return job.player_url},playwright:{getByRole(){return {
    async fill(v){sent=JSON.parse(v)},async click(){},
    async innerText(){return JSON.stringify({...q,action:"wait",receipt:{seq:q.seq,fsid:e.fsid}})}
  }}}};
  const step=helpers.playerRunner(app,tab,{...job,...q},false);
  assert.equal((await step()).action,"recheck");
  assert.equal((await step()).action,"wait");
  assert.equal(sent.state,"no_entry");
  const broken=helpers.playerRunner({async getAXState(){throw Error("window lost")}},tab,{...job,...q});
  assert.equal((await broken()).action,"recheck");
  await assert.rejects(broken(),/window lost/);
  const wrong=folder.replace("课程","别处");
  const missing=helpers.playerRunner(fake(wrong,wrong,wrong),tab,{...job,...q});
  for(const action of ["locate_folder","locate_folder","resume"])
    assert.equal((await missing()).action,action);
});
test("credits repeated blanks but never reuses a duration after a title change",async()=>{
  const clock="  15 文本 00:01:00\n  16 text 00:06:18 x";
  const blank=view("第二讲",clock+"\n"+panel("22","加载中"));
  const previous=view("第一讲",clock.replace("00:06:18","00:53:20")+"\n"+entries);
  const app=fake(previous,blank,blank,ready,ready);
  const got=[];
  const tab={async url(){return job.player_url},playwright:{getByRole(){return {
    async fill(v){got.push(JSON.parse(v))},async click(){},
    async innerText(){return JSON.stringify({...q,action:"wait",receipt:{seq:q.seq,fsid:e.fsid}})}
  }}}};
  const step=helpers.playerRunner(app,tab,{...job,...q},false);
  assert.equal((await step()).action,"recheck");
  await step();
  assert.equal(got[0].duration_s,378);
  assert.equal(got[0].observed_ms,undefined);
  const again=helpers.playerRunner(fake(folder,blank,blank,blank),tab,{...job,...q},false);
  assert.equal((await again()).action,"recheck");
  await again();
  assert.equal(got[1].state,"blank");
  assert.ok(got[1].observed_ms>=0 && got[1].observed_ms<=5000);
});
