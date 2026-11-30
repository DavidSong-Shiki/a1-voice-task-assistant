"""Conservative bounded text rules used to build local workflow draft actions.
Input creation and deadline consumers call these deterministic parsers without a model
or network. Resolve relative dates from a timezone-aware Shanghai anchor and leave
ambiguous people, intent and times for explicit review."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Shanghai')
MEMBER = r'(?:(?:安装部|采购部|仓储部)(?:的)?)?(?:小王|小李)'
DATE = r'(?:\d{4}-\d{2}-\d{2}|今天|明天|后天|(?:下周|本周|周|星期)[一二三四五六日天])'
CLOCK_PERIODS = ('上午', '下午', '晚上', '中午', '凌晨', '早上')
CLOCK_PERIOD = '(?:' + '|'.join(CLOCK_PERIODS) + ')'
CLOCK = rf'(?:{CLOCK_PERIOD}?(?:\d{{1,2}}:[0-5]\d|[零〇一二两三四五六七八九十\d]{{1,3}}点(?:半|[零〇一二两三四五六七八九十\d]{{1,3}}分)?))'


def _anchor(value, tz):
    """Validate the Shanghai timezone and convert an aware ISO input timestamp to it."""
    if tz != 'Asia/Shanghai' or not isinstance(value, str):
        raise ValueError('DEMO_INVALID_TIME_ANCHOR')
    try:
        at = datetime.fromisoformat(value)
        if at.tzinfo is None or at.utcoffset() is None:
            raise ValueError()
        return at.astimezone(TZ)
    except (ValueError, TypeError, OverflowError):
        raise ValueError('DEMO_INVALID_TIME_ANCHOR') from None


def _number(value):
    """Parse the supported Arabic and Chinese clock-number forms."""
    if value.isascii() and value.isdigit():
        return int(value)
    digits = {v: i for i, v in enumerate('零一二三四五六七八九')}
    digits.update({'两': 2, '〇': 0})
    if value in digits:
        return digits[value]
    if value == '十':
        return 10
    if '十' in value and value.count('十') == 1:
        left, right = value.split('十')
        if (not left or left in digits) and (not right or right in digits):
            return (digits[left] if left else 1) * 10 + (digits[right] if right else 0)
    raise ValueError()


def parse_demo_due(text, *, entered_at, tz='Asia/Shanghai', include_past=False):
    """Return an explicit candidate only; date-only and ambiguous times stay empty."""
    at = _anchor(entered_at, tz)
    dates = list(re.finditer(DATE, text))
    clocks = list(re.finditer(CLOCK, text))
    issues = []
    if len(dates) > 1 or len(clocks) > 1:
        return {'due_at': None, 'due_text': text, 'issues': ['多个期限表达，请手工确认唯一日期时刻']}
    if not dates and not clocks:
        hint = next((word for word in ['下班前', '尽快', '月底', '下周'] if word in text), None)
        return {'due_at': None, 'due_text': hint, 'issues': ['期限缺少明确日期和时刻，请补填或明确无期限'] if hint else []}
    matches = dates + clocks
    start, end = min(m.start() for m in matches), max(m.end() for m in matches)
    due_text = text[start:end]
    if not dates:
        return {'due_at': None, 'due_text': due_text, 'issues': ['期限缺少日期，不猜今天或明天']}
    day = dates[0].group()
    if day in ['今天', '明天', '后天']:
        date = at.date() + timedelta(days={'今天': 0, '明天': 1, '后天': 2}[day])
    elif re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        try:
            date = datetime.strptime(day, '%Y-%m-%d').date()
        except ValueError:
            return {'due_at': None, 'due_text': due_text, 'issues': ['日期无效，请手工补填']}
    else:
        # Weekday boundary conventions are deliberately not inferred.
        return {'due_at': None, 'due_text': due_text, 'issues': ['周几为日粒度期限，请确认具体日期和时刻，不自动补时刻']}
    if not clocks:
        return {'due_at': None, 'due_text': due_text, 'issues': [f'日期候选{date.isoformat()}；缺少时刻，不自动补18点']}
    value = clocks[0].group()
    part = next((p for p in CLOCK_PERIODS if value.startswith(p)), '')
    clock = value[len(part):]
    try:
        if ':' in clock:
            hour, minute = map(int, clock.split(':'))
        else:
            hour_text, minute_text = clock.split('点')
            hour = _number(hour_text)
            minute = 30 if minute_text == '半' else _number(minute_text[:-1]) if minute_text.endswith('分') else 0
        if not 0 <= minute <= 59 or not 0 <= hour <= 23:
            raise ValueError()
        if part:
            if not 1 <= hour <= 12:
                raise ValueError()
            if part in ['下午', '晚上']:
                hour = hour + 12 if hour < 12 else 12
            elif part == '中午':
                if hour != 12:
                    return {'due_at': None, 'due_text': due_text, 'issues': ['中午时刻有歧义，请手工补填']}
            elif hour == 12:
                return {'due_at': None, 'due_text': due_text, 'issues': ['上午或凌晨12点有歧义，请手工补填']}
        elif ':' not in clock and hour <= 12:
            return {'due_at': None, 'due_text': due_text, 'issues': ['裸几点缺少上午/下午，不猜时段']}
        due = datetime.combine(date, datetime.min.time(), TZ).replace(hour=hour, minute=minute)
    except (ValueError, OverflowError):
        return {'due_at': None, 'due_text': due_text, 'issues': ['时刻无效，请手工补填']}
    # Relative deadlines use the supplied entry anchor, never the server's current clock.
    if due <= at and not include_past:
        return {'due_at': None, 'due_text': due_text, 'issues': ['期限不晚于录入时间，请重新确认']}
    issues.append(f'按Asia/Shanghai录入锚点{at.isoformat()}解释为{due.isoformat()}，待用户确认')
    return {'due_at': due.isoformat(), 'due_text': due_text, 'issues': issues}


EXPLICIT_NO_DUE=re.compile(r'(?:不设置?|(?:无需|不需要|不用)(?:设置?|定)?)(?:截止时间|截止日期|期限)|无截止时间')


def parse_demo_text(text, *, entered_at: str, tz='Asia/Shanghai') -> dict:
    """Parse bounded instruction segments into reviewable actions and explicit missing fields."""
    _anchor(entered_at, tz)
    if not isinstance(text, str) or not text.strip() or len(text) > 10000:
        raise ValueError('DEMO_INVALID_TEXT')
    segments = [s.strip() for s in re.split(r'[；;\n]+', text) if s.strip()]
    if len(segments) > 20:
        raise ValueError('DEMO_TOO_MANY_ACTIONS')
    actions = []
    for segment in segments:
        category = 'unknown'
        issues = []
        # Only an explicit leading request can make completion words its object,
        # e.g. "让小王汇报…已经完成的检查". A later request must not turn an
        # opening completion assertion into a command.
        main_request = re.match(
            rf'^(?:(?:请|麻烦)(?:让|安排)?|让|安排)(?:{MEMBER})?'
            r'(汇报|报告|反馈|确认|核实|查询|查一下)', segment)
        if not main_request:
            main_request = re.match(r'^(查询|查一下)', segment)
        request_categories = {'汇报': 'report', '报告': 'report', '反馈': 'report',
                              '确认': 'confirmation', '核实': 'confirmation',
                              '查询': 'query', '查一下': 'query'}
        due_marker=EXPLICIT_NO_DUE.search(segment)
        intent_text=EXPLICIT_NO_DUE.sub('',segment)
        unsafe = next((v for v in ['不要', '不用', '别让', '如果', '假如', '等批准', '审批通过', '他说', '她说', '转述', '不对', '更正', '改为'] if v in intent_text), None)
        if not unsafe:
            match = re.search(r'不(?:创建|发送|安排|派单|执行|安装|提交|完成)|(?:小王|小李)说', segment)
            unsafe = match.group() if match else None
        if unsafe:
            issues.append(f'包含否定/条件/转述/更正线索“{unsafe}”，请人工明确分类和最终要求')
        elif main_request:
            category = request_categories[main_request.group(1)]
        elif re.search(r'查询|查一下|查.{0,30}(?:进度|进展)|如何|怎么样|完成了吗', segment):
            category = 'query'
        elif re.search(r'确认|核实', segment):
            category = 'confirmation'
        elif re.search(r'汇报|报告|反馈', segment):
            category = 'report'
        elif re.search(r'进度|进展', segment):
            category = 'query'
        elif re.search(r'收到|好的', segment):
            category = 'confirmation'
        elif re.search(r'请|让|安排|负责|完成|检查|提交|准备|安装|采购|整理', segment):
            category = 'execution'
        if re.search(r'已经完成|已完成|我完成了', segment) and not (main_request and not unsafe):
            category = 'unknown'
            issues.append('完成陈述仅为草稿信息，不会自动完成任何执行任务；请核对分类')
        mentions = list(re.finditer(MEMBER, segment))
        mention = mentions[0].group() if len(mentions) == 1 else None
        if len(mentions) > 1:
            issues.append('含多个人员提及，请拆成独立事项或手工选择负责人')
        if mention == '小王':
            issues.append('小王有同名成员，必须选择具体部门，不默认第一人')
        parsed = parse_demo_due(segment, entered_at=entered_at, tz=tz)
        issues.extend(parsed['issues'])
        title = segment
        if mention:
            # Remove exactly the unique matched person span; department words in
            # the task object remain untouched.
            match = mentions[0]
            title = title[:match.start()] + title[match.end():]
        if parsed['due_text'] and parsed['due_text'] != segment:
            from app.work_time import PHRASE
            title_due = parsed['due_text']
            # Date-only parsing leaves work-time words for the recording deadline
            # resolver; remove that complete phrase from the title as well.
            for match in PHRASE.finditer(segment):
                if match.group().startswith(title_due):
                    title_due = match.group()
                    break
            title = re.sub(re.escape(title_due) + r'(?:之前|前)?', '', title, count=1)
        no_due=bool(due_marker and not parsed['due_text'] and category=='execution')
        if due_marker and parsed['due_text']:issues.append('同时出现期限和不设期限，请明确最终要求')
        if no_due:title=EXPLICIT_NO_DUE.sub('',title).rstrip(' ，,。')
        title = re.sub(r'^(?:请|让|安排|麻烦|帮忙)+', '', title).strip(' ，,。') or segment
        missing = []
        if category == 'unknown':
            missing.append('category')
            issues.append('未识别为明确规则，支持手工编辑确认卡；不是模型理解结果')
        if category in ['execution', 'report', 'confirmation'] and not mention:
            missing.append('assignee_id')
        if category == 'execution' and parsed['due_at'] is None and not no_due:
            missing.append('due_at_or_explicit_no_due')
        if category == 'query':
            missing.append('linked_task_id')
        actions.append({'category': category, 'title': title, 'assignee_mention': mention,
                        'due_at': parsed['due_at'], 'due_text': parsed['due_text'], 'no_due': no_due,
                        'linked_task_hint': title if category == 'query' else None,
                        'evidence': [segment], 'missing_fields': missing, 'issues': issues})
    return {'provider': 'local_rules', 'actions': actions}
