/**
 * Provide recording, person-selection, attachment, and review fixtures for browser checks.
 * formal-contract.mjs and preview-server.mjs call the returned request handler.
 * Keep changes in memory; enforce fixture CSRF, versions, and idempotency on mutations.
 */
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';

const sha=/** Return the SHA-256 hex digest used to bind fixture content or receipts. */value=>createHash('sha256').update(value).digest('hex');
/** Create an in-memory fixture handler for recordings, attachments, and person selection. */
export function independentFixture({task,recId,stamp,expanded=false}) {
  const path='/api/v1/leader';
  const recordingPath=path+'/recordings/'+recId;
  const roster='b'.repeat(64);
  const assignee={id:'employee-ops',name:'陈明',department:'运维部'};
  const selection={
    id:recId,recording_id:recId,recording_version:3,selection_version:1,state:'pending',original_text:'请陈明核对巡检结果，明确不设截止时间。',
    mention:'陈明',roster_revision:roster,action_id:'verified-action',scope:'workbench_only',blocked_code:null,synthetic:true,
    authorization_revision:2,formal_directory:true,dispatched:false,stale:false,candidates:[assignee,{id:'employee-project',name:'陈明',department:'项目部'}],
  };
  const audio=Buffer.alloc(44);
  audio.write('RIFF');audio.writeUInt32LE(36,4);audio.write('WAVEfmt ',8);audio.writeUInt32LE(16,16);
  audio.writeUInt16LE(1,20);audio.writeUInt16LE(1,22);audio.writeUInt32LE(8000,24);audio.writeUInt32LE(16000,28);
  audio.writeUInt16LE(2,32);audio.writeUInt16LE(16,34);audio.write('data',36);
  const record={id:recId,version:3,created_at:stamp,title:'同名人员核对录音',filename:'核对.wav',mime_type:'audio/wav',sha256:sha(audio),
    audio_url:recordingPath+'/audio',deleted:false,dispatch:{state:'not_dispatched',scope:'workbench_only',resource_ids:[],revision:0,notifications_sent:false},
    workflow:{state:'needs_attention',phase:null,code:'PERSON_SELECTION_REQUIRED',terminal:true,retry_allowed:false,
      person_selection:{id:recId,state:'pending',url:path+'/person-selections/'+recId}},
    instruction:null,transcript:{text:selection.original_text,completeness:'full',evidence_kind:'synthetic_fixture'},
  };
  const completedId='99999999-9999-4999-8999-999999999999';
  const completedRecording={...record,id:completedId,title:'已处理录音 · 含原文版本',audio_url:path+'/recordings/'+completedId+'/audio',
    workflow:{state:'succeeded',phase:'complete',terminal:true,retry_allowed:false},
    dispatch:{state:'updated',scope:'workbench_only',resource_ids:[task.id],revision:2,notifications_sent:false},
    instruction:{text:'已核对巡检工作，保留当前工作台事项。',input_id:'local-editor-completed',version:2,state:'confirmed',origin:'owner_text',
      history:[{revision:1,text:'原指令版本，请核对巡检工作。',changed_at:stamp}],
      resources:[{resource_id:task.id,resource_kind:'task',version:task.version,category:'execution',title:task.title,status:task.status}],query_receipts:[]},
  };
  const files=new Map(), memo=new Map();
  const capabilities={enabled:true,max_document_bytes:20*1024**2,max_photo_input_bytes:20*1024**2,max_files:9,max_total_input_bytes:50*1024**2,
    max_photo_output_bytes:2*1024**2,max_photo_edge:2048,max_photo_pixels:40000000,allowed_extensions:['.pdf','.jpg','.png','.docx'],heic_supported:false,staging_ttl_seconds:3600};
  const download=/** Send synthetic bytes with their media type and attachment filename. */(res,bytes,type,filename)=>{
    res.writeHead(200,{'Content-Type':type,'Content-Disposition':`attachment; filename="${filename}"`});res.end(bytes);
  };
  const baseAttachment=path+'/tasks/'+task.id+'/attachments/';
  /** Store attachment bytes and metadata, then return the staged metadata. */
  function staged(dto,bytes){files.set(dto.id,{dto,bytes});return dto;}
  const sample=Buffer.from('%PDF-1.4\n% Synthetic independent fixture\n%%EOF');
  staged({id:'77777777-7777-4777-8777-777777777777',filename:'fixture.pdf',media_type:'application/pdf',kind:'document',
    byte_size:sample.length,original_byte_size:sample.length,sha256:sha(sample),uploaded_at:stamp,uploaded_by:{id:'contract-leader',role:'leader'},
    attached_at:stamp,event_id:'fixture-review',event_type:'review',download_url:baseAttachment+'77777777-7777-4777-8777-777777777777'},sample);
  return /** Handle fixture recording, attachment, review, and selection routes; return false when unhandled. */({req,res,url,raw,body,json})=>{
    const p=url.pathname;
    if(!p.startsWith(path)&&!p.startsWith('/api/v1/demo-mvp/tasks/'))return false;
    if(req.method!=='GET')assert.equal(req.headers['x-csrf-token'],'local-contract');
    // Replay the stored fixture result before applying any mutation a second time.
    if(body?.idempotency_key&&memo.has(body.idempotency_key)){json(res,200,memo.get(body.idempotency_key));return true;}
    const ack=/** Memoize keyed fixture results and send a successful JSON response. */value=>{if(body?.idempotency_key)memo.set(body.idempotency_key,value);json(res,200,value);};
    const reject=/** Send the requested fixture error code and HTTP status. */(code,status=409)=>json(res,status,{error:{code}});
    if(p===path+'/attachments/capabilities')ack(capabilities);
    else if(p===path+'/tasks/'+task.id)ack({...task,attachments:[...files.values()].map(/** Extract staged attachment metadata from its stored bytes. */x=>x.dto).filter(/** Select only attachments already linked to a task event. */dto=>dto.attached_at)});
    else if(p.startsWith(baseAttachment)){
      const id=p.slice(baseAttachment.length),entry=files.get(id);
      if(req.method==='PUT'){
        const filename=decodeURIComponent(req.headers['x-a1-filename']||'');
        if(!filename.toLowerCase().endsWith('.pdf')||!raw.subarray(0,5).equals(Buffer.from('%PDF-')))reject('ATTACHMENT_FORMAT_INVALID',422);
        else ack(staged({id,filename,media_type:'application/pdf',byte_size:raw.length,original_byte_size:raw.length,sha256:sha(raw),kind:'document',
          uploaded_at:stamp,uploaded_by:{id:'contract-leader',role:'leader'},attached_at:null,event_id:null,event_type:null,download_url:p},raw));
      }else if(!entry)reject('ATTACHMENT_NOT_FOUND',404);
      else if(req.method==='DELETE'){
        if(entry.dto.attached_at)reject('ATTACHMENT_ALREADY_LINKED');else {files.delete(id);ack({id,state:'discarded'});}
      }else if(req.method==='GET'&&entry.dto.attached_at)download(res,entry.bytes,entry.dto.media_type,'fixture.pdf');
      else reject('ATTACHMENT_NOT_FOUND',404);
    }else if(p==='/api/v1/demo-mvp/tasks/'+task.id+'/review'&&req.method==='POST'){
      if(body.version!==task.version)reject('VERSION_CONFLICT');
      else {
        for(const id of body.attachment_ids??[]){
          const entry=files.get(id);
          if(!entry||entry.dto.attached_at){reject('ATTACHMENT_NOT_FOUND',404);return true;}
          Object.assign(entry.dto,{attached_at:stamp,event_id:'mock-review-2',event_type:'review'});
        }
        task.version++;task.status=body.decision==='accept'?'completed':'returned';task.reviews=[{decision:body.decision,reason:body.reason,updated_at:stamp}];ack(task);
      }
    }else if(p===path+'/recordings'&&req.method==='GET'){
      const visibility=url.searchParams.get('visibility')??'active';ack({items:[...(visibility==='all'||record.deleted===(visibility==='deleted')?[record]:[]),...(expanded&&visibility!=='deleted'?[completedRecording]:[])],visibility});
    }else if(expanded&&p===path+'/recordings/'+completedId)ack(completedRecording);
    else if(expanded&&p===path+'/recordings/'+completedId+'/audio'&&req.method==='GET')download(res,audio,'audio/wav','fixture.wav');
    else if(p===recordingPath)ack(record);
    else if(p===recordingPath+'/audio'&&req.method==='GET')download(res,audio,'audio/wav','fixture.wav');
    else if(p===path+'/recordings/delete'&&req.method==='POST'){
      if(record.deleted||body.items?.length!==1||body.items[0].recording_id!==recId||body.items[0].version!==record.version)
        reject('RECORDING_BATCH_CONFLICT');
      else {
        record.deleted=true;record.version++;record.deleted_at=stamp;selection.state='cancelled';record.workflow.person_selection.state='cancelled';
        ack({items:[record],operation:'deleted',tasks_preserved:true,external_notifications_sent:false});
      }
    // Restoration preserves tasks and requires manual review instead of resuming dispatch.
    }else if(p===recordingPath+'/restore'&&req.method==='POST'){
      if(!record.deleted||body.version!==record.version)reject('VERSION_CONFLICT');
      else {
        record.deleted=false;record.version++;record.deleted_at=null;Object.assign(record.workflow,{state:'blocked',phase:'complete',code:'RESTORED_RECORDING_MANUAL_REVIEW_REQUIRED'});
        ack({recording:record,operation:'restored',tasks_preserved:true,automatic_processing_resumed:false});
      }
    }else if(p===path+'/person-selections/'+recId&&req.method==='GET'){
      if(record.deleted)reject('NOT_FOUND',404);else ack({...selection,recording_version:record.version});
    }else if(p===path+'/person-selections/'+recId+'/select'&&req.method==='POST'){
      const candidate=selection.candidates.find(/** Find the explicitly selected fixture candidate by identifier. */person=>person.id===body.candidate_id);
      // Bind selection to the exact recording, roster, authorization, and action snapshot.
      if(!candidate||record.deleted||selection.state!=='pending'||body.recording_version!==record.version||body.selection_version!==selection.selection_version||
        body.roster_revision!==roster||body.authorization_revision!==2||body.action_id!==selection.action_id)reject('PERSON_SELECTION_CONFLICT');
      else {
        const resource={resource_id:task.id,resource_kind:'task',category:'execution',action_id:selection.action_id,title:'核对巡检结果',version:task.version,status:'open',assignee:candidate,no_due:true};
        selection.state='applied';selection.selection_version++;selection.dispatched=true;record.version++;
        record.instruction={input_id:'fixture-person-input',version:1,state:'confirmed',text:selection.original_text,revision:0,resources:[resource],history:[],query_receipts:[],origin:'owner_selection'};
        Object.assign(record.workflow,{state:'succeeded',phase:'complete',code:null,person_selection:{id:recId,state:'applied'}});
        record.dispatch={...record.dispatch,state:'dispatched',resource_ids:[task.id]};
        ack({recording:record,instruction:record.instruction,operation:'created',resources:[resource],simulation:true,external_notifications_sent:false,selection:{...selection,recording_version:record.version}});
      }
    }else return false;
    return true;
  };
}
