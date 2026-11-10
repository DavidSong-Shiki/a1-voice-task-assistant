"""Bounded read-only DingTalk tree scan, no scheduler or enterprise writes.

Only department children/member pages are read. Raw extra fields are discarded.
"""
import asyncio
from collections import deque
import httpx

class DirectoryError(ValueError):
    def __init__(self,code):self.code=code;super().__init__(code)

def identifier(value):
    if type(value) is int and value>0:return str(value)
    if type(value) is str and value.isascii() and value.isdigit() and int(value)>0 and value==str(int(value)):return value
    raise DirectoryError('DIRECTORY_DEPARTMENT_ID_INVALID')

def word(value,maximum=256):
    if type(value) is not str or not value or value!=value.strip() or len(value)>maximum or any(ord(c)<32 for c in value):raise DirectoryError('DIRECTORY_VALUE_INVALID')
    return value

def member(raw,department):
    if type(raw) is not dict:raise DirectoryError('DIRECTORY_MEMBER_INVALID')
    # Minimum endpoint: identity only. Membership is evidenced by the queried
    # department, never by an extra profile or inferred "primary" department.
    return {'user_id':word(raw.get('userid')),'name':word(raw.get('name'),80),'department_ids':[department],'account_activated':None}

class DingTalkDirectoryReader:
    evidence_kind='dingtalk_readonly'
    def __init__(self,*,organization_id,token_provider,client=None):
        self.organization_id=word(organization_id);self.token_provider=token_provider
        self.client=client or httpx.AsyncClient(timeout=15,follow_redirects=False,trust_env=False)
        self.owns_client=client is None
    async def aclose(self):
        if self.owns_client:await self.client.aclose()
    async def request(self,path,body):
        if path not in ('/topapi/v2/department/listsub','/topapi/user/listsimple'):raise DirectoryError('DIRECTORY_PATH_DENIED')
        try:
            token=await self.token_provider()
            if type(token) is not str or not 0<len(token)<=8192:raise DirectoryError('DIRECTORY_PERMISSION_UNAVAILABLE')
            response=await self.client.post('https://oapi.dingtalk.com'+path,params={'access_token':token},json=body,follow_redirects=False)
            if response.status_code in (401,403):raise DirectoryError('DIRECTORY_PERMISSION_UNAVAILABLE')
            if response.status_code!=200:raise DirectoryError('DIRECTORY_READ_FAILED')
            if len(response.content)>2*1024*1024:raise DirectoryError('DIRECTORY_RESPONSE_TOO_LARGE')
            data=response.json()
            if type(data) is not dict or type(data.get('errcode')) is not int:raise DirectoryError('DIRECTORY_RESPONSE_INVALID')
            # Any API-level denial invalidates the scan; raw errmsg/token never
            # reaches an audit, exception body or model.
            if data['errcode']!=0:raise DirectoryError('DIRECTORY_API_REJECTED')
            return data.get('result')
        except DirectoryError:raise
        except (httpx.HTTPError,ValueError,TypeError):raise DirectoryError('DIRECTORY_READ_FAILED') from None
    async def children(self,department_id):
        result=await self.request('/topapi/v2/department/listsub',{'dept_id':int(identifier(department_id)),'language':'zh_CN'})
        if type(result) is not list:raise DirectoryError('DIRECTORY_RESPONSE_INVALID')
        return result
    async def members(self,department_id,cursor):
        if type(cursor) is not int or cursor<0:raise DirectoryError('DIRECTORY_CURSOR_INVALID')
        result=await self.request('/topapi/user/listsimple',{'dept_id':int(identifier(department_id)),'cursor':cursor,'size':100,'contain_access_limit':False,'language':'zh_CN'})
        if type(result) is not dict:raise DirectoryError('DIRECTORY_RESPONSE_INVALID')
        return result

class ApplicationToken:
    """Operator-owned token flow, never used by a browser/model or new login."""
    def __init__(self,cfg):
        self.cfg=cfg;self.value=None
    async def __call__(self):
        if self.value:return self.value
        from app.personal_policy import secret
        try:
            async with httpx.AsyncClient(timeout=10,follow_redirects=False,trust_env=False) as client:
                response=await client.post('https://api.dingtalk.com/v1.0/oauth2/accessToken',json={'appKey':self.cfg['client_id'],'appSecret':secret(self.cfg)})
                if response.status_code!=200 or len(response.content)>65536:raise DirectoryError('DIRECTORY_PERMISSION_UNAVAILABLE')
                data=response.json();value=data.get('accessToken') if type(data) is dict else None
                if type(value) is not str or not 0<len(value)<=8192:raise DirectoryError('DIRECTORY_PERMISSION_UNAVAILABLE')
                self.value=value;return value
        except DirectoryError:raise
        except (httpx.HTTPError,ValueError,TypeError):raise DirectoryError('DIRECTORY_PERMISSION_UNAVAILABLE') from None

