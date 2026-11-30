/**
 * Installs a randomUUID fallback for the local HTTP preview environment.
 * Runs for its side effect and leaves an existing implementation intact.
 */
// Local HTTP preview only. No production source is changed.
if(!globalThis.crypto.randomUUID)Object.defineProperty(globalThis.crypto,'randomUUID',{value:/** Generate a UUID from cryptographic random bytes for preview compatibility. */ ()=>('10000000-1000-4000-8000-100000000000').replace(/[018]/g,/** Convert the matched text to its normalized numeric representation. */ c=>(+c^crypto.getRandomValues(new Uint8Array(1))[0]&15>>+c/4).toString(16))});
export {};
