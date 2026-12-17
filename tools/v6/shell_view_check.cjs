// 用模拟 DOM 和 pywebview 数据检查外壳实际生成的任务和日志卡片。只用于可信的 v6 源码。
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const src = fs.readFileSync(path.join(process.argv[2], 'launcher.py'),'utf8');
const script = src.match(/<script>([\s\S]*?)<\/script>/)[1];
const panels = {};
class Elem {
    constructor() { this.innerHTML=''; }
    set innerHTML(x) {this.s=x;this.children=[];}
    get innerHTML() {return this.s;}
    appendChild(e){this.children.push(e);}
    querySelectorAll(){return [];}
    addEventListener(){}
}
const document = {createElement:()=>new Elem(), getElementById:k=>panels[k]??=new Elem()};
const t = {id:'unit1',status:'finished',created_at:'2026-01-01 08:00',config:{require:{order:{'19:00-20:00':2}},hall_name:'副馆 A',orderdate:'2026-01-02'},logs:['TASK_MARKER']};
const pywebview = {api:{
  get_tasks:async()=>({ok:true,tasks:[t]}),
  get_logs:async()=>({ok:true,tasks:[t],content:'SYSTEM_MARKER'})
}};
const window={addEventListener(){},pywebview};
vm.runInNewContext(script,{window,document,pywebview},{timeout:1000});
(async()=>{
 const cards=[];
 for (const n of [0,1,2]) {
   t.result={'19:00-20:00':{need_count:2,success:Array(n).fill({place:'sample'}),failed:[]}};
   await window.AppShell.loadTasks();
   cards.push(panels.taskListPanel.children[0].innerHTML);
 }
 await window.AppShell.loadLogs();
 const logs=panels.logGroups.children.map(e=>e.innerHTML).join('\n');
 console.log(JSON.stringify({mode:'shell JS, mock DOM, no WebView',success_counts:[0,1,2],requested:2,
     distinct_cards:new Set(cards).size,task_card_text:cards[0].replace(/<[^>]+>|\s+/g,' ').replace(/\s+/g,' ').trim(),
     shows_system_log_with_task:logs.includes('SYSTEM_MARKER'),shows_task_log:logs.includes('TASK_MARKER')}));
})().catch(e=>{console.error(e);process.exitCode=2});
