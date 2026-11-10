// Fixture is opt-in, loopback-only, and never falls through to the HTTP adapter.
export const fixtureMode = ['127.0.0.1','localhost','[::1]'].includes(location.hostname) && new URLSearchParams(location.search).get('fixture')==='1';
let localAdapter;
export async function request(path, options={}) {
  if (!fixtureMode) return fetch(path,options);
  localAdapter ??= import('./fixture-adapter.js?v=directory-v4').then(m=>m.createFixtureAdapter());
  return (await localAdapter)(path,options);
}
