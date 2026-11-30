/**
 * Stage the single /app/ entrypoint and all built assets, including lazy chunks.
 * Run from frontend after npm run build:app writes backend/web/app; pass a new output directory.
 * Validate referenced assets and hash every staged file without deleting older deployed chunks.
 */
// Stage the single /app/ entrypoint and every hashed build asset (including lazy chunks).
// Run `npm run build:app` first: it writes ../backend/web/app, which this script packages.
import {readFile,mkdir,copyFile,writeFile,readdir} from 'node:fs/promises';
import {resolve,dirname,relative} from 'node:path';
import {createHash} from 'node:crypto';
const out=process.argv[2];if(!out)throw Error('Usage: node scripts/stage-workbench.mjs <new-output-directory>');
// Require a new destination so staging cannot silently merge into an older candidate.
const target=resolve(out);await mkdir(target);
const html=await readFile('../backend/web/app/index.html','utf8');
const referenced=[...html.matchAll(/(?:src|href)="\/app\/([^" ]+\.(?:js|css))"/g)].map(/** Extract the relative asset path from each HTML reference. */m=>m[1]);
if(!referenced.some(/** Identify JavaScript assets among the required HTML references. */p=>p.endsWith('.js'))||!referenced.some(/** Identify CSS assets among the required HTML references. */p=>p.endsWith('.css')))throw Error('Missing production assets');
/** Recursively collect build files so lazy assets are staged as well as HTML references. */
async function walk(dir){const entries=await readdir(dir,{withFileTypes:true});const files=[];for(const entry of entries){const full=resolve(dir,entry.name);if(entry.isDirectory())files.push(...await walk(full));else files.push(full);}return files;}
// Walking the entire asset tree includes lazy chunks absent from the HTML references.
const assets=(await walk(resolve('../backend/web/app/assets'))).map(/** Convert each built asset path to a portable assets-relative manifest entry. */file=>'assets/'+relative(resolve('../backend/web/app/assets'),file).split('\\').join('/'));
for(const asset of referenced)if(!assets.includes(asset))throw Error('Referenced asset not found: '+asset);
const files={'web/app/index.html':'index.html'};
for(const asset of assets)files['web/app/'+asset]=asset;
const manifest={};for(const [dest,source]of Object.entries(files)){const p=resolve(target,dest);await mkdir(dirname(p),{recursive:true});await copyFile(resolve('../backend/web/app',source),p);manifest[dest]=createHash('sha256').update(await readFile(p)).digest('hex');}
await writeFile(resolve(target,'candidate-files.json'),JSON.stringify(manifest,null,2));
console.log('Single /app/ workbench entrypoint staged; '+assets.length+' shared build assets included.');
