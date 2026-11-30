"""Dictionary-based name evidence used by person and directory resolution.
Keep pronunciation comparisons deterministic and preserve conflicting stable identities.
Rules operate under explicit owner authorization and never rewrite ASR text."""
import re
from functools import lru_cache
from pypinyin import pinyin, Style

RULE_VERSION = 'pypinyin-0.54.0-tone3-compatible-unique-id-auto-v6-rl-toneless'

@lru_cache(maxsize=4096)
def readings(name):
    """Return cached per-character toneless heteronyms for a bounded Chinese full name."""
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
    # Normalize only retroflex initials and the listed nasal finals; these may combine.
    """Compare listed pronunciation variations, including manual-only n/l and r/l suggestions."""
    def normalized(value):
        """Fold retroflex initials and the supported nasal finals for comparison."""
        value = re.sub(r'^(zh|ch|sh)', lambda m: m.group(1)[0], value)
        return re.sub(r'(ang|eng|ing)$', lambda m: m.group(1)[:-1], value)
    if a != b and normalized(a) == normalized(b):
        return True
    # n/l and r/l stay available only for manual suggestions.
    return ((a.startswith('n') and b.startswith('l')) or
            (a.startswith('l') and b.startswith('n')) or
            (a.startswith('r') and b.startswith('l')) or
            (a.startswith('l') and b.startswith('r'))) and a[1:] == b[1:]

def suggestion_basis(mention, name):
    """Return a homophone or near-pronunciation manual-selection basis, or None."""
    a, b = readings(mention), readings(name)
    if not a or not b or len(a) != len(b):
        return None
    differences = [(x, y) for x, y in zip(a, b) if not x.intersection(y)]
    if not differences:
        return 'homophone_dictionary_requires_explicit_owner_selection'
    if len(differences) == 1 and any(near_syllable(x, y) for x in differences[0][0] for y in differences[0][1]):
        return 'near_pronunciation_dictionary_requires_explicit_owner_selection'
    return None


def relaxed_basis(mention, name):
    """Return the restricted toneless or r/l evidence basis while preserving surname constraints."""
    basis = suggestion_basis(mention, name)
    if not basis or len(mention) != len(name):
        return None
    if len(mention) >= 3 and mention[0] != name[0]:
        return None
    if basis == 'homophone_dictionary_requires_explicit_owner_selection':
        return 'toneless_homophone'
    differences = [(x, y) for x, y in zip(readings(mention), readings(name)) if not x.intersection(y)]
    if len(differences) == 1 and any(
            ((a.startswith('r') and b.startswith('l')) or
             (a.startswith('l') and b.startswith('r'))) and a[1:] == b[1:]
            for a in differences[0][0] for b in differences[0][1]):
        return 'near_rl'
    return None


@lru_cache(maxsize=4096)
def toned_readings(name):
    """Return cached, validated per-character tone-number readings or an empty tuple."""
    if not isinstance(name,str) or not re.fullmatch(r'[\u4e00-\u9fff]{2,8}',name):return ()
    result=[]
    for character in name:
        row=pinyin(character,style=Style.TONE3,heteronym=True,strict=True,neutral_tone_with_five=True)[0]
        values=frozenset(x for x in row if re.fullmatch('[a-zv]+[1-5]',x))
        if not values or len(values)!=len(set(row)) or len(values)>16:return ()
        result.append(values)
    return tuple(result)


def identity_basis(mention,name):
    """Return strict or compatible evidence only when every syllable shares a toned reading."""
    a,b=toned_readings(mention),toned_readings(name)
    if not a or not b or len(a)!=len(b) or any(not x.intersection(y) for x,y in zip(a,b)):return None
    # Every syllable must have a common dictionary reading with the same tone.
    return 'strict_toned_homophone' if a==b else 'compatible_toned_homophone'


def near_basis(mention, name):
    """Return evidence for one or two tone-preserving nasal or retroflex differences."""
    a, b = toned_readings(mention), toned_readings(name)
    if not a or not b or len(a) != len(b):
        return None
    differences = [(x, y) for x, y in zip(a, b) if not x.intersection(y)]
    if not 1 <= len(differences) <= 2:
        return None
    for left, right in differences:
        if not any(x[-1] == y[-1] and
                   not ((x.startswith(('n', 'r')) and y.startswith('l')) or
                        (x.startswith('l') and y.startswith(('n', 'r')))) and
                   near_syllable(x[:-1], y[:-1]) for x in left for y in right):
            return None
    return 'near_nasal_retroflex_toned'


def fuzzy_basis(mention, name):
    """Return a single tone or f/h difference basis under the surname and tone restrictions."""
    a, b = toned_readings(mention), toned_readings(name)
    if not a or not b or len(a) != len(b):
        return None
    # For longer names, fuzzy matching cannot replace the surname evidence.
    if len(a) >= 3 and not a[0].intersection(b[0]):
        return None
    differences = [(x, y) for x, y in zip(a, b) if not x.intersection(y)]
    if len(differences) != 1:
        return None
    left, right = differences[0]
    if any(x[:-1] == y[:-1] and x[-1] != y[-1] for x in left for y in right):
        return 'fuzzy_tone_unique'
    for x in left:
        for y in right:
            if x[-1] != y[-1]:
                continue
            f, h = (x[:-1], y[:-1]) if x.startswith('f') else (y[:-1], x[:-1])
            if not f.startswith('f') or not h.startswith('h'):
                continue
            final = h[1:]
            # Written hui/hun abbreviate huei/huen; hu itself retains u.
            if final == 'ui':final = 'ei'
            elif final == 'un':final = 'en'
            elif final.startswith('u') and len(final) > 1:final = final[1:]
            if f[1:] == final:
                return 'fuzzy_fh'
    return None


def unique_people(people):
    """Merge departments by stable person ID, rejecting conflicting identity or department data."""
    import copy
    result={}
    for person in people:
        key=person['id']
        if key not in result:result[key]=copy.deepcopy(person);continue
        prior=result[key]
        # Multiple department rows may merge only when the stable identity agrees.
        for field in ('name','identity_organization_id','identity_evidence'):
            if prior.get(field)!=person.get(field):raise ValueError('DIRECTORY_IDENTITY_CONFLICT')
        departments={d['id']:d for d in prior.get('departments',[])}
        for d in person.get('departments',[]):
            if d['id'] in departments and departments[d['id']]!=d:raise ValueError('DIRECTORY_IDENTITY_CONFLICT')
            departments[d['id']]=copy.deepcopy(d)
        prior['departments']=list(departments.values())
    return list(result.values())
