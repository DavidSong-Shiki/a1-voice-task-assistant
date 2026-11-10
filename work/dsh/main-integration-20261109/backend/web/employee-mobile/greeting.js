// Same Asia/Shanghai boundaries as the leader UI; night label follows this UI request.
export function greetingFor(employee,date=new Date()){
 const hour=Number(new Intl.DateTimeFormat('en-US',{timeZone:'Asia/Shanghai',hour:'2-digit',hourCycle:'h23'}).format(date));
 const phrase=hour>=5&&hour<11?'早安':hour>=11&&hour<14?'午安':hour>=14&&hour<18?'下午好':'夜深了';
 const name=[employee?.display_name,employee?.name].find(v=>typeof v==='string'&&v.trim())?.trim()||'本人';
 return phrase+'，'+name;
}
