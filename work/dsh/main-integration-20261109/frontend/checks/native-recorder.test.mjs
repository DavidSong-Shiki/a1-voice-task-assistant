/**
 * Test native-recorder.ts device gating, cached SDK preparation, and recording results.
 * Fake DingTalk SDK methods and a synthetic signing API replace native device services.
 * Preparation must be shared and stop results must contain a media identifier.
 */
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
globalThis.window={dd:{/** Provide the SDK capability marker without requesting real authentication. */requestAuthCode(){},/** Count SDK configuration calls to verify preparation is cached. */config(){configs++;},/** Schedule SDK readiness asynchronously to match the preparation contract. */ready(fn){queueMicrotask(fn);},/** Accept the unused SDK error listener in the successful preparation fake. */error(){},/** Retain the SDK completion callback for a synthetic automatic stop. */onRecordEnd(options){auto=options.success;},/** Check the native duration limit and report successful recording start. */startRecord(options){assert.equal(options.maxDuration,60);options.success();},/** Return the currently configured synthetic native recording result. */stopRecord(options){options.success(stopped);}}};
const api={api:/** Count signing requests and verify that URL fragments are excluded. */async path=>{requests++;assert.equal(path,'/api/v1/leader/native-audio/config?url='+encodeURIComponent('https://example.com/app/?x=1'));return {signature:'fixture'};}};
const first=prepareNative(api);assert.equal(first,prepareNative(api));await first;await prepareNative(api);
assert.equal(configs,1);assert.equal(requests,1);
let ended;await start(/** Capture the native automatic-stop result for normalization assertions. */value=>{ended=value;});auto({mediaId:'@auto',duration:60});assert.deepEqual(ended,{mediaId:'@auto',duration:60});
assert.deepEqual(await stop(),{mediaId:'@test',duration:9.9});
stopped={media_id:'@snake',duration:2};assert.deepEqual(await stop(),{mediaId:'@snake',duration:2});
stopped={duration:2};await assert.rejects(stop,/没有返回录音/);
console.log('native availability, cached config, auto end, mediaId/media_id and missing mediaId passed');
