"""Fixed dictionary identity rules under explicit owner authorization; no ASR rewrite."""
import re
from functools import lru_cache
from pypinyin import pinyin, Style

RULE_VERSION = 'pypinyin-0.54.0-tone3-compatible-unique-id-auto-v3'

@lru_cache(maxsize=4096)
def readings(name):
    if not isinstance(name, str) or not re.fullmatch(r'[\u4e00-\u9fff]{2,8}', name):
        return ()
    # Per-character heteronyms retain alternate surname readings, without
    # selecting one pronunciation or expanding a Cartesian product.
    result = []
    for character in name:
        row = pinyin(character, style=Style.NORMAL, heteronym=True, strict=True)[0]
        values = frozenset(x for x in row if re.fullmatch('[a-zv]+', x))
        if not values or len(values) > 16:
            return ()
        result.append(values)
    return tuple(result)

def near_syllable(a, b):
    # One explicit Mandarin confusion only, not arbitrary phonetic edit distance.
    for x, y in (('zh', 'z'), ('ch', 'c'), ('sh', 's'), ('n', 'l')):
        if a.startswith(x) and b.startswith(y) and a[len(x):] == b[len(y):]:
            return True
        if b.startswith(x) and a.startswith(y) and b[len(x):] == a[len(y):]:
            return True
    for x, y in (('eng', 'en'), ('ing', 'in')):
        if a.endswith(x) and b.endswith(y) and a[:-len(x)] == b[:-len(y)]:
            return True
        if b.endswith(x) and a.endswith(y) and b[:-len(x)] == a[:-len(y)]:
            return True
    return False

def suggestion_basis(mention, name):
    a, b = readings(mention), readings(name)
    if not a or not b or len(a) != len(b):
        return None
    differences = [(x, y) for x, y in zip(a, b) if not x.intersection(y)]
    if not differences:
        return 'homophone_dictionary_requires_explicit_owner_selection'
    if len(differences) == 1 and any(near_syllable(x, y) for x in differences[0][0] for y in differences[0][1]):
        return 'near_pronunciation_dictionary_requires_explicit_owner_selection'
    return None


@lru_cache(maxsize=4096)
def toned_readings(name):
    if not isinstance(name,str) or not re.fullmatch(r'[\u4e00-\u9fff]{2,8}',name):return ()
    result=[]
    for character in name:
        row=pinyin(character,style=Style.TONE3,heteronym=True,strict=True,neutral_tone_with_five=True)[0]
        values=frozenset(x for x in row if re.fullmatch('[a-zv]+[1-5]',x))
        if not values or len(values)!=len(set(row)) or len(values)>16:return ()
        result.append(values)
    return tuple(result)


def identity_basis(mention,name):
    a,b=toned_readings(mention),toned_readings(name)
    if not a or not b or len(a)!=len(b) or any(not x.intersection(y) for x,y in zip(a,b)):return None
    # Every syllable must have a common dictionary reading with the same tone.
    return 'strict_toned_homophone' if a==b else 'compatible_toned_homophone'


def unique_people(people):
    import copy
    result={}
    for person in people:
        key=person['id']
        if key not in result:result[key]=copy.deepcopy(person);continue
        prior=result[key]
        for field in ('name','identity_organization_id','identity_evidence'):
            if prior.get(field)!=person.get(field):raise ValueError('DIRECTORY_IDENTITY_CONFLICT')
        departments={d['id']:d for d in prior.get('departments',[])}
        for d in person.get('departments',[]):
            if d['id'] in departments and departments[d['id']]!=d:raise ValueError('DIRECTORY_IDENTITY_CONFLICT')
            departments[d['id']]=copy.deepcopy(d)
        prior['departments']=list(departments.values())
    return list(result.values())
