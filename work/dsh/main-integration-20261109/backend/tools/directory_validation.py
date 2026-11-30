"""Validate sessionless directory records for tools.state_cli without application imports.
Check scope, graph relations, snapshot hashes and complete directory scan receipts.
Invalid backups fail through the caller-provided exception type."""
import hashlib,json,re
from datetime import datetime,timedelta

KINDS=frozenset({'leader_directory_control','leader_directory_sync','leader_directory_snapshot'})
# Serialize directory data deterministically for content hashes.
def canonical(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'))
# Return the SHA-256 of canonical directory data.
def digest(value):return hashlib.sha256(canonical(value).encode()).hexdigest()
# Derive a corporation-bound stable ID for a directory entity.
def stable(kind,corp,source):return 'dt-'+kind+'-'+hashlib.sha256((corp+'\0'+source).encode()).hexdigest()

def validate(records,personal,error):
    """Validate directory records and normalize malformed data errors to the supplied error type."""
    try:return _validate(records,personal,error)
    except error:raise
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):raise error('DIRECTORY_BACKUP_INVALID') from None

def _validate(records,personal,error):
    """Enforce directory provenance, scope, graph integrity, hashes and scan completeness."""
    def need(condition,code='DIRECTORY_BACKUP_INVALID'):
        """Raise the supplied validation error when an invariant fails."""
        if not condition:raise error(code)
    def at(raw):
        """Parse a timezone-aware timestamp or reject it with a directory timestamp error."""
        try:
            result=datetime.fromisoformat(raw)
            need(result.tzinfo is not None);return result
        except (ValueError,TypeError):raise error('DIRECTORY_BACKUP_TIMESTAMP_INVALID') from None
    directory={k:v for k,v in records.items() if v[0] in KINDS}
    if not directory:return
    need(personal is not None,'UNKNOWN_RECORD_KIND');controls=[]
    for ident,(kind,data) in directory.items():
        need(data.get('source_kind')=='dingtalk_directory' and type(data.get('synthetic')) is bool and data.get('provider')=='dingtalk','DIRECTORY_BACKUP_PROVENANCE_INVALID')
        need(data.get('directory_corp_id')==personal['organization_id'] and data.get('owner_scope_sha256')==personal['owner_scope_sha256'] and data.get('owner_id')=='pilot-owner' and data.get('created_by',{}).get('id')=='pilot-owner','DIRECTORY_BACKUP_OWNER_SCOPE_INVALID')
        if kind=='leader_directory_control':
            controls.append((ident,data));need(type(data.get('enabled')) is bool and type(data.get('authorization_revision')) is int and data['authorization_revision']>=1 and data.get('scope')=='all_enterprise_with_descendants')
            need(type(data.get('max_age_seconds')) is int and 60<=data['max_age_seconds']<=86400)
            need(isinstance(data.get('authorization_ref'),str) and data['authorization_ref']);at(data.get('updated_at'))
            for field,target in [('current_snapshot_id','leader_directory_snapshot'),('last_sync_id','leader_directory_sync'),('running_sync_id','leader_directory_sync')]:
                ref=data.get(field)
                if ref is not None:need(ref in directory and directory[ref][0]==target,'DIRECTORY_BACKUP_RELATION_INVALID')
        elif kind=='leader_directory_sync':
            need(data.get('state') in ('running','validated','review_required','failed','succeeded'))
            need(type(data.get('authorization_revision')) is int and data['authorization_revision']>=1)
            need(isinstance(data.get('authorization_generation'),str) and re.fullmatch('[a-f0-9]{32}',data['authorization_generation']))
            start=at(data.get('started_at'))
            if data.get('finished_at') is not None:need(at(data['finished_at'])>=start)
            if data.get('snapshot_id') is not None:need(data['snapshot_id'] in directory and directory[data['snapshot_id']][0]=='leader_directory_snapshot','DIRECTORY_BACKUP_RELATION_INVALID')
        else:
            need(data.get('state') in ('staged','active'))
            need(data.get('sync_id') in directory and directory[data['sync_id']][0]=='leader_directory_sync','DIRECTORY_BACKUP_RELATION_INVALID')
            payload=data.get('payload');need(type(payload) is dict)
            need(set(payload)=={'departments','employees','root_department_id','counts','proof'})
            need(data.get('content_sha256')==digest(payload),'DIRECTORY_BACKUP_CONTENT_INVALID')
            need(data.get('roster_revision')==digest({'corp':data['directory_corp_id'],'attempt':data['sync_id'],'payload':payload}),'DIRECTORY_BACKUP_REVISION_INVALID')
            # Reject snapshots whose expiry extends beyond the bounded 24-hour, five-second freshness window.
            start=at(data.get('sync_started_at'));synced=at(data.get('synced_at'));expiry=at(data.get('expires_at'));need(start<=synced<expiry<=synced+timedelta(seconds=86405))
            departments=payload['departments'];employees=payload['employees'];root=payload['root_department_id'];corp=data['directory_corp_id']
            need(type(departments) is dict and 1<=len(departments)<=2000 and root in departments)
            need(type(employees) is dict and len(employees)<=100000)
            for dep,info in departments.items():
                need(type(info) is dict and set(info)=={'id','source_dept_id','parent_id','name','name_origin'})
                need(info['id']==dep==stable('dept',corp,info['source_dept_id']))
                need(isinstance(info['name'],str) and 1<=len(info['name'])<=128)
                need(info['parent_id'] is None if dep==root else info['parent_id'] in departments)
                # Follow parent links to reject cycles before trusting the department tree.
                visited=set();key=dep
                while key is not None:
                    need(key not in visited,'DIRECTORY_BACKUP_TREE_INVALID');visited.add(key);key=departments[key]['parent_id']
            memberships=0;present=0
            for uid,person in employees.items():
                need(type(person) is dict)
                need(set(person) in ({'id','source_user_id','name','department_ids','availability','account_activated','identity_source'},{'id','source_user_id','name','department_ids','availability','account_activated','identity_source','missing_since'}))
                need(person['id']==uid==stable('user',corp,person['source_user_id']))
                need(isinstance(person['name'],str) and 1<=len(person['name'])<=80)
                need(person['availability'] in ('present','pending_verification') and person['identity_source']=='dingtalk')
                need(person['account_activated'] is None or type(person['account_activated']) is bool)
                ids=person['department_ids'];need(type(ids) is list and ids and len(ids)==len(set(ids)))
                if person['availability']=='present':
                    need(set(ids).issubset(departments));present+=1;memberships+=len(ids)
                else:at(person.get('missing_since'))
            need(payload['counts']=={'employees':present,'departments':len(departments)-1,'memberships':memberships},'DIRECTORY_BACKUP_COUNT_INVALID')
            proof=payload['proof'];need(type(proof) is dict and set(proof)=={'completed_department_ids','member_pages','page_receipts','all_children_scanned','all_member_pages_closed'})
            need(proof['all_children_scanned'] is True and proof['all_member_pages_closed'] is True)
            source_ids={v['source_dept_id'] for v in departments.values()}
            need(set(proof['completed_department_ids'])==source_ids and len(proof['completed_department_ids'])==len(source_ids))
            receipts=proof['page_receipts'];need(type(receipts) is list and proof['member_pages']==len(receipts))
            grouped={}
            for receipt in receipts:
                need(type(receipt) is dict and set(receipt)=={'department_id','cursor','has_more','count'})
                need(receipt['department_id'] in source_ids and type(receipt['cursor']) is int and receipt['cursor']>=0 and type(receipt['has_more']) is bool and type(receipt['count']) is int and 0<=receipt['count']<=100)
                grouped.setdefault(receipt['department_id'],[]).append(receipt)
            need(set(grouped)==source_ids)
            # Every department scan must begin at cursor zero and close its final page; partial rosters are invalid.
            for pages in grouped.values():
                need(pages[0]['cursor']==0 and pages[-1]['has_more'] is False and all(p['has_more'] for p in pages[:-1]))
                need(len({p['cursor'] for p in pages})==len(pages))
    need(len(controls)==1,'DIRECTORY_BACKUP_CONTROL_REQUIRED')
    ctl=controls[0][1]
    if ctl.get('current_snapshot_id'):
        current=directory[ctl['current_snapshot_id']][1];need(current['state']=='active' and current['synthetic']==ctl['synthetic'],'DIRECTORY_BACKUP_RELATION_INVALID')
