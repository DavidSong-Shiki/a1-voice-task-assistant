/**
 * Shared notification categorization and legacy DOM filter controls.
 * Used by inbox views to map event kinds into stable display categories.
 * Unknown event kinds use the other category rather than an inherited object property.
 */
const labels={
 assignment:'新任务',reminder:'催办',instruction:'领导指令',acknowledged:'任务接收',
 progress:'进度更新',review:'验收',attention:'需要关注',check:'待核对',other:'其他通知'
};
const categories={
 assignment:'assignment',reminder:'reminder',instruction:'instruction',supplemental_instruction:'instruction',
 acknowledged:'acknowledged',progress:'progress',submitted:'review',review:'review',
 task_attention:'attention',recording_review:'check',person_selection:'check'
};
/** Return the known event category or the safe other fallback. */
export function messageCategory(kind){return Object.hasOwn(categories,kind)?categories[kind]:'other';}
/** Return the display label for an event category. */
export function messageTypeLabel(kind){return labels[messageCategory(kind)];}
/** Return whether an event matches the selected category filter. */
export function matchesMessageType(kind,filter){return !filter||messageCategory(kind)===filter;}
/** Build category controls appropriate to the requested notification role. */
export function mountMessageTypeFilter({role,initial='',onChange}){
 const root=document.createElement('div');
 root.className='message-type-filter';
 const label=document.createElement('label');
 label.append('通知类型');
 const select=document.createElement('select');
 select.add(new Option('全部',''));
 const keys=role==='employee'?['assignment','reminder','instruction','review']:role==='attention'?['attention','check']:['acknowledged','progress','review'];
 for(const key of [...keys,'other'])select.add(new Option(labels[key],key));
 label.append(select);
 const reset=document.createElement('button');
 reset.type='button';reset.className='secondary';reset.textContent='重置类型';
 /** Apply the selected category and synchronize reset-button visibility. */
 function apply(value){select.value=value;reset.hidden=!value;root.classList.toggle('is-filtered',!!value);}
 select.onchange=/** Apply the saved selection or scroll state. */ ()=>{apply(select.value);onChange(select.value);};
 reset.onclick=/** Apply the saved selection or scroll state. */ ()=>{apply('');onChange('');select.focus({preventScroll:true});};
 apply(initial);
 root.append(label,reset);
 return {root,apply};
}
