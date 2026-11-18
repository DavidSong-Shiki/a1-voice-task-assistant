import {build} from 'esbuild';
import assert from 'node:assert/strict';
const code=await build({entryPoints:['src/native-recorder.ts'],bundle:true,write:false,platform:'node',format:'esm'});
const {nativeRecordingAvailable,prepareNative,start,stop}=await import('data:text/javascript;base64,'+Buffer.from(code.outputFiles[0].text).toString('base64'));
for(const [userAgent,expected] of [['iPhone DingTalk',true],['iPad DingTalk',true],['Android DingTalk',true],['HarmonyOS DingTalk',true],['Macintosh DingTalk',false],['Windows DingTalk',false],['iPhone Safari',false],['Android Chrome',false]]){
  Object.defineProperty(globalThis,'navigator',{value:{userAgent},configurable:true});
  assert.equal(nativeRecordingAvailable(),expected,userAgent);
}
globalThis.document={};globalThis.location={href:'https://example.com/app/?x=1#page=tasks'};
let configs=0,requests=0,stopped={mediaId:'@test',duration:9.9},auto;
globalThis.window={dd:{requestAuthCode(){},config(){configs++;},ready(fn){queueMicrotask(fn);},error(){},onRecordEnd(options){auto=options.success;},startRecord(options){assert.equal(options.maxDuration,60);options.success();},stopRecord(options){options.success(stopped);}}};
const api={api:async path=>{requests++;assert.equal(path,'/api/v1/leader/native-audio/config?url='+encodeURIComponent('https://example.com/app/?x=1'));return {signature:'fixture'};}};
const first=prepareNative(api);assert.equal(first,prepareNative(api));await first;await prepareNative(api);
assert.equal(configs,1);assert.equal(requests,1);
let ended;await start(value=>{ended=value;});auto({mediaId:'@auto',duration:60});assert.deepEqual(ended,{mediaId:'@auto',duration:60});
assert.deepEqual(await stop(),{mediaId:'@test',duration:9.9});
stopped={media_id:'@snake',duration:2};assert.deepEqual(await stop(),{mediaId:'@snake',duration:2});
stopped={duration:2};await assert.rejects(stop,/没有返回录音/);
console.log('native availability, cached config, auto end, mediaId/media_id and missing mediaId passed');
