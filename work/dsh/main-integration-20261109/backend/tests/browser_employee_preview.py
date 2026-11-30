"""Opt-in employee workbench preview using local FastAPI and SQLite.
Synthetic employee fixtures seed tasks, directory members, and editable drafts.
Login and model behavior remain synthetic.
Run explicitly with pytest -s; stop through POST /__stop. Never production.
External HTTP transports are disabled by the personal-pilot fixture.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import os
import mimetypes
import threading
from urllib.parse import urlsplit, unquote

from test_personal_pilot import pilot
from test_employee_owner import employee


def test_browser_bridge(employee, tmp_path):
    """Seed employee tasks and drafts, then serve an opt-in synthetic workbench preview."""
    pilot=employee['pilot']
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    for title in ('检查机房设备并提交巡检记录','整理本周项目报告','核对设备检修清单'):
        task=employee['seed']()
        with Session() as db:
            row=db.get(Record,task['id']);value=unpack(row)
            value.update(title=title,created_by={'id':'preview-leader','name':'演示负责人'})
            m._cas(db,row,row.version,value);db.commit()
    review_task=employee['seed'](employee['other'])
    with Session() as db:
        row=db.get(Record,review_task['id']);value=unpack(row)
        value.update(title='待我验收 · 机房巡检报告',status='awaiting_acceptance',progress_percent=100,
            created_by={'id':'pilot-owner','name':'合成本人'},
            receipt={'state':'acknowledged','acknowledged_at':'2026-11-10T02:00:00+00:00'},
            progress=[{'updated_at':'2026-11-10T02:20:00+00:00','content':'已完成设备巡检并整理检查结果，请验收。','artifact':'检查设备运行、线缆连接和告警记录，未发现异常。','progress_percent':100}])
        m._cas(db,row,row.version,value);db.commit()
    # Only synthetic preview data; fixture disables external transports.
    import asyncio
    from datetime import datetime, timedelta, timezone
    from app import enterprise_directory as directory
    from app.admin_center import _save_policy, _cfg_scope
    names=['陈晓','林悦','周宁','许安','沈禾','陆川','苏晴','程远','顾言','江月','叶舟','唐可','方旭','温岚','韩星']
    class PreviewDirectory:
        """Supply synthetic preview members while reporting the directory evidence used by the app."""
        evidence_kind='dingtalk_readonly'
        organization_id=pilot.cfg['organization_id']
        async def children(self,parent):
            """Return the single preview department beneath the root."""
            return [{'dept_id':2,'parent_id':1,'name':'演示团队'}] if parent=='1' else []
        async def members(self,department,cursor):
            """Return the owner, peer, and named preview employees in one complete page."""
            return {'list':[{'userid':pilot.cfg['owner_user_id'],'name':'合成本人'},{'userid':'OTHER-SYNTHETIC-USER','name':'其他合成员工'}]+[{'userid':f'PREVIEW-EMPLOYEE-{i:02d}','name':name} for i,name in enumerate(names)],'has_more':False}
    asyncio.run(directory.sync(PreviewDirectory()))
    now=datetime.now(timezone.utc)
    states=['in_progress','in_progress','open','awaiting_acceptance','completed','returned','deferred']
    for i,name in enumerate(names):
        identifier=directory.stable_id('user',pilot.cfg['organization_id'],f'PREVIEW-EMPLOYEE-{i:02d}')
        with Session() as db:
            cfg,ctl,scope=_cfg_scope()
            _save_policy(db,cfg,scope,{'id':'pilot-owner','name':'演示管理员'},identifier,{'enabled':True,'role':'employee','view_scope':'self','dispatch_scope':'assigned','note':'synthetic preview only'},None)
            db.commit()
        for j in range(4+i%7):
            task=employee['seed'](identifier)
            state=states[(i+j)%len(states)]
            overdue=j%4==0 and state not in ['completed']
            with Session() as db:
                row=db.get(Record,task['id']);value=unpack(row)
                value.update(title=f'{name} · '+['巡检设备运行状态','整理项目周报','核对采购清单','提交验收材料','更新值班安排','复核告警记录','跟进机房维护'][j%7],
                    status=state,created_by={'id':'pilot-owner','name':'合成本人'},
                    created_at=(now-timedelta(days=5)).isoformat(),
                    due_at=(now+timedelta(days=-2 if overdue else 3)).isoformat(),no_due=False,
                    progress_percent=100 if state in ['completed','awaiting_acceptance'] else 35+(j%3)*20 if state=='in_progress' else 0,
                    receipt={'state':'acknowledged' if state!='open' else 'pending','acknowledged_at':(now-timedelta(days=4)).isoformat()})
                if state=='completed':value['reviews']=[{'decision':'accept','updated_at':(now-timedelta(days=1)).isoformat(),'reason':'演示验收完成'}]
                m._cas(db,row,row.version,value);db.commit()
    # Explicit synthetic draft fixtures for the stable mobile preview only.
    with Session() as db:
        from app.enterprise_directory import current
        _,_,directory_control,directory_snapshot=current(db)
        binding={'roster_revision':directory_snapshot['roster_revision'],'authorization_revision':directory_control['authorization_revision']}
        for i,title in enumerate(['核对机房巡检记录，补齐本周设备运行情况', '整理项目周报，汇总进度、风险和下周安排', '更新值班安排并核对人员联系方式', '准备机房验收资料，并复核设备清单', '跟进供应商交付计划，确认到货时间', '整理会议纪要和待办事项']):
            person=directory.stable_id('user',pilot.cfg['organization_id'],f'PREVIEW-EMPLOYEE-{i:02d}')
            actions=[{'action_id':m.uid(),'category':'execution','title':title,'assignee_id':person,'due_at':(now+timedelta(days=2+i)).isoformat(),'no_due':False}]
            if i==2: actions[0].update(no_due=True,due_at=None,assignee_id=None)
            if i==3: actions.append({'action_id':m.uid(),'category':'execution','title':'复核设备清单与序列号','assignee_id':person,'no_due':True,'due_at':None})
            m._new(db,'input',{'created_by':{'id':'pilot-owner','name':'合成本人'},'text':title,'state':'draft','actions':actions,'results':[],'source_type':'manual_text','transcript_status':'provided','transcript_completeness':'full','directory_binding':dict(binding)})
        db.commit()
    lab = {'c':employee['c'],'calls':[]}
    client = lab['c']
    root = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'
    assert root.is_dir(), root
    lock = threading.Lock()
    events = []

    class Handler(BaseHTTPRequestHandler):
        """Serve built preview assets and forward requests to the isolated test application."""
        def log_message(self, *_):
            """Suppress the HTTP server access log for this synthetic preview."""
            pass

        def respond(self, status, body, content_type='application/json'):
            """Write a complete uncached response with the supplied body and headers."""
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            """Serve preview assets, evidence, or an API response according to the request path."""
            path = urlsplit(self.path).path
            if path == '/__evidence':
                self.respond(200, json.dumps({'requests': events, 'model_calls': len(lab['calls']),
                    'synthetic_identity_and_provider': True, 'external_transport': 'forbidden'}).encode())
                return
            if path.startswith('/api/'):
                self.api()
                return
            relative = unquote(path).removeprefix('/leader/').removeprefix('/employee/').lstrip('/')
            target = (root / relative).resolve()
            # Resolve before containment checking so encoded traversal cannot escape the build root.
            if not target.is_relative_to(root.resolve()):
                self.respond(403, b'{}')
                return
            if not target.is_file():
                target = root / 'index.html'
            content = target.read_bytes()
            if target.name == 'index.html' and host == '0.0.0.0':
                # Synthetic LAN preview only: HTTP lacks randomUUID on mobile browsers.
                shim = b"<script>if(!crypto.randomUUID)crypto.randomUUID=()=>{const b=crypto.getRandomValues(new Uint8Array(16));b[6]=(b[6]&15)|64;b[8]=(b[8]&63)|128;const h=Array.from(b,x=>x.toString(16).padStart(2,'0')).join('');return h.slice(0,8)+'-'+h.slice(8,12)+'-'+h.slice(12,16)+'-'+h.slice(16,20)+'-'+h.slice(20)};</script>"
                content = content.replace(b'<head>', b'<head>' + shim, 1)
            self.respond(200, content, mimetypes.guess_type(target.name)[0] or 'application/octet-stream')

        def do_POST(self):
            """Handle preview controls or forward a POST request to the test application."""
            if self.path == '/__stop':
                self.respond(200, b'{"stopped":true}')
                # Shutdown must run outside the serving thread to avoid waiting on itself.
                threading.Thread(target=server.shutdown, daemon=True).start()
                return
            self.api()

        def do_PUT(self):
            """Forward a PUT request to the isolated test application."""
            self.api()

        def do_PATCH(self):
            """Forward a PATCH request to the isolated test application."""
            self.api()

        def do_DELETE(self):
            """Forward a DELETE request to the isolated test application."""
            self.api()

        def api(self):
            """Forward an API request under the shared client lock and record its response status."""
            if not self.path.startswith('/api/'):
                self.respond(404, b'{}')
                return
            body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            headers = {'Content-Type': self.headers.get('Content-Type', 'application/json')}
            if self.headers.get('X-A1-Filename'):
                headers['X-A1-Filename']=self.headers['X-A1-Filename']
            # Serialize preview session renewal with the request that uses the refreshed cookies.
            with lock:
                # Renew only the isolated synthetic preview session before it expires.
                if client.get('/api/v1/auth/session').status_code==401:
                    pilot.login(client)
                response = client.request(self.command, self.path, content=body or None, headers=headers)
                events.append({'method': self.command, 'path': self.path, 'status': response.status_code})
            self.respond(response.status_code, response.content, response.headers.get('content-type', 'application/json'))

    port=int(os.environ.get('A1_PREVIEW_PORT','5332'))
    host=os.environ.get('A1_PREVIEW_HOST','127.0.0.1')
    server = ThreadingHTTPServer((host, port), Handler)
    print(f'SYNTHETIC_BROWSER_BRIDGE http://127.0.0.1:{port}/leader/', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
