// Stage both public entrypoints together and every hashed build asset (including lazy chunks).
import {readFile,mkdir,copyFile,writeFile,readdir} from 'node:fs/promises';
import {resolve,dirname,relative} from 'node:path';
import {createHash} from 'node:crypto';
const out=process.argv[2];if(!out)throw Error('Usage: node scripts/stage-workbench.mjs <new-output-directory>');
const target=resolve(out);await mkdir(target);
const html=await readFile('dist/index.html','utf8');
const referenced=[...html.matchAll(/(?:src|href)="\/leader\/([^" ]+\.(?:js|css))"/g)].map(m=>m[1]);
if(!referenced.some(p=>p.endsWith('.js'))||!referenced.some(p=>p.endsWith('.css')))throw Error('Missing production assets');
async function walk(dir){const entries=await readdir(dir,{withFileTypes:true});const files=[];for(const entry of entries){const full=resolve(dir,entry.name);if(entry.isDirectory())files.push(...await walk(full));else files.push(full);}return files;}
const assets=(await walk(resolve('dist/assets'))).map(file=>'assets/'+relative(resolve('dist/assets'),file).split('\\').join('/'));
for(const asset of referenced)if(!assets.includes(asset))throw Error('Referenced asset not found: '+asset);
const files={'web/leader-mobile/index.html':'index.html','web/employee-mobile/index.html':'index.html'};
for(const asset of assets)files['web/leader-mobile/'+asset]=asset;
const manifest={};for(const [dest,source]of Object.entries(files)){const p=resolve(target,dest);await mkdir(dirname(p),{recursive:true});await copyFile(resolve('dist',source),p);manifest[dest]=createHash('sha256').update(await readFile(p)).digest('hex');}
await writeFile(resolve(target,'candidate-files.json'),JSON.stringify(manifest,null,2));
console.log('Both workbench entrypoints staged; '+assets.length+' shared build assets included.');
