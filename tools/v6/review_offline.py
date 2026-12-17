"""羽时约 v6 离线回归检查。不启动 EXE、不打开端口、不读取私钥或真实 wxkey。
使用：python -B -X utf8 review_offline.py "项目根目录" [--core] [--deps 依赖目录]
请只对你信任的源代码运行。在临时目录中建立测试副本；如需指定临时目录，设置 --scratch 路径。
退出码：0 全部达到建议验收标准；1 至少一项未达到；其他异常请看标准错误。
"""
import argparse, sys, os, re, json, tempfile, shutil, threading, time, types, socket, hashlib, datetime
from pathlib import Path
from unittest.mock import patch, Mock
from importlib.metadata import version
from urllib.parse import parse_qs
args=argparse.ArgumentParser(description=__doc__)
args.add_argument('root',type=Path)
args.add_argument('--scratch',type=Path)
args.add_argument('--deps',type=Path)
args.add_argument('--core',action='store_true',help='只检查预约后端和静态资源')
a=args.parse_args()
def out(**kw):
    print(json.dumps(kw,ensure_ascii=False),flush=True)
def deny(*args,**kw):
    raise AssertionError("离线模式禁止实际联网")
socket.socket.connect=socket.socket.connect_ex=socket.socket.bind=deny
socket.getaddrinfo=deny
if a.deps:
    sys.path.insert(0,str(a.deps.resolve()))
import requests
requests.sessions.Session.request=deny
root=a.root.resolve()
scratch=Path(tempfile.mkdtemp(prefix="ys_review_",dir=a.scratch)).resolve()
if scratch.is_relative_to(root):
    raise ValueError("临时目录必须在原项目之外")
os.environ['RESERVE_WEB_APP_LOG_DIR']=str(scratch/'log')
files=['reserve_web_app.py','reservation_ui.html']
if not a.core:
    files+=['launcher.py','license_guard.py','machine_code_tool.py']
for f in files:
    shutil.copyfile(root/f,scratch/f)
shutil.copytree(root/'ui_dist',scratch/'ui_dist')
sys.path.insert(0,str(scratch))
import reserve_web_app as app
if not a.core:
    with patch.dict(sys.modules,{'webview':types.ModuleType("webview"),'pystray':None}):
        import launcher
    shell=launcher.LauncherApi()
assert Path(app.__file__).parent==scratch
client=app.app.test_client()
out(python=sys.version.split()[0],flask=version("flask"),requests=version("requests"),
    mode='core' if a.core else 'core+shell_methods',network='blocked',source=hashlib.sha256((scratch/'reserve_web_app.py').read_bytes()).hexdigest())
checks=[]
def test(id,scenario,expected,actual):
    ok=(expected==actual)
    out(id=id,scenario=scenario,expected=expected,observed=actual,meets=ok)
    checks.append(ok)
slot="19:00-20:00"
other="20:00-21:00"
fake="OFFLINE_KEY_MARKER"
def payload(**opts):
    run_at=(datetime.datetime.now()-datetime.timedelta(seconds=1)).isoformat(timespec='seconds')
    return dict({"runtime":run_at,"hall":"A","order":{slot:1},"wxkey":fake,
                 "poll_interval_ms":50,"max_wait_available_seconds":0.4},**opts)
def row(s=slot,places=(1,2)):
    start,end=s.split('-')
    return {"timemc":start,"endtimemc":end,**{'c'+str(i):'i' for i in places}}
def avail(*rows):
    return [True,json.dumps({"rows":list(rows)})]
class Response:
    status_code=200
    def __init__(self,data):
        if isinstance(data,Exception):
            raise data
        self.data=data
    def json(self):
        return self.data
    def close(self):
        pass
class Stub:
    def __init__(self,gets,posts):
        self.gets=gets
        self.posts=posts
        self.queries=0
        self.writes=[]
        self.lock=threading.Lock()
    def get(self,session,url,**kw):
        with self.lock:
            self.queries+=1
            result=self.gets[min(self.queries-1,len(self.gets)-1)]
        return Response(result() if callable(result) else result)
    def post(self,session,url,**kw):
        data=json.loads(parse_qs(kw['data'])['searchparam'][0])
        with self.lock:
            self.writes.append(data['cdstring'])
            result=self.posts[min(len(self.writes)-1,len(self.posts)-1)]
        return Response(result() if callable(result) else result)
