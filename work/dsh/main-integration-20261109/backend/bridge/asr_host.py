"""Host-only ASR worker: pinned upload and exact returned-ID read templates."""
import argparse,fcntl,hashlib,json,os,re,shutil,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'bridge')]
from host import Host
from app.bridge_protocol import BridgeError,read_private,private_dir,publish,signed,verified,safe_path
from app.asr_protocol import root as asr_root,configuration
from app.dws_result import basic_result,transcript_result
from app.asr_result import upload_payload

class ASRHost(Host):
    def __init__(self,path):
        super().__init__(path);self.asr_root=asr_root(self.state);self.events=[];self.upload_file=None

    def begin_capture(self,request,kind):
        if kind not in ('asr-upload','basic','transcript') or not re.fullmatch('[a-f0-9]{32}',request['attempt_id']):raise BridgeError('ASR_CAPTURE_INVALID')
        parent=private_dir(self.config_path.parent/'command-results',create=True)
        directory=parent/(request['attempt_id']+'-'+kind)
        directory.mkdir(mode=0o700)
        handles={}
        try:
            for name in ('stdout','stderr'):
                handles[name]=os.open(directory/(name+'.bin'),os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            publish(directory/'meta.json',{'version':1,'job_id':request['job_id'],'attempt_id':request['attempt_id'],'command_kind':kind,'mode':self.control['mode'],'instance_id':request['instance_id'],'generation':request['generation'],'audio_sha256':request['audio_sha256'],'state':'reserved','private_only':True})
            return {'directory':directory,'handles':handles,'closed':False}
        except BaseException:
            for fd in handles.values():os.close(fd)
            raise

    def finish_capture(self,capture,stdout,stderr,returncode,complete):
        if capture is None or capture['closed']:return
        try:
            for name,data,limit in (('stdout',stdout,1048576),('stderr',stderr,65536)):
                with os.fdopen(capture['handles'].pop(name),'wb') as stream:
                    stream.write(data[:limit]);stream.flush();os.fsync(stream.fileno())
            meta=read_private(capture['directory']/'meta.json',8192)
            meta.update(state='captured',returncode=returncode,complete_output=complete,stdout_bytes=len(stdout),stderr_bytes=len(stderr),stdout_truncated=len(stdout)>1048576,stderr_truncated=len(stderr)>65536,stdout_sha256=hashlib.sha256(stdout[:1048576]).hexdigest(),stderr_sha256=hashlib.sha256(stderr[:65536]).hexdigest())
            publish(capture['directory']/'meta.json',meta,replace=True)
        finally:
            for fd in capture['handles'].values():os.close(fd)
            capture['handles'].clear();capture['closed']=True

    def cancelled(self,request):
        self.active();configuration(self.state,self.control['instance_id'])
        if time.time()>=request['expires_at']:raise BridgeError('READ_DEADLINE_EXCEEDED')
        path=self.asr_root/'cancel'/(request['attempt_id']+'.json')
        if path.exists():
            if verified(read_private(path,8192),self.control['key'])!=request:raise BridgeError('CANCEL_BINDING_MISMATCH')
            raise BridgeError('READ_CANCELLED')

    def command(self,request,kind):
        if kind!='asr-upload':return super().command(request,kind)
        if self.upload_file is None:raise BridgeError('ASR_UPLOAD_FILE_INVALID')
        return [self.config['binary'],'minutes','+upload','--file',str(self.upload_file),'--title','A1-ASR-'+request['job_id'],'--enable-message-card=false','--complete-timeout','90','--poll-interval','2','--profile',self.config['profile'],'--format','json','--timeout','20','--yes']

    def fixture(self,request):
        data=read_private(Path(self.config['fixture_dir'])/'asr-fixture.json',131072)
        case=data.get(request['audio_sha256'],data.get('default'))
        if type(case) is not dict:raise BridgeError('ASR_FIXTURE_MISSING')
        return case

    def validate(self,request):
        control,cfg=configuration(self.state,self.control['instance_id']);self.control=control
        fields=set('instance_id generation binding_id profile_ref leader_id version job_id recording_id resource_id action attempt_id expires_at audio_sha256 byte_size mime_type read_number'.split())
        if type(request) is not dict or set(request)!=fields or request['version']!=1:raise BridgeError('ASR_REQUEST_INVALID')
        for key in ('instance_id','generation','binding_id','profile_ref','leader_id'):
            if request[key]!=control[key]:raise BridgeError('ASR_BINDING_REVOKED')
        if request['action'] not in ('upload','read') or not re.fullmatch('[a-f0-9-]{36}',request['job_id']) or not re.fullmatch('[a-f0-9-]{36}',request['recording_id']):raise BridgeError('ASR_REQUEST_INVALID')
        if type(request['expires_at']) is not int or not time.time()<request['expires_at']<=control['expires_at'] or request['expires_at']>time.time()+125:raise BridgeError('ASR_DEADLINE_INVALID')
        if not re.fullmatch('[a-f0-9]{64}',request['audio_sha256']) or type(request['byte_size']) is not int or not 0<request['byte_size']<=20971520:raise BridgeError('ASR_REQUEST_INVALID')
        if request['action']=='read' and (type(request['read_number']) is not int or not 1<=request['read_number']<=cfg['read_limit'] or not re.fullmatch('[A-Za-z0-9_-]{1,256}',request['resource_id'])):raise BridgeError('ASR_REQUEST_INVALID')
        number=1 if request['action']=='upload' else request['read_number'];wanted=hashlib.sha256((request['job_id']+':'+request['action']+':'+str(number)).encode()).hexdigest()[:32]
        if request['attempt_id']!=wanted:raise BridgeError('ASR_ATTEMPT_INVALID')
        if cfg['allowed_audio_sha256'] and request['audio_sha256'] not in cfg['allowed_audio_sha256']:raise BridgeError('ASR_AUDIO_OUTSIDE_SCOPE')
        return cfg

    def process_asr(self,path):
        output=self.asr_root/'results'/path.name;claim=self.asr_root/'claimed'/path.name
        if output.exists():return
        self.control=self.active();request=verified(read_private(path,8192),self.control['key']);cfg=self.validate(request)
        result={'request':request,'mode':self.control['mode'],'status':'unknown','code':'ASR_'+request['action'].upper()+'_OUTCOME_UNKNOWN'}
        if claim.exists():publish(output,signed(result,self.control['key']));return
        publish(claim,signed(request,self.control['key']))
        try:
            self.cancelled(request)
            if request['action']=='upload':
                source=safe_path(self.state/'media'/(request['recording_id']+'-'+request['audio_sha256']+'.audio'))
                if not source.is_file() or source.stat().st_size!=request['byte_size'] or hashlib.sha256(source.read_bytes()).hexdigest()!=request['audio_sha256']:raise BridgeError('ASR_UPLOAD_FILE_INVALID')
                if cfg.get('live_trial'):
                    if request['audio_sha256'] not in cfg['allowed_audio_sha256']:raise BridgeError('ASR_AUDIO_OUTSIDE_SCOPE')
                    scope=self.asr_root/'claimed'/('scope-'+self.control['generation']+'.json')
                    if scope.exists():raise BridgeError('ASR_TRIAL_UPLOAD_BUDGET_EXHAUSTED')
                    publish(scope,signed(request,self.control['key']))
            self.events.append({'operation':request['action'],'job_id':request['job_id'],'attempt_id':request['attempt_id']})
            self.audit(request,'asr_'+request['action']+'_started')
            if self.control['mode']=='synthetic_fixture':
                case=self.fixture(request);task='synthetic-asr-'+request['job_id']
                if request['action']=='upload':
                    selected=case.get('upload',{'state':'complete'})
                    if selected.get('state')=='complete':result.update(status='complete',code=None,task_uuid=task,size_bytes=request['byte_size'],verified=True)
                    else:result.update(status='unknown',code=selected.get('code','ASR_UPLOAD_OUTCOME_UNKNOWN'))
                else:
                    options=case.get('reads',[])
                    if not options:raise BridgeError('ASR_FIXTURE_MISSING')
                    selected=options[min(request['read_number']-1,len(options)-1)]
                    if selected.get('state')=='pending':result.update(status='pending',code='ASR_PROVIDER_PENDING',task_uuid=request['resource_id'],retryable=selected.get('retryable'),evidence=selected.get('evidence'))
                    elif selected.get('state')=='complete':
                        body=selected.get('text');pages=selected.get('pages',1)
                        if type(body) is not str or not body.strip():result.update(status='unknown',code='ASR_TRANSCRIPT_EMPTY_UNCLASSIFIED')
                        else:result.update(status='complete',code=None,metadata={'resource_id':request['resource_id'],'recording_time_verified':False},transcript={'text':body,'pages':pages,'pagination_complete':True,'endpoint_exhausted':True})
                    else:result.update(status='unknown' if selected.get('state')=='unknown' else 'failed',code=selected.get('code','ASR_PROVIDER_FAILED'))
            elif request['action']=='upload':
                if not (cfg['verified'] or cfg.get('live_trial')) or not cfg['upload_contract_enabled']:raise BridgeError('ASR_UPLOAD_CONTRACT_UNVERIFIED')
                ext={'audio/wav':'.wav','audio/x-wav':'.wav','audio/webm':'.webm','audio/ogg':'.ogg','audio/mp4':'.m4a','audio/mpeg':'.mp3'}.get(request['mime_type'])
                if not ext:raise BridgeError('ASR_UPLOAD_FILE_INVALID')
                source=safe_path(self.state/'media'/(request['recording_id']+'-'+request['audio_sha256']+'.audio'))
                if not source.is_file() or source.stat().st_size!=request['byte_size'] or hashlib.sha256(source.read_bytes()).hexdigest()!=request['audio_sha256']:raise BridgeError('ASR_UPLOAD_FILE_INVALID')
                folder=private_dir(self.config_path.parent/'asr-upload-files',create=True);self.upload_file=folder/(request['job_id']+ext)
                if not self.upload_file.exists():
                    with self.upload_file.open('xb') as dest:os.chmod(self.upload_file,0o600);dest.write(source.read_bytes());dest.flush();os.fsync(dest.fileno())
                if hashlib.sha256(self.upload_file.read_bytes()).hexdigest()!=request['audio_sha256']:raise BridgeError('ASR_UPLOAD_FILE_INVALID')
                self.calls=0;raw=self.run(request,'asr-upload');data=upload_payload(raw)
                if type(data) is not dict or data.get('operation')!='minutes.upload' or data.get('sizeBytes')!=request['byte_size'] or type(data.get('taskUuid')) is not str or not re.fullmatch('[A-Za-z0-9_-]{1,256}',data['taskUuid']):raise BridgeError('ASR_UPLOAD_UNVERIFIED')
                # Keep a known response ID even if later completion/shape checks fail.
                attempts=data.get('uploadAttempts');complete_attempts=data.get('completeAttempts')
                counts={'upload_attempts':attempts if type(attempts) is int and 1<=attempts<=3 else None,'complete_attempts':complete_attempts if type(complete_attempts) is int and 1<=complete_attempts<=46 else None}
                result.update(task_uuid=data['taskUuid'],**counts)
                publish(self.asr_root/'checkpoints'/(request['job_id']+'.json'),signed({'task_uuid':data['taskUuid'],'audio_sha256':request['audio_sha256'],'job_id':request['job_id'],'generation':request['generation'],**counts},self.control['key']))
                if data.get('complete') is not True or data.get('verified') is not True or type(data.get('completeAttempts')) is not int or not 1<=data['completeAttempts']<=46 or type(data.get('uploadAttempts')) is not int or not 1<=data['uploadAttempts']<=3:raise BridgeError('ASR_UPLOAD_UNVERIFIED')
                result.update(status='complete',code=None,size_bytes=data['sizeBytes'],verified=True)
            else:
                checkpoint=verified(read_private(self.asr_root/'checkpoints'/(request['job_id']+'.json'),8192),self.control['key'])
                if checkpoint.get('task_uuid')!=request['resource_id'] or checkpoint.get('audio_sha256')!=request['audio_sha256'] or checkpoint.get('job_id')!=request['job_id'] or checkpoint.get('generation')!=request['generation']:raise BridgeError('ASR_REMOTE_ID_UNVERIFIED')
                self.calls=0;metadata=basic_result(self.run(request,'basic'),request['resource_id']);transcript=transcript_result(self.run(request,'transcript'),request['resource_id'])
                result.update(status='complete',code=None,metadata=metadata,transcript=transcript)
            self.cancelled(request)
            if result['status']=='complete' and request['action']=='upload' and self.control['mode']=='synthetic_fixture':publish(self.asr_root/'checkpoints'/(request['job_id']+'.json'),signed({'task_uuid':result['task_uuid'],'audio_sha256':request['audio_sha256'],'job_id':request['job_id'],'generation':request['generation']},self.control['key']))
        except BridgeError as error:
            result.update(status='unknown' if request['action']=='upload' or error.code in ('READ_DEADLINE_EXCEEDED','DWS_COMMAND_FAILED','DWS_TRANSCRIPT_EMPTY_OR_INVALID') else 'failed',code='ASR_TRANSCRIPT_EMPTY_UNCLASSIFIED' if error.code=='DWS_TRANSCRIPT_EMPTY_OR_INVALID' else error.code)
        except Exception:result.update(status='unknown',code='ASR_'+request['action'].upper()+'_OUTCOME_UNKNOWN')
        publish(output,signed(result,self.control['key']));self.audit(request,'asr_'+request['action']+'_finished',code=result.get('code'),status=result['status'])

    def step(self):
        self.heartbeat()
        for path in sorted((self.asr_root/'requests').glob('*.json')):
            if re.fullmatch(r'[a-f0-9]{32}\.json',path.name) and not (self.asr_root/'results'/path.name).exists():
                try:self.process_asr(path)
                except (BridgeError,OSError):continue

def main():
    p=argparse.ArgumentParser();p.add_argument('--host-config',required=True);p.add_argument('--once',action='store_true');a=p.parse_args();descriptor=None
    try:
        worker=ASRHost(a.host_config);descriptor=os.open(worker.asr_root/'worker.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600);fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            worker.step()
            if a.once:break
            time.sleep(.2)
    except KeyboardInterrupt:return 0
    except Exception:print('{"state":"stopped","code":"ASR_WORKER_STOPPED"}');return 2
    finally:
        if descriptor is not None:os.close(descriptor)

if __name__=='__main__':raise SystemExit(main())
