"""Additional host-only fixed, bounded search template for an armed test batch."""
import hashlib
import time
from pathlib import Path

from app.bridge_protocol import BridgeError,canonical,load_control,publish,read_private,signed,verified
from app.batch_contract import load_batch,parse_search
from app.bridge_protocol import approve_resources


class Discovery:
    def __init__(self,host):self.host=host

    def process(self,path):
        h=self.host;control=h.active();cfg=load_batch(h.state,control)
        request=verified(read_private(path,8192),control['key'])
        keys=set('version instance_id generation binding_id leader_id resource_id attempt_id expires_at batch_id round'.split())
        if type(request) is not dict or set(request)!=keys or request['version']!=1:raise BridgeError('INVALID_DISCOVERY_REQUEST')
        for key in ('instance_id','generation','binding_id','leader_id','batch_id'):
            if request[key]!=cfg[key]:raise BridgeError('BATCH_BINDING_MISMATCH')
        if (type(request['round']) is not int or not 0<=request['round']<6
                or request['resource_id']!='batch-'+cfg['batch_id']
                or type(request['expires_at']) is not int or not time.time()<request['expires_at']<=cfg['deadline']):raise BridgeError('BATCH_BUDGET_INVALID')
        wanted=hashlib.sha256((cfg['batch_id']+':'+str(request['round'])).encode()).hexdigest()[:32]
        if request['attempt_id']!=wanted:raise BridgeError('DISCOVERY_ATTEMPT_INVALID')
        output=h.root/'batch-results'/(wanted+'.json');claim=h.root/'batch-claimed'/(wanted+'.json')
        if output.exists():return
        result={'request':request,'mode':control['mode'],'status':'failed','code':'DISCOVERY_OUTCOME_UNKNOWN',
                'profile_ref':control['profile_ref'],'commands_started':0}
        if claim.exists():
            publish(output,signed(result,control['key']));return
        publish(claim,signed(request,control['key']))
        h.control=control;h.calls=0;h.discovery_cfg=cfg;h.discovery_cursor=None
        matches=[];other=0;hashes=[];pages=0;seen=set()
        try:
            for index in range(2):
                # Fixture route uses discovery-<round>-<page>.json, never calls CLI.
                h.discovery_fixture=f'discovery-{request["round"]}-{index}'
                data=parse_search(h.run(request,'discovery'),cfg)
                pages+=data['pages']
                if pages>2:raise BridgeError('DISCOVERY_PAGE_LIMIT')
                matches+=data['matches'];other+=data['non_target_count'];hashes.append(data['non_target_sha256'])
                if data['complete']:break
                cursor=data['cursor']
                if cursor in seen:raise BridgeError('DISCOVERY_CURSOR_LOOP')
                seen.add(cursor);h.discovery_cursor=cursor
            else:raise BridgeError('DISCOVERY_INCOMPLETE')
            # An exhausted result must contain a unique ID per exact title.
            by_title={}
            for item in matches:
                prior=by_title.get(item['title'])
                if prior and prior['resource_id']!=item['resource_id']:raise BridgeError('DISCOVERY_TITLE_AMBIGUOUS')
                by_title[item['title']]=item
            if len({v['resource_id'] for v in by_title.values()})!=len(by_title):raise BridgeError('DISCOVERY_ID_CONFLICT')
            h.cancelled(request);load_batch(h.state,h.active())
            targets={t['title']:t for t in cfg['manifest']['targets']}
            # Only the host can extend source IDs, after exact private batch match.
            current=load_control(h.state)
            for item in by_title.values():
                if item['resource_id'] not in current['allowed_resource_ids']:current['allowed_resource_ids'].append(item['resource_id'])
                target=targets[item['title']]
                h.config['expected'][item['resource_id']]={'title':item['title'],'duration_ms':target['duration_ms'],'tolerance_ms':250}
            if len(current['allowed_resource_ids'])>5:raise BridgeError('BATCH_SOURCE_LIMIT')
            publish(h.config_path,h.config,replace=True)
            h.control=approve_resources(h.state,[v['resource_id'] for v in by_title.values()],control['generation'])
            result.update(status='complete',code='DISCOVERY_COMPLETE',matches=list(by_title.values()),pages=pages,
                          endpoint_exhausted=True,non_target_count=other,
                          non_target_sha256=hashlib.sha256(canonical(hashes)).hexdigest())
        except BridgeError as error:result.update(code=error.code)
        except Exception:result.update(code='DISCOVERY_FAILED')
        finally:
            result['commands_started']=h.calls
            publish(output,signed(result,control['key']))
            h.audit(request,'discovery_finished',code=result['code'],commands_started=h.calls)
