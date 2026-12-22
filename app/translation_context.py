"""Conservative whole-cue dialogue corrections; never replace inside sentences."""
import unicodedata


def phrase(text):
    text = unicodedata.normalize('NFC', text).casefold().strip()
    return ' '.join(text.strip(' .!?。！？،؛؟״"“”«»').split())


GREETINGS = {
    'ar': {'مرحبا': 'Xin chào.'},
    'fr': {'bonjour': 'Xin chào.'},
    'cs': {'dobrý den': 'Xin chào.'},
    'pl': {'dzień dobry': 'Xin chào.'},
    'hr': {'dobar dan': 'Xin chào.'},
    'ur': {'السلام علیکم۔': 'Xin chào.', 'السلام علیکم': 'Xin chào.'},
}


def dialogue_override(texts, index, src, dst, log=None):
    if dst != 'vi':
        return None
    key = phrase(texts[index])
    fixed = GREETINGS.get(src, {}).get(key)
    if fixed:
        return fixed
    # These isolated words have multiple valid meanings. Nearby explicit
    # context wins; otherwise use a dialogue greeting and request review.
    if (src, key) not in (('he', 'שלום'), ('uk', 'вітаю')):
        return None
    nearby = ' '.join(phrase(t) for t in texts[max(0,index-1):index] + texts[index+1:index+2])
    if src == 'uk' and any(term in nearby for term in (
            'народження', 'перемог', 'весіл', 'одруж', 'закінчення', 'диплом', 'вітаємо')):
        return 'Chúc mừng.'
    if src == 'he' and any(term in nearby for term in ('מלחמה', 'הסכם', 'עולם', 'מדינות')):
        return 'Hòa bình.'
    if log:
        log('Cần kiểm tra câu %d: %r có nhiều nghĩa; tạm chọn lời chào theo hội thoại.' %
            (index+1, texts[index]))
    return 'Xin chào.'
