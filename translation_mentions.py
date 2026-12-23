"""Shared text-only mention boundaries for detection, protection and validation.

LINE metadata is handled by the event boundary. This fallback preserves existing
mixed-script display names while leaving following sentence words translatable.
"""

import re

_MENTION_STOPWORDS = frozenset("""
a ada agar akan all ambil and anda apa are as at atau awas bagi bagus bahan bahaya bahwa
baik baja banget bantu barang baru batang be before belum benar beres besi besok bilang
bisa bocor boleh book buat buka bukan butuh by can capek cek cepat cuti dalam dan dari
datang dengan di dia dilarang dipahami diperhatikan ditandai do dong for from gak ganti
gimana gudang gunakan habis harap harus has hati have if in informasi ini is it itu izin jangan
jika juga kalau kami karena kasih keluar kemarin kerja kipas kirim kita kolom lagi
lantai lembur libur lihat maaf macet maka masih masuk material mau may memahami menggunakan
menjaga mereka mesin minta mohon must nanti no not of oli on only operator or order pada
pakai pake panggil pasang pekerja pelindung pergi perlu pipa please pompa produk
produksi proses pulang rusak saat sakit salah sampai saya sebelum sedang sekarang selalu
segera selesai semua sesuai setiap should siap stok sudah supaya suruh tadi tapi terima terkait
tersebut that the this tidak to tolong tunggu tutup udah untuk use wajib with without
work worker yang you
atasan bagian bermain cairan dua mengobrol merokok minyak selagi selama stasiun tidur
lokasi tempat ruang seragam shift kumpulkan foto cuci cucilah sepertinya tampaknya para
""".split())

_alias_lookup = None


def register_alias_lookup(lookup):
    """Use the live directory without importing the webhook application."""
    global _alias_lookup
    _alias_lookup = lookup


def is_known_name(value):
    """Exact directory evidence for a name already isolated by a role grammar."""
    return bool(value and _alias_lookup and _alias_lookup("", value))


def leading_alias(prefix, text):
    """A CJK alias after a mention must be known and separated from the message."""
    match = re.match(r"([\u3400-\u9fff]{2,8})[ \t]+(?=\S)", text)
    if match and _alias_lookup and _alias_lookup(prefix, match[1]):
        return match[0]
    return ""


def _operational_subject(token, following):
    """A machine followed by 的料 or a station followed by a process starts the body."""
    return (re.fullmatch(r"[A-Za-z]{1,3}\d{1,3}(?:-[A-Za-z0-9]+)?", token)
            and re.match(r"[ \t]*(?:的?(?:料|材料|棒材|機台|机台|(?:[拋抛]光|研磨|倒角|冷抽|削皮|[矯矫]直)[機机])|(?:已[經经]?|再也?|都)?(?:[滿满區区]|那[邊边]|放[不滿满]|不能再?放|(?:[無无]法|[沒没][辦办]法)再?放|[沒没]有?(?:位|空))|"
                         r"(?i:(?:sudah|telah|penuh|tidak|belum)\b))", following)
            or re.fullmatch(r"\d+|satu|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan|sepuluh", token, re.I)
            and re.match(r"[ \t]+(?:unit |buah )?(?:komputer|pc)\b", following, re.I)
            or re.fullmatch(r"[0-9]{3}", token)
            and re.match(r"[ \t]*(?:站|[拋抛]光|研磨|包[裝装]|[檢检][驗验])", following))


