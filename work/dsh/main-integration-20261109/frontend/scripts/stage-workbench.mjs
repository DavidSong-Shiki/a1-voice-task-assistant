// Stage both public entrypoints together. Employee and leader share /leader/assets/.
import {readFile,mkdir,copyFile,writeFile} from 'node:fs/promises';
import {resolve,dirname} from 'node:path';
import {createHash} from 'node:crypto';
const out=process.argv[2];if(!out)throw Error('Usage: node scripts/stage-workbench.mjs <new-output-directory>');
const target=resolve(out);await mkdir(target,{recursive:false});
const html=await readFile('dist/index.html','utf8');
const assets=[...html.matchAll(/(?:src|href)="\/leader\/([^" ]+\.(?:js|css))"/g)].map(m=>m[1]);
if(!assets.some(p=>p.endsWith('.js'))||!assets.some(p=>p.endsWith('.css')))throw Error('Missing production assets');
const files={'web/leader-mobile/index.html':'index.html','web/employee-mobile/index.html':'index.html'};
for(const asset of assets){if(asset.includes('..'))throw Error('Invalid asset path');files['web/leader-mobile/'+asset]=asset;}
const manifest={};for(const [dest,source]of Object.entries(files)){const p=resolve(target,dest);await mkdir(dirname(p),{recursive:true});await copyFile(resolve('dist',source),p);manifest[dest]=createHash('sha256').update(await readFile(p)).digest('hex');}
await writeFile(resolve(target,'candidate-files.json'),JSON.stringify(manifest,null,2));
console.log('Both workbench entrypoints staged; shared assets included.');
