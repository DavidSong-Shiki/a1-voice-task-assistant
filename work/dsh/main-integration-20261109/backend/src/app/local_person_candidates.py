"""Compute local identity evidence without ASR correction or enterprise directory access.
The caller supplies the current complete authorized roster; this prototype is not
connected to dispatch. Approximate similarity only orders human choices.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

RULE_VERSION = 'local-person-evidence.3'


@dataclass(frozen=True)
class Person:
    """Represent one local roster identity with optional pronunciation evidence."""
    id: str
    name: str
    department: str
    organization_id: str
    active: bool = True
    pronunciation: str = ''


@dataclass(frozen=True)
class Alias:
    """Represent an owner-confirmed alias scoped to one person and organization."""
    text: str
    person_id: str
    owner_id: str
    organization_id: str
    confirmation_id: str
    revision: int


@dataclass(frozen=True)
class Roster:
    """Carry the complete authorized identity set, freshness and confirmed aliases."""
    revision: str
    organization_id: str
    owner_id: str
    people: tuple[Person, ...]
    authorized_ids: frozenset[str]
    complete: bool
    fresh: bool
    aliases: tuple[Alias, ...] = ()

    def digest(self):
        """Hash sorted roster contents and authorization evidence deterministically."""
        value = {'revision': self.revision, 'org': self.organization_id,
                 'owner': self.owner_id, 'complete': self.complete, 'fresh': self.fresh,
                 'people': sorted((p.__dict__ for p in self.people), key=lambda p: p['id']),
                 'authorized_ids': sorted(self.authorized_ids),
                 'aliases': sorted((a.__dict__ for a in self.aliases),
                                   key=lambda a: (a['text'], a['person_id'], a['revision']))}
        return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def distance(a, b):
    """Return Levenshtein edit distance using one dynamic-programming row."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        nxt = [i]
        for j, y in enumerate(b, 1):
            nxt.append(min(nxt[-1] + 1, row[j] + 1, row[j-1] + (x != y)))
        row = nxt
    return row[-1]


def resolve(roster, *, owner_id, organization_id, source_text, mention,
            department=None, mention_pronunciation='', original_assignee_id=None):
    """Bind exact evidence or return human choices, preserving scope and original-assignee constraints."""
    result = {'rule_version': RULE_VERSION, 'roster_revision': roster.revision,
              'roster_sha256': roster.digest(), 'original_text_sha256': sha256(source_text.encode()).hexdigest(),
              'mention': mention, 'status': 'blocked', 'selected_id': None,
              'candidates': [], 'basis': [], 'automatic_binding': False}

    def block(code):
        """Return the shared blocked result with the specified fixed reason code."""
        result['code'] = code
        return result

    if owner_id != roster.owner_id or organization_id != roster.organization_id:
        return block('ROSTER_SCOPE_MISMATCH')
    if not roster.complete or not roster.fresh or not roster.revision:
        return block('ROSTER_NOT_CURRENT_COMPLETE')
    if len({p.id for p in roster.people}) != len(roster.people):
        return block('ROSTER_ID_CONFLICT')
    if not mention or len(mention) > 80 or mention not in source_text:
        return block('MENTION_NOT_IN_ORIGINAL')
    people = [p for p in roster.people if p.organization_id == organization_id
              and p.active and p.id in roster.authorized_ids]
    # Extract attached department evidence ourselves, even if a model omits it.
    seen_departments = set()
    for match in re.finditer(re.escape(mention), source_text):
        before = source_text[max(0, match.start()-24):match.start()]
        known = {p.department for p in people if p.department and
                 re.search(re.escape(p.department) + r'(?:的)?(?:工程师|经理|负责人)?$', before)}
        if known:
            seen_departments.update(known)
        else:
            clue = re.search(r'(?:^|[，。；;\s]|请|让|安排|麻烦)([\u4e00-\u9fff]{2,8}部)(?:的)?(?:工程师|经理|负责人)?$', before)
            if clue:
                seen_departments.add(re.sub(r'^(?:请|让|安排|麻烦)+', '', clue.group(1)))
    if len(seen_departments) > 1 or department and seen_departments and department not in seen_departments:
        return block('PERSON_DEPARTMENT_CONFLICT')
    department = department or next(iter(seen_departments), None)
    if any(p.name != mention and p.name.startswith(mention) and p.name in source_text for p in people):
        return block('MENTION_TRUNCATES_KNOWN_NAME')
    exact = [p for p in people if p.name == mention]
    aliases = [a for a in roster.aliases if a.text == mention and a.owner_id == owner_id
               and a.organization_id == organization_id and a.confirmation_id and a.revision > 0]
    alias_ids = {a.person_id for a in aliases}
    # A bare name that is also a confirmed alias for somebody else conflicts.
    identity_ids = {p.id for p in exact} | alias_ids
    if exact and alias_ids - {p.id for p in exact}:
        return block('ALIAS_EXACT_NAME_CONFLICT')
    if len(alias_ids) > 1:
        return block('ALIAS_MULTIPLE_TARGETS')
    matches = [p for p in people if p.id in identity_ids]
    if alias_ids - {p.id for p in people}:
        return block('ALIAS_TARGET_NOT_AUTHORIZED')
    if department:
        # Qualifier must be attached in the original evidence, not model prose.
        pattern = re.escape(department) + r'(?:的)?(?:工程师|经理|负责人)?' + re.escape(mention)
        if not re.search(pattern, source_text):
            return block('QUALIFIER_NOT_IN_ORIGINAL')
        if matches and not any(p.department == department for p in matches):
            return block('PERSON_DEPARTMENT_CONFLICT')
        matches = [p for p in matches if p.department == department]
    if matches:
        result['candidates'] = [{'id': p.id, 'name': p.name, 'department': p.department,
                                 'ranking_basis': 'exact_name_or_confirmed_alias'} for p in matches]
        if len(matches) == 1:
            p = matches[0]
            if original_assignee_id is not None and p.id != original_assignee_id:
                return block('ORIGINAL_ASSIGNEE_CHANGE_FORBIDDEN')
            result.update(status='bound', selected_id=p.id, automatic_binding=True,
                          basis=['exact_name' if exact and p in exact else 'owner_confirmed_alias'] +
                                (['original_department'] if department else []))
            return result
        result.update(status='needs_selection', code='PERSON_AMBIGUOUS')
        return result
    # Similarity can suggest choices but cannot authorize a new identity binding.
    ranked = []
    for p in people:
        if department and p.department != department:
            continue
        d = distance(mention, p.name)
        homophone = bool(mention_pronunciation and p.pronunciation == mention_pronunciation)
        if d <= 1 or homophone:
            ranked.append((0 if homophone else 1, d, p.id, p))
    result['candidates'] = [{'id': p.id, 'name': p.name, 'department': p.department,
                             'ranking_basis': 'pronunciation_suggestion' if rank == 0 else 'edit_distance_suggestion'}
                            for rank, d, ident, p in sorted(ranked)]
    result.update(status='needs_selection' if ranked else 'needs_clarification',
                  code='APPROXIMATE_IS_NOT_IDENTITY' if ranked else 'PERSON_NOT_MATCHED')
    return result