def run(opts=None,gets=None,posts=None):
    stub=Stub(gets or [avail(row())],posts or [[True,'OK']])
    with patch.object(requests.Session,'get',lambda *x,**kw:stub.get(*x,**kw)),patch.object(requests.Session,'post',lambda *x,**kw:stub.post(*x,**kw)):
        rep=client.post("/api/tasks",json=opts or payload())
        assert rep.status_code==200,rep.status_code
        ts=[app.task_manager.get_task(t['id']) for t in rep.json['tasks']]
        for t in ts:
            t.thread.join(4)
            assert not t.thread.is_alive()
    return ts,stub
def totals(t):
    result=(t.result or {}).get(slot,{})
    return [len(result.get("success",[])),len(result.get("failed",[]))]
page=client.get('/')
paths=re.findall(r'(?:href|src)="(/assets/[^"]+)"',page.text)
video=client.get('/video.mp4',headers={'Range':'bytes=0-31'})
codes=[page.status_code,*(client.get(path).status_code for path in paths),video.status_code,len(video.data)]
video.close()
test("A01","首页、两个静态资源、视频前32字节",[200,200,200,206,32],codes)
defaults=client.get('/api/defaults').json
js=next((scratch/'ui_dist'/'assets').glob('*.js')).read_text("utf8")
test("A02","后端场馆数、时段数、构建前端与后端时段顺序一致",[3,15,True],[len(defaults["halls"]),len(defaults["time_slots"]),json.dumps(defaults['time_slots'],separators=(',',':')) in js])
test("A03","完整模拟链接提取、原始值去空格、跨年日期",[True,True,'2027-01-01'],[app.normalize_wxkey("https://example.invalid/?wxkey=demo%2Bxyz&a=1")=="demo+xyz",app.normalize_wxkey("  demo ")=="demo",app.collect_backend_config(payload(runtime='2026-12-31T08:00'))["orderdate"]])
test("A04","空密钥、无效场馆、未选时段、过短间隔",[400]*4,[client.post('/api/tasks',json=payload(**bad)).status_code for bad in [dict(wxkey=''),dict(hall='?'),dict(order={}),dict(poll_interval_ms=1)]])
settings=app.default_advanced_settings()
settings['by_hall']['A']={"selected_places":[1,2],"priority":[2,1]}
r=client.post("/api/advanced-settings",json={"settings":settings})
test("A05","设置保存后回读且新任务继承顺序",[True,[2,1],[2,1]],[r.json['ok'],client.get('/api/advanced-settings').json['settings']['by_hall']['A']['priority'],app.collect_backend_config(payload())['priority']])
ts,stub=run(payload(order={slot:1,other:1}),[avail(row(),row(other))])
test("A06","两时段拆成独立任务；同一批次；各按优先级取一块；配置隐藏密钥",[2,1,2,sorted(['A:2,'+slot+';','A:2,'+other+';']),True],[len(ts),len({t.config['batch_id'] for t in ts}),len({id(t.thread) for t in ts}),sorted(stub.writes),all('wxkey' not in t.safe_view()['config'] for t in ts)])
ts,stub=run(gets=[requests.Timeout("offline timeout"),avail(),avail(row())])
test("A07","首次查询超时、第二次为空、第三次命中；达标即停",[3,1,[1,0]],[stub.queries,len(stub.writes),totals(ts[0])])
ts,stub=run(posts=[[False,'occupied'],[True,'OK']])
test("A08","第一块明确被拒，下一块明确成功",[[1,1],['A:2,'+slot+';','A:1,'+slot+';']],[totals(ts[0]),stub.writes])
ts,stub=run(payload(max_wait_available_seconds=0.1),gets=[avail()])
test("A09","持续无场时超时退出且没有提交",['error',True,0],[ts[0].status,'超过' in str(ts[0].error),len(stub.writes)])
ts,stub=run(gets=[avail(row(other)),avail(row())])
test("B01","先有非目标时段，第二次才出现目标。应等到第二次",[2,1,[1,0]],[stub.queries,len(stub.writes),totals(ts[0])])
ts,stub=run(gets=[avail(row(slot,[3])),avail(row(slot,[2]))])
test("B02","目标时段先只有未选的3号，第二次才出现已选2号",[2,1,[1,0]],[stub.queries,len(stub.writes),totals(ts[0])])
ts,stub=run(posts=[requests.ReadTimeout('offline: response lost'),[True,'OK']])
test("B03","只要一块场，首笔提交读超时，核对前不得再提交",1,len(stub.writes))
out(evidence="B03",submitted=stub.writes,result_success_failure=totals(ts[0]))
ts,stub=run(posts=[[False,'occupied']])
none=ts[0]
ts,stub=run(payload(order={slot:2}),gets=[avail(row(slot,[2]))])
partial=ts[0]
ts,stub=run()
full=ts[0]
out(evidence='B04',statuses=[t.status for t in [none,partial,full]],success_need=[[totals(t)[0],t.config['time_slot_count']] for t in [none,partial,full]])
test("B04","从列表已有的 status 可区分全败、部分、全成（不同状态数）",3,len({none.status,partial.status,full.status}))
ts,stub=run(payload(priority=[2,2,1]),posts=[[False,'occupied']])
test("B05","优先级2,2,1：同一场次不应因配置重复再次提交",2,len(stub.writes))
out(evidence='B05',submitted=stub.writes)
ts,stub=run(posts=[['false','not a boolean']])
test("B06","异常响应首项是字符串 false：不得记为成功（协议健壮性）",0,totals(ts[0])[0])
def accepted(**opts):
    try:
        cfg=app.collect_backend_config(payload(**opts))
        return cfg['require']['order'][slot]
    except (ValueError,TypeError):
        return "拒绝"
