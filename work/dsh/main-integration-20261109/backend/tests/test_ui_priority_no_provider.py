"""Verify manual recording instructions when automatic providers are disabled.
Personal-pilot clients and synthetic uploads exercise the leader recording API
without ASR, model calls, or external I/O; edits must preserve audio and task identity."""
from test_personal_pilot import pilot
from test_recording_workflow_author import client, details, body, TEXT, NEW, L
from test_leader_console import recording, upload, ok

def test_disabled_automation_manual_instruction_updates_original_task(pilot):
    """Manual edits update one existing task idempotently while preserving audio with providers disabled."""
    c=client(pilot)
    r=details(c,ok(upload(c,recording(c))))
    assert r['workflow']['code']=='ASR_NOT_CONFIGURED'
    audio=c.get(r['audio_url']).content
    assert audio
    created=ok(c.post(L+'/recordings/'+r['id']+'/instruction',json=body(r,TEXT)))
    ident=created['resources'][0]['resource_id']
    current=details(c,created['recording'])
    edit=body(current,NEW)
    changed=ok(c.post(L+'/recordings/'+r['id']+'/instruction',json=edit))
    assert changed['operation']=='updated'
    assert changed['resources'][0]['resource_id']==ident
    assert ok(c.post(L+'/recordings/'+r['id']+'/instruction',json=edit))==changed
    tasks=ok(c.get('/api/v1/demo-mvp/tasks'))['items']
    assert len(tasks)==1 and tasks[0]['id']==ident
    assert changed['instruction']['history'][0]['text']==TEXT
    assert c.get(r['audio_url']).content==audio
    assert ok(c.get('/api/v1/demo-mvp/notifications'))['items']==[]
    from app import demo_mvp as m
    assert m.settings.mode=='personal_pilot'
    assert pilot.app.state.recording_transcriber is None
    assert pilot.app.state.recording_analyzer is None

def test_legacy_recording_without_workflow_keeps_audio_and_existing_manual_task(pilot):
    """A legacy recording without workflow metadata retains its audio and existing manual task."""
    c=client(pilot)
    saved=ok(upload(c,recording(c)))
    draft=ok(pilot.draft(c)[0])
    confirmed=ok(pilot.confirm(c,draft))
    ident=confirmed['results'][0]['resource_id']
    from app.models import Session,Record
    from app.service import unpack,dump
    with Session() as db:
        row=db.get(Record,saved['id']);v=unpack(row)
        v.pop('workflow',None)
        row.data=dump(v);db.commit()
    original=c.get(saved['audio_url']).content
    r=details(c,saved)
    assert r['id']==saved['id']
    assert c.get(r['audio_url']).content==original
    assert ok(c.get(L+'/tasks/'+ident))['id']==ident
    assert ok(c.get(L+'/tasks'))['total']==1
