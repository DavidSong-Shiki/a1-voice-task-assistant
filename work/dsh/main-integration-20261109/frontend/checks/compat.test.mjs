/**
 * Test compat.ts polyfills in isolated VM contexts with missing or native browser APIs.
 * Fake abort controllers and Node Web Crypto cover legacy behavior and secure UUID generation.
 * Existing native implementations must retain their original references.
 */
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {webcrypto} from 'node:crypto';
import ts from 'typescript';
const source=ts.transpileModule(readFileSync(new URL('../src/compat.ts',import.meta.url),'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.None}}).outputText;
/** Load compatibility helpers in a VM with the requested native or legacy API fakes. */
function context({missing=true,secure=true,legacy=false,domException=true}={}) {
 const crypto=secure?{getRandomValues:/** Fill the supplied array using Node Web Crypto in the secure-context fake. */array=>webcrypto.getRandomValues(array)}:{};
 if(!missing)crypto.randomUUID=/** Delegate UUID generation to the native implementation for identity-preservation checks. */()=>webcrypto.randomUUID();
 const c=vm.createContext({AbortController:legacy?/** Model a legacy abort controller whose abort operation only flips the signal flag. */class {/** Create the legacy non-aborted signal used to test timeout compatibility. */constructor(){this.signal={aborted:false};}/** Mark the legacy fake signal as aborted. */abort(){this.signal.aborted=true;}}:AbortController,AbortSignal:/** Provide an empty AbortSignal constructor so timeout support must be installed. */class {},crypto,DOMException:domException?DOMException:undefined,setTimeout});
 // Remove APIs only inside this VM so other tests retain their native implementations.
 if(missing)vm.runInContext('delete Array.prototype.at;delete String.prototype.at;delete Object.hasOwn',c);
 else vm.runInContext('AbortSignal.timeout=()=>{};globalThis.before=[AbortSignal.timeout,crypto.randomUUID,Array.prototype.at,String.prototype.at,Object.hasOwn]',c);
 vm.runInContext(source,c);return c;
}
for(const legacy of [false,true])for(const domException of [false,true]){
 const c=context({legacy,domException});
 const signal=vm.runInContext('AbortSignal.timeout(2)',c);
 assert.equal(signal.aborted,false);await new Promise(/** Wait for asynchronous timeout behavior before asserting the aborted signal. */resolve=>setTimeout(resolve,20));
 assert.equal(signal.aborted,true);assert.equal(signal.reason.name,'TimeoutError');
 assert.equal(signal.reason.message,'signal timed out');
}
const c=context();
for(let i=0;i<100;i++)assert.match(vm.runInContext('crypto.randomUUID()',c),/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
assert.equal(vm.runInContext("'randomUUID' in crypto",context({secure:false})),false);
for(const expression of [
 '[1,2,3].at(-1)===3','[1,2,3].at(-3)===1','[1].at(1)===undefined','[1].at(-2)===undefined','[1].at(Infinity)===undefined','[1].at(NaN)===1','[1,2].at(1.9)===2',
 "'abc'.at(-1)==='c'","'abc'.at(3)===undefined","'abc'.at(-4)===undefined","'😀'.at(0)==='\\ud83d'", "Array.prototype.at.call({0:'x',length:1},0)==='x'",
 "Object.hasOwn({x:1},'x')", "!Object.hasOwn(Object.create({x:1}),'x')", "Object.hasOwn(Object.assign(Object.create(null),{x:1}),'x')",
 "!Object.getOwnPropertyDescriptor(Array.prototype,'at').enumerable", "!Object.getOwnPropertyDescriptor(String.prototype,'at').enumerable"
])assert.equal(vm.runInContext(expression,c),true,expression);
for(const expression of ['Array.prototype.at.call(null,0)','String.prototype.at.call(undefined,0)','[1].at(1n)',"'a'.at(1n)",'Object.hasOwn(null,"x")'])assert.throws(/** Evaluate an invalid operation and expose its expected type error. */()=>vm.runInContext(expression,c),{name:'TypeError'});
const native=context({missing:false});
assert.equal(vm.runInContext('[AbortSignal.timeout,crypto.randomUUID,Array.prototype.at,String.prototype.at,Object.hasOwn].every((fn,i)=>fn===before[i])',native),true);
console.log('PASS: timeout/reason (modern + legacy controller, DOMException + Error), UUID/security, at/spec edges, hasOwn, non-enumerability, native references');
