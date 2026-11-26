/** Minimum runtime: Chromium 88 / Safari 14.1.
 * These engines parse the app but lack timeout, randomUUID, at and hasOwn.
 * Patch only missing APIs; keep native implementations and secure randomness.
 */
if (!('timeout' in AbortSignal)) {
  Object.defineProperty(AbortSignal, 'timeout', {configurable:true,writable:true,value:(ms:number) => {
    if (!Number.isSafeInteger(ms) || ms < 0) throw new RangeError('Invalid timeout');
    const controller = new AbortController();
    setTimeout(() => {
      let reason:Error;
      try { reason = new DOMException('signal timed out', 'TimeoutError'); }
      catch { reason = new Error('signal timed out'); reason.name = 'TimeoutError'; }
      // Older AbortController.abort ignores its argument and has no reason getter.
      if (!('reason' in controller.signal)) Object.defineProperty(controller.signal, 'reason', {value:reason,configurable:true});
      controller.abort(reason);
    }, ms);
    return controller.signal;
  }});
}
if (typeof crypto !== 'undefined' && !('randomUUID' in crypto) && 'getRandomValues' in crypto) {
  Object.defineProperty(crypto, 'randomUUID', {configurable:true,writable:true,value:() => {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
  }});
}
if (!('at' in Array.prototype)) {
  Object.defineProperty(Array.prototype, 'at', {configurable:true,writable:true,value:function(this:unknown[], index:number) {
    'use strict';
    if (this == null) throw new TypeError('Array.at called on null or undefined');
    const object = Object(this);
    const lengthNumber = +object.length;
    const length = Number.isNaN(lengthNumber) || lengthNumber <= 0 ? 0 : Math.min(Math.floor(lengthNumber), Number.MAX_SAFE_INTEGER);
    const number = +index;
    const integer = Number.isNaN(number) ? 0 : Math.trunc(number);
    const offset = integer < 0 ? length + integer : integer;
    return offset < 0 || offset >= length ? undefined : object[offset];
  }});
}
if (!('at' in String.prototype)) {
  Object.defineProperty(String.prototype, 'at', {configurable:true,writable:true,value:function(this:string, index:number) {
    'use strict';
    if (this == null) throw new TypeError('String.at called on null or undefined');
    if (typeof this === 'symbol') throw new TypeError('Cannot convert Symbol to string');
    const string = String(this);
    const number = +index;
    const integer = Number.isNaN(number) ? 0 : Math.trunc(number);
    const offset = integer < 0 ? string.length + integer : integer;
    return offset < 0 || offset >= string.length ? undefined : string.charAt(offset);
  }});
}
if (!('hasOwn' in (Object as object))) {
  Object.defineProperty(Object, 'hasOwn', {configurable:true,writable:true,value:(object:unknown, key:PropertyKey) => Object.prototype.hasOwnProperty.call(object, key)});
}
