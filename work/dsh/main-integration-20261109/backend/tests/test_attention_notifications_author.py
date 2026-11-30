"""Exercise the C2 leader notification lifecycle through HTTPS ASGI requests.
Fresh synthetic personal identities and directly seeded records cover read state,
episode epochs, revision snapshots and personal backup validation.
Replays must recheck resource ownership and must not consume later events."""
from uuid import uuid4
from datetime import datetime,timedelta,timezone
import pytest
from test_personal_pilot import pilot
from test_leader_console import ok
L='/api/v1/leader/notifications'

def seed(pilot, *, due=True, title='合成关注任务'):
 """Seed an owned synthetic task, optionally overdue, to trigger attention synchronization."""
 from app import demo_mvp as m
 from app.personal_auth import user
 from app.models import Session
 actor=user(pilot.cfg)
 with Session() as db:
  row=m._new(db,'task',{'created_by':m.actor(actor),'assignee':m.member(db,'employee-a'),'title':title,'status':'open','due_at':(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat() if due else None,'no_due':not due,'input_id':None,'action_id':str(uuid4()),'progress':[]})
  db.commit();return row.id

def mutate(ident,**changes):
 """Persist selected record fields through the application's versioned update helper."""
 from app import demo_mvp as m
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:
  row=db.get(Record,ident);v=unpack(row);v.update(changes);m._cas(db,row,row.version,v);db.commit()

def listing(c,**kw):
    """Fetch and unwrap a notification listing with optional pagination or revision parameters."""
    return ok(c.get(L,params=kw))
def key():
    """Return a fresh idempotency key for a notification mutation."""
    return uuid4().hex

def test_baseline_current_read_and_reentry_epoch(pilot):
 """Treat initial attention as read, then create a new unread epoch after reentry."""
 c=pilot.login()[0];ident=seed(pilot)
 first=listing(c);assert first['unread_count']==0 and first['items'][0]['event_kind']=='current_attention'
 original=first['items'][0]['id'];mutate(ident,status='completed');listing(c)
 mutate(ident,status='open');again=listing(c)
 assert again['unread_count']==1 and len(again['items'])==2
 assert again['items'][0]['epoch']==2 and again['items'][0]['id']!=original

def test_new_event_full_count_pagination_read_and_no_idle_revision_churn(pilot):
 """Keep full unread counts across pages and avoid revision churn without new changes."""
 c=pilot.login()[0];listing(c)
 for _ in range(3):seed(pilot)
 first=listing(c,limit=1);assert first['unread_count']==3 and len(first['items'])==1
 second=listing(c,limit=1,cursor=first['next_cursor']);assert second['unread_count']==3 and second['items'][0]['id']!=first['items'][0]['id']
 unchanged=listing(c,after_revision=first['revision']);assert unchanged['unchanged'] and unchanged['items']==[]
 event=first['items'][0];body={'idempotency_key':key()};read=ok(c.post(L+'/'+event['id']+'/read',json=body));assert read['unread_count']==2
 assert ok(c.post(L+'/'+event['id']+'/read',json=body))==read
 assert c.get(L,params={'cursor':first['next_cursor']}).status_code==409

def test_bulk_snapshot_and_replay_cannot_consume_later_events(pilot):
 """Replay bulk reads against their original snapshot without consuming later events."""
 c=pilot.login()[0];listing(c)
 for _ in range(3):seed(pilot)
 first=listing(c,limit=1);body={'idempotency_key':key(),'expected_revision':first['revision']}
 result=ok(c.post(L+'/read-all',json=body));assert result['affected_count']==3 and result['unread_count']==0
 # Create a later event so replay cannot silently widen the original bulk-read snapshot.
 seed(pilot);now=listing(c);assert now['unread_count']==1
 replay=ok(c.post(L+'/read-all',json=body));assert replay['replayed'] and replay['affected_count']==3 and replay['unread_count']==1
 assert c.post(L+'/read-all',json={**body,'expected_revision':now['revision']}).status_code==409
 assert c.post(L+'/clear-all',json={'idempotency_key':key(),'expected_revision':first['revision']}).status_code==409
 assert listing(c)['unread_count']==1

def test_clear_soft_hidden_continuous_attention_no_rebirth_then_new_epoch(pilot):
 """Keep continuous cleared attention hidden until a new attention episode begins."""
 c=pilot.login()[0];listing(c);ident=seed(pilot);first=listing(c)
 result=ok(c.post(L+'/clear-all',json={'idempotency_key':key(),'expected_revision':first['revision']}));assert result['affected_count']==1
 assert listing(c)['items']==[]
 mutate(ident,current_blockers={'state':'reported','changed_at':datetime.now(timezone.utc).isoformat()});assert listing(c)['items']==[]
 # Ending the old episode is required before a new visible epoch may be born.
 mutate(ident,status='completed');listing(c);mutate(ident,status='open');latest=listing(c)
 assert latest['unread_count']==1 and latest['items'][0]['epoch']==2
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:assert unpack(db.get(Record,ident))['title']=='合成关注任务'

def test_revoked_resource_hidden_even_on_read_replay_and_csrf(pilot):
 """Hide revoked resources even on read replay and enforce CSRF and authentication."""
 c=pilot.login()[0];listing(c);ident=seed(pilot);first=listing(c);event=first['items'][0];body={'idempotency_key':key()}
 ok(c.post(L+'/'+event['id']+'/read',json=body));mutate(ident,created_by={'id':'other-owner','name':'非本人'})
 assert listing(c)['items']==[]
 assert c.post(L+'/'+event['id']+'/read',json=body).status_code==404
 c.headers.pop('X-CSRF-Token');assert c.post(L+'/clear-all',json={'idempotency_key':key(),'expected_revision':listing(c)['revision']}).status_code==403
 assert pilot.client().get(L).status_code==401

def test_personal_backup_keeps_archived_episode_state_and_plain_trial_rejects(pilot,tmp_path):
 """Preserve archived episodes in personal backup while rejecting plain trial export."""
 from app.personal_backup import backup_personal,restore_personal,validate_backup_personal
 from tools.state_cli import backup,StateError,ro_db
 from contextlib import closing
 import json
 c=pilot.login()[0];listing(c);seed(pilot);first=listing(c)
 ok(c.post(L+'/clear-all',json={'idempotency_key':key(),'expected_revision':first['revision']}))
 with pytest.raises(StateError,match='UNKNOWN_RECORD_KIND'):backup(pilot.state,tmp_path/'trial-export')
 dest=tmp_path/'personal-export';backup_personal(pilot.state,dest,private_config=pilot.private_config)
 _,meta=validate_backup_personal(dest,private_config=pilot.private_config);assert meta['counts']['leader_attention_event']==1
 target=tmp_path/'restored';restore_personal(dest,target,private_config=pilot.private_config)
 with closing(ro_db(target/'data/trial.sqlite3')) as db:
  data=json.loads(db.execute("SELECT data FROM records WHERE kind='leader_attention_event'").fetchone()[0]);assert data['hidden'] and data['epoch']==1
  assert not db.execute("SELECT 1 FROM records WHERE kind='personal_session'").fetchall()

def test_updated_title_advances_revision_without_new_unread_episode(pilot):
 """Advance the listing revision for title changes without creating a new unread episode."""
 c=pilot.login()[0];listing(c);ident=seed(pilot);first=listing(c)
 read=ok(c.post(L+'/'+first['items'][0]['id']+'/read',json={'idempotency_key':key()}))
 mutate(ident,title='合成更新标题');latest=listing(c,after_revision=read['revision'])
 assert not latest['unchanged'] and latest['items'][0]['task_title']=='合成更新标题'
 assert latest['unread_count']==0 and latest['items'][0]['epoch']==1

def test_backup_validator_rejects_cross_owner_and_bad_epoch(pilot,tmp_path):
 """Reject personal backups containing cross-owner attention or invalid epoch relations."""
 from app.personal_backup import backup_personal
 from tools.state_cli import StateError
 from app.models import Session,Record
 from app.service import unpack
 from sqlalchemy import select
 c=pilot.login()[0];listing(c);seed(pilot);listing(c)
 with Session() as db:
  event=db.scalar(select(Record).where(Record.kind=='leader_attention_event'));ident=event.id
 mutate(ident,owner_id='other-owner')
 with pytest.raises(StateError,match='ATTENTION_OWNER_SCOPE_INVALID'):backup_personal(pilot.state,tmp_path/'bad-owner',private_config=pilot.private_config)
 mutate(ident,owner_id='pilot-owner',epoch=99)
 with pytest.raises(StateError,match='ATTENTION_RELATION_INVALID'):backup_personal(pilot.state,tmp_path/'bad-epoch',private_config=pilot.private_config)


def test_recording_review_notification_is_owner_only_and_resolves_in_place(pilot):
 """Keep recording review notifications owner-only and resolve the same event in place."""
 from test_leader_console import recording
 c=pilot.login()[0];listing(c)
 item=recording(c)
 mutate(item['id'],workflow={'state':'needs_attention','code':'MODEL_ATTENTION_REQUIRED'})
 first=listing(c)
 event=next(entry for entry in first['items'] if entry.get('recording_id')==item['id'])
 assert event['type']=='recording_review' and event['reasons']==['recording_review']
 assert event['active'] and not event['read'] and event['task_id'] is None
 assert first['unread_count']==1
 assert listing(c,after_revision=first['revision'])['unchanged']
 assert pilot.client().get(L).status_code==401
 response=ok(c.post(L+'/'+event['id']+'/read',json={'idempotency_key':key()}))
 assert response['item']['read'] and response['unread_count']==0
 mutate(item['id'],workflow={'state':'succeeded'})
 resolved=listing(c)['items']
 assert len(resolved)==1 and resolved[0]['id']==event['id'] and not resolved[0]['active']
 mutate(item['id'],deleted=True)
 assert listing(c)['items']==[]