test("B07","只选两块场时申请3块、申请1.9块：建议在启动前拒绝",['拒绝','拒绝'],[accepted(order={slot:3}),accepted(order={slot:1.9})])
ts,stub=run(payload(runtime="2020-01-01T08:00"))
test("B08","目标日也已过去的任务不应发出任何请求",0,stub.queries+len(stub.writes))
ts,stub=run(gets=[requests.ConnectionError('synthetic query wxkey='+fake)],opts=payload(max_wait_available_seconds=0.1))
last=ts[0]
test("B09","合成异常带模拟凭据：文件日志、内存日志、任务错误均应脱敏",[False]*3,[fake in Path(app.RUN_LOG_PATH).read_text('utf8'),fake in '\n'.join(last.logs),fake in str(last.safe_view()['error'])])
gate=threading.Event()
started=threading.Event()
def hold():
    started.set()
    gate.wait(6)
    return Response(avail(row()))
with patch.object(requests.Session,"get",lambda *x,**kw:hold()),patch.object(requests.Session,"post",return_value=Response([True,'ok'])) as posted:
    first=client.post('/api/tasks',json=payload())
    assert started.wait(2)
    second=client.post('/api/tasks',json=payload())
    ids={r.json['task']['id'] for r in [first,second] if r.status_code==200}
    workers=[app.task_manager.get_task(i) for i in ids]
    test("B10","同一配置在首次任务执行中再次启动，活动任务数",1,len(workers))
    for t in workers:
        app.task_manager.stop_task(t.id)
    gate.set()
    for t in workers:
        t.thread.join(3)
    test("A10","查询期间停止，查询返回后不再提交",[True,0],[all(t.status=='stopped' for t in workers),posted.call_count])
if not a.core:
    with patch.object(launcher,"is_port_open",return_value=True):
        result=shell.start_reservation()
        test("C01","仅模拟5000端口已被占用，本进程尚未启动服务：不可直接宣告成功",False,result['ok'])
    window=Mock()
    shell.bind_window(window)
    tray=shell.minimize_to_tray()
    test("C02","托盘组件缺失：主窗口不应被隐藏，也不应宣告成功",[0,False],[window.hide.call_count,tray['ok']])
    marker='MEMORY_LOG_TEST'
    last.log(marker)
    shell.clear_logs()
    refreshed=shell.get_logs()
    test("C03","清理日志后，磁盘及任务卡片不再含原日志（建议口径）",[False,False],[marker in refreshed['content'],marker in str([t['logs'] for t in refreshed['tasks']])])
    gate.clear()
    started.clear()
    with patch.object(requests.Session,'get',lambda *x,**kw:hold()),patch.object(requests.Session,'post',return_value=Response([True,'ok'])) as posted,patch.object(shell,'start_server',return_value=None):
        rep=client.post('/api/tasks',json=payload(request_timeout=8))
        t=app.task_manager.get_task(rep.json['task']['id'])
        assert started.wait(2)
        shell.stop_task(t.id)
        time.sleep(3.35)
        test("C04","查询未返回时停止，3.35秒后不应出现线程仍活着却已从管理器消失",False,t.thread.is_alive() and app.task_manager.get_task(t.id) is None)
        gate.set()
        t.thread.join(3)
        out(evidence="C04",final_status=t.status,submitted_after_stop=posted.call_count)
out(total=len(checks),met=sum(checks),gaps=checks.count(False))
sys.exit(0 if all(checks) else 1)

