"""Explicit Shanghai deadline vocabulary approved for the workbench.

No future-day rollover, no personnel inference, and no scheduled-start guessing.
Recording workflows and directory recipient resolution call this deadline helper.
Original phrases remain in the instruction; this module only resolves a deadline.
"""
import re
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo

DAY=r'(?:今天|明天|后天|大后天|当天|今儿(?:个)?|明儿(?:个)?|(?:本周|这周|下周|周|星期|礼拜)[一二三四五六日天]|\d{4}-\d{2}-\d{2})'
WORDS=r'(?:上班|下班|收工|中午|午休|午饭前|午餐前|午饭后|午餐后|上午|早上|早晨|下午|晚上|晚间|之内|内)'
PHRASE=re.compile(rf'(?:截至\s*)?(?P<day>{DAY})?\s*(?P<word>{WORDS})(?P<edge>开始|结束)?\s*(?P<relation>之前|以前|前|截止|期间|时)?')
TIME_MISSING={'due_at','due_text','deadline','期限','截止时间','due_at_or_explicit_no_due','具体截止时刻','具体截止时间','截止时刻','具体时刻','具体时间','明确截止时间','截止日期','期限具体时刻','具体完成时间','具体截止时间点','明确截止时刻'}
ALIASES={'今早':'今天上午','今晨':'今天上午','明早':'明天上午','明晨':'明天上午','今晚':'今天晚上','明晚':'明天晚上'}

def normalize_work_deadline(phrase,anchor,*,source=None):
    """Resolve approved work-period phrases against an aware Shanghai anchor or reject ambiguity."""
    from app.batch_contract import normalize_dates
    original=phrase.strip()
    value=normalize_dates(original)
    if value=='当天':value='当天内'
    value=re.sub(r'^(?:今早|今晨|明早|明晨|今晚|明晚)',lambda m:ALIASES[m[0]],value)
    value=re.sub(r'(?:早上|上午)(?=上班)|下午(?=下班|收工)|中午(?=午饭前|午餐前|午休)', '', value)
    match=PHRASE.fullmatch(value)
    if not match:return None
    day,word,edge,relation=(match[k] for k in ('day','word','edge','relation'))
    if word in ('内','之内') and not day:return None
    if word!='午休' and (edge or relation=='期间'):
        raise ValueError('DEADLINE_UNRESOLVED')
    # “下午前/晚上前” describe a period boundary rather than its default end.
    # Keep these ambiguous boundaries out of automatic assignment.
    if word in ('上午','早上','早晨','下午','晚上','晚间') and relation in ('之前','以前','前'):
        raise ValueError('DEADLINE_UNRESOLVED')
    # Inspect surrounding text so a matched phrase cannot hide approximation or conflicting times.
    if source:
        tail=r'\s*(?:之后|以后|后|左右|前后|上下|多|到|至|结束|开始|期间|半(?:小时|分钟)|[0-9零〇一二两三四五六七八九十]+(?:点|分钟|小时))'
        if re.search(r'(?:大概|大约|差不多|约)\s*'+re.escape(original)+'|'+re.escape(original)+tail,source):
            raise ValueError('DEADLINE_UNRESOLVED')
        if relation is None and re.search(re.escape(original)+r'\s*(?:之前|以前|前)',source):
            raise ValueError('DEADLINE_UNRESOLVED')
        if word in ('午饭后','午餐后') and not re.search(re.escape(original)+r'[^，,。；;！？?]*(?:完成|做完|弄完|搞定|提交|交齐|交上)',source):
            raise ValueError('DEADLINE_UNRESOLVED')
        remaining=normalize_dates(source.replace(original,'',1))
        from app.demo_rules import DATE,CLOCK
        if re.search(DATE,remaining) or re.search(CLOCK,remaining) or re.search(DAY,remaining):raise ValueError('DUE_CONFLICT')
        if re.search(WORDS.replace('|之内|内',''),remaining):raise ValueError('DUE_CONFLICT')
    at=datetime.fromisoformat(anchor)
    if at.tzinfo is None:raise ValueError('DEADLINE_UNRESOLVED')
    today=at.astimezone(ZoneInfo('Asia/Shanghai')).date()
    offsets={'今天':0,'当天':0,'今儿':0,'今儿个':0,'明天':1,'明儿':1,'明儿个':1,'后天':2,'大后天':3}
    if not day:day=today.isoformat()
    elif day in offsets:day=(today+timedelta(days=offsets[day])).isoformat()
    # Resolve weekdays in the anchored week; do not roll a past day into a future week.
    elif re.fullmatch(r'(?:本周|这周|下周|周|星期|礼拜)[一二三四五六日天]',day):
        weekday='一二三四五六日'.find(day[-1].replace('天','日'))
        day=(today+timedelta(days=-today.weekday()+weekday+(7 if day.startswith('下周') else 0))).isoformat()
    # These fixed business-hour boundaries are the approved deadline vocabulary.
    if word=='上班':clock='上午09:00'
    elif word in ('下班','收工','下午'):clock='下午05:00'
    elif word in ('中午','上午','早上','早晨'):clock='中午12:00'
    elif word in ('晚上','晚间'):clock='晚上08:00'
    elif word in ('内','之内'):clock='晚上11:59'
    elif word in ('午饭前','午餐前'):clock='上午11:30'
    elif word in ('午饭后','午餐后'):clock='下午01:00'
    else:
        start=edge=='开始' or edge is None and relation in ('之前','以前','前')
        clock='上午11:30' if start else '下午12:30'
    return day+clock