async def collect(reader,*,max_departments=2000,max_pages_per_department=1000,max_employees=20000):
    """Completion is derived by traversal/page termination, never caller bool."""
    root='1';departments={root:{'source_id':root,'parent_source_id':None,'name':'企业根部门','name_origin':'display_label'}}
    queue=deque([root]);scanned=[];employees={};observed={};member_pages=0;receipts=[];depth={root:0};memberships=0
    while queue:
        parent=queue.popleft()
        children=await reader.children(parent)
        if type(children) is not list:raise DirectoryError('DIRECTORY_RESPONSE_INVALID')
        local=set()
        for raw in children:
            if type(raw) is not dict:raise DirectoryError('DIRECTORY_TREE_INVALID')
            ident=identifier(raw.get('dept_id'));actual_parent=identifier(raw.get('parent_id'))
            if actual_parent!=parent or ident in departments or ident in local:raise DirectoryError('DIRECTORY_TREE_CONFLICT')
            local.add(ident);departments[ident]={'source_id':ident,'parent_source_id':parent,'name':word(raw.get('name'),128),'name_origin':'dingtalk'}
            depth[ident]=depth[parent]+1
            if depth[ident]>64:raise DirectoryError('DIRECTORY_TREE_DEPTH_LIMIT')
            if len(departments)>max_departments:raise DirectoryError('DIRECTORY_LIMIT_EXCEEDED')
            queue.append(ident)
        scanned.append(parent);cursor=0;seen_cursors=set();seen_members=set()
        for _ in range(max_pages_per_department):
            if cursor in seen_cursors:raise DirectoryError('DIRECTORY_CURSOR_LOOP')
            seen_cursors.add(cursor);page=await reader.members(parent,cursor)
            if type(page) is not dict or type(page.get('list')) is not list or type(page.get('has_more')) is not bool:raise DirectoryError('DIRECTORY_PAGE_INVALID')
            if len(page['list'])>100:raise DirectoryError('DIRECTORY_PAGE_INVALID')
            for raw in page['list']:
                value=member(raw,parent);uid=value['user_id']
                if reader.evidence_kind=='synthetic_fixture' and 'aliases' in raw:
                    aliases=raw['aliases']
                    if type(aliases) is not list or len(aliases)>8:raise DirectoryError('DIRECTORY_ALIAS_INVALID')
                    value['aliases']=sorted({word(alias,16) for alias in aliases})
                if uid in seen_members:raise DirectoryError('DIRECTORY_PAGE_DUPLICATE_MEMBER')
                seen_members.add(uid)
                if uid in employees and any(employees[uid].get(field)!=value.get(field) for field in ('name','aliases')):raise DirectoryError('DIRECTORY_MEMBER_CONFLICT')
                memberships+=1
                if memberships>200000:raise DirectoryError('DIRECTORY_LIMIT_EXCEEDED')
                employees[uid]=value;observed.setdefault(uid,set()).add(parent)
                if len(employees)>max_employees:raise DirectoryError('DIRECTORY_LIMIT_EXCEEDED')
            member_pages+=1;receipts.append({'department_id':parent,'cursor':cursor,'has_more':page['has_more'],'count':len(page['list'])})
            if not page['has_more']:break
            nxt=page.get('next_cursor')
            if type(nxt) is not int or nxt<0 or nxt in seen_cursors:raise DirectoryError('DIRECTORY_CURSOR_LOOP')
            cursor=nxt
        else:raise DirectoryError('DIRECTORY_PAGE_LIMIT_EXCEEDED')
    for uid,value in employees.items():
        value['department_ids']=sorted(observed[uid])
        if len(value['department_ids'])>100:raise DirectoryError('DIRECTORY_MEMBERSHIP_INVALID')
    return {'root_source_id':root,'departments':departments,'employees':employees,
            'proof':{'completed_department_ids':sorted(scanned),'member_pages':member_pages,'page_receipts':receipts,'all_children_scanned':True,'all_member_pages_closed':True}}
