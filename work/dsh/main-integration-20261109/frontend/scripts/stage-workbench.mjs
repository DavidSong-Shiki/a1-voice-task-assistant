// Stage the single /app/ entrypoint and every hashed build asset (including lazy chunks).
// Run `npm run build:app` first: it writes ../backend/web/app, which this script packages.
import {readFile,mkdir,copyFile,writeFile,readdir} from 'node:fs/promises';
import {resolve,dirname,relative} from 'node:path';
import {createHash} from 'node:crypto';
const out=process.argv[2];if(!out)throw Error('Usage: node scripts/stage-workbench.mjs <new-output-directory>');
const target=resolve(out);await mkdir(target);
const html=await readFile('../backend/web/app/index.html','utf8');
const referenced=[...html.matchAll(/(?:src|href)="\/app\/([^" ]+\.(?:js|css))"/g)].map(m=>m[1]);
if(!referenced.some(p=>p.endsWith('.js'))||!referenced.some(p=>p.endsWith('.css')))throw Error('Missing production assets');
async function walk(dir){const entries=await readdir(dir,{withFileTypes:true});const files=[];for(const entry of entries){const full=resolve(dir,entry.name);if(entry.isDirectory())files.push(...await walk(full));else files.push(full);}return files;}
const assets=(await walk(resolve('../backend/web/app/assets'))).map(file=>'assets/'+relative(resolve('../backend/web/app/assets'),file).split('\\').join('/'));
for(const asset of referenced)if(!assets.includes(asset))throw Error('Referenced asset not found: '+asset);
const files={'web/app/index.html':'index.html'};
for(const asset of assets)files['web/app/'+asset]=asset;
const manifest={};for(const [dest,source]of Object.entries(files)){const p=resolve(target,dest);await mkdir(dirname(p),{recursive:true});await copyFile(resolve('../backend/web/app',source),p);manifest[dest]=createHash('sha256').update(await readFile(p)).digest('hex');}
await writeFile(resolve(target,'candidate-files.json'),JSON.stringify(manifest,null,2));
console.log('Single /app/ workbench entrypoint staged; '+assets.length+' shared build assets included.');
