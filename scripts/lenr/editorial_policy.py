"""Versioned thematic decisions for verified LENR records."""
import re
from unicodedata import normalize

VERSION = 'LENR-2026-12-28'
HYPOTHESES = 'Гипотезы'
RESTRICTED = re.compile(
    r'\bsha[ -]?256\b|\bpreimage resistance\b|\bcryptanalysis\b|'
    r'\b(?:atomic|nuclear|thermonuclear) (?:bomb|weapon)s?\b|'
    r'атомн\w+ бомб|ядерн\w+ оруж', re.I)
PRIMARY = re.compile(
    r'\blenr\b|cold (?:nuclear )?fusion|low.energy nuclear reactions?|condensed matter nuclear|'
    r'холодн\w+ (?:ядерн\w+ )?синтез|низкоэнергетическ\w+ ядерн|'
    r'kalte[nr]? fusion|fusion froide|fusione fredda|低エネルギー核反応|核冷聚变', re.I)
PHYSICS = re.compile(
    r'palladium|deuteri|hydrogen|calorimetr|excess heat|lattice|coulomb|nucleon|tunnel|'
    r'transmut|nuclear react|vacanc|resonan[ct]|isotop|nuclear fusion|thermalization|fusion rate|nuclear structure|'
    r'паллади|дейтери|водород|калориметр|тепловыдел|реш[её]тк|кулон|нуклон|'
    r'туннел|трансмутац|ваканс|резонанс|изотоп|ядерн', re.I)
RELATED = re.compile(
    r'lattice[- ](?:confinement|assisted) fusion|solid[- ]state fusion|'
    r'(?:palladium.{0,35}deuteri|deuteri.{0,35}palladium)|'
    r'паллади.{0,35}дейтери|дейтери.{0,35}паллади|格子閉じ込め核融合', re.I)
INTERDISCIPLINARY = re.compile(
    r'earth.s crust|interstellar|geophys|cosmolog|cosmic|элемент\w+ земн|земн\w+ кор|'
    r'геофиз|космофиз|interdisciplinar|междисциплин', re.I)
HYPOTHESIS = re.compile(
    r'hypothes|conjectur|proposed mechanism|предполагаем\w+ механизм|гипотез|'
    r'propos\w+ (?:a |an |the )?(?:physical |theoretical )?(?:model|mechanism)', re.I)
THEORY = re.compile(
    r'theor|model|simulation|framework|mechanism|modell|теори|модел|механизм', re.I)
INCIDENTAL = re.compile(
    r'warp propulsion|intergalactic ether|livestock microbial fuel cell|'
    r'quantum processor.{0,90}lenr power source|mitochondrial fusion|coldfusion server|\bcfml\b', re.I)


def classify(title, excerpt):
    """Classify a verified abstract separately from a title or a catalogue snippet."""
    title = normalize('NFKC', title)
    excerpt = normalize('NFKC', excerpt or '')
    if RESTRICTED.search(title):
        return 'E', 'TOPIC_OUTSIDE_EDITORIAL_SCOPE'
    if not excerpt:
        return None, 'TOPIC_EVIDENCE_NEEDED'
    title_connection = PRIMARY.search(title) or RELATED.search(title)
    physical_content = PHYSICS.search(excerpt)
    direct = PRIMARY.search(excerpt) and physical_content
    related = RELATED.search(excerpt) and physical_content
    if INCIDENTAL.search(title):
        # A proposed application may still contain LENR research. Demand
        # independently described nuclear physics in the source evidence.
        if not (direct and len({term.lower() for term in PHYSICS.findall(excerpt)})>=2):
            return 'E', 'LENR_MENTION_WITHOUT_DESCRIBED_NUCLEAR_RESEARCH'
        return 'D', 'INTERDISCIPLINARY_LENR_HYPOTHESIS'
    # A title can establish the connection when the abstract independently
    # describes a physical mechanism or system rather than repeating the label.
    if not (direct or related or (title_connection and physical_content)):
        return 'E', 'NO_SUBSTANTIVE_LENR_CONNECTION'
    if INTERDISCIPLINARY.search(title) or (title_connection and INTERDISCIPLINARY.search(excerpt)):
        return 'D', 'INTERDISCIPLINARY_LENR_HYPOTHESIS'
    if not direct and not PRIMARY.search(title) and (related or RELATED.search(title)):
        return 'C', 'RELATED_PHYSICAL_SYSTEM'
    if THEORY.search(title) or HYPOTHESIS.search(excerpt):
        return 'B', 'LENR_MODEL_OR_MECHANISM'
    return 'A', 'DIRECT_LENR_CONTENT'


def hypothesis(category, title, excerpt):
    return category == 'D' or (category == 'B' and bool(HYPOTHESIS.search(title + ' ' + excerpt)))


def original_headline(row):
    return bool(row.get('original_title')) and (
        row.get('translation_method') == 'bibliographic_template'
        or row.get('title','').startswith('Материал по теме «'))
