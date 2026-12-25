"""Independent, local script normalization and review-only suggestions."""

from __future__ import annotations

from functools import lru_cache
import re
from threading import RLock

# Candidate spellings for listening review. Never substitute these automatically.
SPOKEN = {
    '我們': '我哋',
    '他們': '佢哋',
    '你們': '你哋',
    '今天': '今日',
    '明天': '聽日',
    '昨天': '尋日',
    '不是': '唔係',
    '沒有': '冇',
    '不能': '唔可以',
    '這個': '呢個',
    '為甚麼': '點解',
    '甚麼': '乜嘢',
    '可以嗎': '得唔得',
    '怎樣': '點樣',
}
SPELLINGS = {
    '我地': '我哋',
    '佢地': '佢哋',
    '你地': '你哋',
    '系咪': '係咪',
    '響度': '喺度',
    '既時候': '嘅時候',
    '聽曰': '聽日',
    '好似系': '好似係',
}
CJK = re.compile(r'[\u3400-\u9fff\U00020000-\U0002ffff]+')
_guard = RLock()


@lru_cache(maxsize=1)
def _converter():
    from opencc import OpenCC

    return OpenCC('s2hk')


def traditional(text, language):
    if language != 'Cantonese' or not CJK.search(text):
        return text
    # Keep English names, whitespace and punctuation literally.
    with _guard:
        return CJK.sub(lambda m: _converter().convert(m.group()), text)


def glossary_entries(raw):
    if not isinstance(raw, str) or len(raw) > 50000:
        raise ValueError('Enter up to 50,000 characters in the glossary.')
    pairs = []
    for line in raw.splitlines():
        if line.strip():
            source, _, target = line.partition('=>')
            source = source.strip()
            target = target.strip() or source
            if not source or len(source) > 128 or len(target) > 128:
                raise ValueError('Use one term or spelling => preferred term per line.')
            pairs.append((source, target))
    if len(pairs) > 500:
        raise ValueError('Use up to 500 glossary entries.')
    return pairs


@lru_cache(maxsize=4096)
def sounds(word):
    from pycantonese import characters_to_jyutping

    parts = characters_to_jyutping(word)
    if not parts or any(not item[1] for item in parts):
        return ()
    return tuple(s for _, pronunciation in parts for s in pronunciation.split())


def _relaxed(syllables):
    # Flag an n/l onset or missing initial ng only as a review candidate.
    return tuple(re.sub(r'^ng(?=[aeiou])', '', re.sub('^n(?!g)', 'l', s)) for s in syllables)


def suggestions(text, language, glossary=''):
    """Check one visible section at a time. Return anchored edits, never changed text."""
    result = []
    seen = set()

    def offer(old, new, why, i):
        if old != new and (i, old, new) not in seen and len(result) < 100:
            seen.add((i, old, new))
            item = dict(before=old, after=new, reason=why, index=i)
            if why in ('homophone', 'pronunciation'):
                item.update(jyutping=' '.join(sounds(old)), preferred_jyutping=' '.join(sounds(new)))
            result.append(item)

    pairs = glossary_entries(glossary)
    for source, target in pairs:
        if source != target:
            for m in re.finditer(re.escape(source), text):
                offer(source, target, 'glossary', m.start())
    if language != 'Cantonese':
        return result
    for dictionary, reason in [(SPELLINGS, 'spelling'), (SPOKEN, 'spoken')]:
        for old, new in dictionary.items():
            for m in re.finditer(old, text):
                offer(old, new, reason, m.start())
    # Match the user's preferred vocabulary by Jyutping, including tone.
    by_sound = {}
    for _, target in pairs:
        if CJK.fullmatch(target) and 2 <= len(target) <= 12:
            key = sounds(target)
            if key:
                by_sound.setdefault((len(target), _relaxed(key)), []).append((target, key))
    if by_sound:
        lengths = sorted({n for n, _ in by_sound})
        for match in CJK.finditer(text):
            original = match.group()
            for n in lengths:
                for pos in range(len(original) - n + 1):
                    part = original[pos : pos + n]
                    key = sounds(part)
                    for target, preferred in by_sound.get((n, _relaxed(key)), []):
                        offer(
                            part,
                            target,
                            'homophone' if key == preferred else 'pronunciation',
                            match.start() + pos,
                        )
    return result