def extract_mentions(text):
    """Extract textual @mentions without requiring LINE mention metadata.

    Besides native ``@name`` mentions, workers frequently paste the display-name
    form ``@(杰弗)`` / ``@（杰弗）`` as ordinary text.  The old parser did not
    recognize that form, so the name was sent to the translation model and could
    be deleted while only ``@()`` survived.  Keep the exact source substring.
    """
    if not text or not isinstance(text, str):
        return []
    mentions = []

    # Plain-text LINE-style display names: @(杰弗), @（杰弗）, @(John Doe).
    # Require a non-empty body so a damaged literal @() is never treated as a
    # valid identity-bearing mention.
    for match in re.finditer(
        r'@\((?=[^)\r\n]{1,80}\))(?=[^)\r\n]*\S)[^)\r\n]{1,80}\)'
        r'|@（(?=[^）\r\n]{1,80}）)(?=[^）\r\n]*\S)[^）\r\n]{1,80}）',
        text,
    ):
        mention = match.group(0)
        if mention[2:-1].strip() and mention not in mentions:
            mentions.append(mention)

    # English @mentions: grab @word + up to 2 more, trim Indonesian words from end.
    for m in re.finditer(r'@([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\s+([A-Za-z0-9_.-]+))?(?:\s+([A-Za-z0-9_.-]+))?', text):
        first = m.group(1)
        # ``@All`` is a reserved LINE broadcast mention, never a person's
        # multi-word display name.  The generic Latin-name parser used to
        # greedily swallow the next two Indonesian words (for example,
        # ``@All Harap perhatikan``), causing those words to bypass translation
        # and sometimes trip the purity/fidelity guards.  Bound it exactly even
        # when webhook mention metadata is absent or malformed.
        if first.lower() == 'all':
            mention = text[m.start():m.start() + len(first) + 1]
            if mention not in mentions:
                mentions.append(mention)
            continue
        if first.lower() in _MENTION_STOPWORDS:
            continue
        end = m.end(1)
        for index in (2, 3):
            word = m.group(index)
            if (not word or word.lower() in _MENTION_STOPWORDS
                    or _operational_subject(word, text[m.end(index):])):
                break
            end = m.end(index)
        mention = text[m.start():end]
        if mention not in mentions:
            mentions.append(mention)
    # Chinese/Japanese @mentions, optionally followed by a parenthesized role.
    #
    # LINE metadata frequently marks only the CJK part as the actual mention,
    # while workers append the person's Latin display name as plain text, e.g.
    # ``@蘇比 sobirin``.  Protecting only ``@蘇比`` leaves ``sobirin`` inside the
    # translatable sentence.  The Chinese-target purity gate then (correctly for
    # ordinary source words, incorrectly for this name) rejects it as an
    # untranslated Indonesian word.  Extend the textual mention by up to two
    # conservative Latin name tokens, but stop before common
    # Indonesian sentence words so ``@阿明 jika ...`` never swallows ``jika``.
    for m in re.finditer(
        r'@[\u4e00-\u9fff\u3040-\u30ff]+(?:\s*[\uff08(][^\uff09)]*[\uff09)])?',
        text,
    ):
        end = m.end()
        tail_end = end
        # A closing name/role parenthesis explicitly ends the mention.
        for _ in range(0 if text[end - 1:end] in {")", "）"} else 2):
            tail = re.match(r'\s+([A-Za-z][A-Za-z0-9_.-]{1,31})', text[tail_end:])
            if not tail:
                break
            token = tail.group(1)
            if (token.lower() in _MENTION_STOPWORDS
                    or _operational_subject(token, text[tail_end + tail.end():])):
                break
            tail_end += tail.end()
        mention = text[m.start():tail_end].rstrip()
        if mention and len(mention) > 1 and mention not in mentions:
            mentions.append(mention)
    # @All
    for m in re.findall(r'@[Aa][Ll][Ll](?![A-Za-z0-9_.-])', text):
        if m not in mentions:
            mentions.append(m)
    # Pipeline placeholders (privacy masks such as ``__QG_KEEP_900_ABCD1234__``,
    # ``__MENTION_1__``, glossary ``__QG_TERM_*``) are Latin tokens, so the
    # name parsers above could absorb one that follows a mention, e.g.
    # ``@budi santoso 山多`` masked to ``@budi santoso __QG_KEEP_900_...__``.
    # A mention that owns the placeholder hides it from the provider, the
    # privacy layer then reports it missing, and the raw token is restored
    # into the LINE reply.  Trim them from the mention tail so the placeholder
    # stays in the translatable text where its own layer restores it.
    trimmed = []
    for mention in mentions:
        mention = _strip_trailing_placeholders(mention)
        if mention and len(mention) > 1 and mention not in trimmed:
            trimmed.append(mention)
    return list(dict.fromkeys(trimmed))


_PIPELINE_PLACEHOLDER_TAIL = re.compile(r'(?:\s*__[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*__)+\s*$')


def _strip_trailing_placeholders(mention):
    """Remove pipeline placeholders a textual mention parser swallowed at its end."""
    if not mention or '__' not in mention:
        return mention
    stripped = _PIPELINE_PLACEHOLDER_TAIL.sub('', mention).rstrip()
    return stripped if stripped.startswith('@') and len(stripped) > 1 else ''


def mention_spans(text):
    """Return non-overlapping spans in source order, resolving overlaps by length."""
    spans = []
    for literal in sorted(extract_mentions(text), key=len, reverse=True):
        position = 0
        while True:
            start = text.find(literal, position)
            if start < 0:
                break
            end = start + len(literal)
            if not any(start < old_end and end > old_start
                       for old_start, old_end, _ in spans):
                spans.append((start, end, literal))
            position = end
    return sorted(spans)


_MASK = re.compile(r"__MENTION_\d+__")
_TRAILING = re.compile(r"[ \t]*([\U0001f300-\U0001faff\u2600-\u27bf\ufe0f\u200d]+)?$")


def split_message(source):
    """Keep original mention surfaces, spacing and trailing emoji outside the grammar."""
    text = source.strip()
    spans = {start: end for start, end, _ in mention_spans(text)} if "@" in text else {}
    pos = 0
    while pos < len(text):
        mask = _MASK.match(text, pos)
        end = mask.end() if mask else spans.get(pos)
        if end is None:
            break
        pos = end
        while pos < len(text) and text[pos] in " \t":
            pos += 1
    if pos:
        pos += len(leading_alias(text[:pos], text[pos:]))
    tail = _TRAILING.search(text, pos).start()
    return text[:pos], text[pos:tail], text[tail:]
