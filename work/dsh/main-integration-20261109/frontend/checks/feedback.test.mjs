/**
 * Test feedback upload limits, error copy, query parsing, and pending submission storage.
 * Extracted pure helpers run with synthetic files, error objects, and Map-backed storage.
 * Unknown outcomes must preserve the original submission key and payload.
 */
import {transform} from 'esbuild';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const source=await readFile('src/feedback.tsx','utf8');
const helpers=source.slice(source.indexOf('const messages:'),source.indexOf('const sizeLabel='));
const compiled=await transform(helpers,{loader:'ts',format:'esm'});
const {checkFeedbackFile,feedbackError,parseFeedbackSearch,classifyFeedbackError,readFeedbackPending,writeFeedbackPending}=await import('data:text/javascript;base64,'+Buffer.from(compiled.code).toString('base64'));
const MiB=1024*1024;
const limits={max_files:9,max_videos:3,max_total_bytes:300*MiB,photo_bytes:20*MiB,document_bytes:20*MiB,video_bytes:100*MiB,text_max:2000,extensions:{photo:['jpg','jpeg','png','webp','heic','heif'],video:['mp4','mov','m4v','webm'],document:['pdf','doc','docx','xls','xlsx','ppt','pptx','txt','csv']}};
test('单文件大小、扩展名和空文件检查',/** Accept supported file boundaries and reject oversized, unsupported, or empty files. */()=>{
 for(const [name,size,kind] of [['现场.JPG',20*MiB,'photo'],['录像.mov',100*MiB,'video'],['日志.txt',20*MiB,'document']]){
  assert.equal(checkFeedbackFile({name,size},[],limits).kind,kind);
  assert.match(checkFeedbackFile({name,size:size+1},[],limits).error,/大小上限/);
 }
 for(const name of ['image.gif','run.exe','filename'])assert.match(checkFeedbackFile({name,size:1},[],limits).error,/不支持/);
 assert.match(checkFeedbackFile({name:'empty.pdf',size:0},[],limits).error,/无效/);
});
test('总数量、视频数量、合计大小边界',/** Enforce total attachment, video-count, and combined-size limits at their boundaries. */()=>{
 const file={name:'clip.mp4',size:100*MiB};
 assert.equal(checkFeedbackFile(file,Array(2).fill({kind:'video',size:100*MiB}),limits).kind,'video');
 assert.match(checkFeedbackFile(file,Array(3).fill({kind:'video',size:1}),limits).error,/3 个视频/);
 assert.match(checkFeedbackFile({name:'a.jpg',size:1},Array(9).fill({kind:'photo',size:1}),limits).error,/9 个附件/);
 assert.equal(checkFeedbackFile({name:'a.jpg',size:1},Array(8).fill({kind:'photo',size:1}),limits).kind,'photo');
 assert.match(checkFeedbackFile({name:'a.pdf',size:1},Array(3).fill({kind:'video',size:100*MiB}),limits).error,/合计/);
 assert.match(checkFeedbackFile({name:'a.pdf',size:11},[],{...limits,document_bytes:10}).error,/大小上限/);
});
test('契约错误码全部映射中文并保留未知错误',/** Map known feedback codes to readable copy and preserve unknown error messages. */()=>{
 for(const code of ['FEEDBACK_FILE_TYPE_UNSUPPORTED','FEEDBACK_FILE_TOO_LARGE','FEEDBACK_FILE_INVALID','FEEDBACK_UPLOAD_TIMEOUT','FEEDBACK_STORAGE_FULL','FEEDBACK_FILE_CONFLICT','IDEMPOTENCY_CONFLICT','FEEDBACK_EMPTY'])assert.match(feedbackError({code}),/[\u4e00-\u9fff]/);
 assert.equal(feedbackError({code:'UNKNOWN',message:'网络失败'}),'网络失败');
 assert.match(feedbackError(null),/请求未完成/);
});
test('feedback=1 参数解析和其他参数保留',/** Consume only feedback=1 while preserving unrelated query parameters. */()=>{
 assert.deepEqual(parseFeedbackSearch('?feedback=1'),{open:true,search:''});
 assert.deepEqual(parseFeedbackSearch('?task_id=abc&feedback=1&source=card'),{open:true,search:'?task_id=abc&source=card'});
 for(const search of ['','?feedback=0','?feedback=11','?task_id=abc'])assert.equal(parseFeedbackSearch(search).open,false);
 assert.deepEqual(parseFeedbackSearch('?feedback=1&name=%E6%B5%8B%E8%AF%95'),{open:true,search:'?name=%E6%B5%8B%E8%AF%95'});
});

test('提交错误分类：unknown / rejected / retryable',/** Classify uncertain outcomes, rejected requests, and explicit retryable conflicts. */()=>{
 for(const error of [null,new Error('network'),{status:0},{status:408},{status:429},{status:500},{status:503},{status:507}])assert.equal(classifyFeedbackError(error),'unknown');
 for(const status of [400,401,403,404,409,413,415,422])assert.equal(classifyFeedbackError({status,code:'FEEDBACK_FILE_INVALID'}),'rejected');
 assert.equal(classifyFeedbackError({status:409,code:'IDEMPOTENCY_CONFLICT'}),'retryable');
});
test('pending 存取：完整 key/payload 保留、成功或放弃清除',/** Preserve a pending key and payload in storage and clear them only when requested. */()=>{
 const values=new Map();const storage={getItem:/** Read the synthetic stored value, returning null when absent. */key=>values.get(key)??null,setItem:/** Store the supplied value in the in-memory storage fake. */(key,value)=>values.set(key,value),removeItem:/** Remove the synthetic stored value. */key=>values.delete(key)};
 assert.equal(readFeedbackPending(storage),null);
 // The recovery record must preserve the original key and payload as one submission identity.
 const pending={key:'stable-key-123',payload:{idempotency_key:'stable-key-123',text:'同一内容',file_ids:['file-1'],context:{page:'/app/#page=more',user_agent:'test',app_version:'app'}}};
 writeFeedbackPending(storage,pending);
 assert.deepEqual(JSON.parse(values.get('a1:feedback-pending')),pending);
 assert.deepEqual(readFeedbackPending(storage),pending);
 writeFeedbackPending(storage,null);assert.equal(readFeedbackPending(storage),null);assert.equal(values.size,0);
});
test('pending 非法数据和读取失败不崩溃；写入失败不假称保存',/** Ignore invalid or unreadable pending data and surface storage write failures. */()=>{
 for(const raw of ['bad JSON','null','{}',JSON.stringify({key:'too-short'}),JSON.stringify({key:'valid-key',payload:{idempotency_key:'other-key'}})])assert.equal(readFeedbackPending({getItem:/** Return the current malformed stored value for pending-state validation. */()=>raw}),null);
 assert.equal(readFeedbackPending({getItem:/** Simulate denied storage access without crashing pending-state reads. */()=>{throw Error('blocked');}}),null);
 assert.throws(/** Attempt to persist pending feedback and require the storage quota error to propagate. */()=>writeFeedbackPending({setItem:/** Simulate a storage quota failure that must be reported to the caller. */()=>{throw Error('quota');},removeItem:/** Provide an unused removal operation for the failing storage fake. */()=>{}},{key:'valid-key',payload:{}}),/quota/);
});
