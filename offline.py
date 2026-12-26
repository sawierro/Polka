from pathlib import Path
from functools import lru_cache
from collections import Counter
import hashlib
import re
import gpu

root = Path(__file__).parent / "models"

NUMBER = r"(?<![0-9])[-−+]?\d+(?:[.,]\d+)?(?:[eE][-−+]?\d+)?(?:[ \t]*%)?"
OPERATORS = r"[=<>≤≥±≠≈∑√∞∫^]"
PROTECTED = re.compile(
    r"```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`|"
    r"\$\$[\s\S]*?\$\$|\$[^$\n]+\$|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]|"
    r"\b(?:P|Pr|Var|Cov|E)\([^()\n]+\)|"
    r"(?<!\w)(?:SD|SE|[A-Za-zα-ωΑ-Ω][₀-₉0-9_]*)[ \t]*[:=<>≤≥≠≈][ \t]*"
    + NUMBER + r"|\[\d+(?:[–,-]\d+)*\]|https?://[^\s<>\]\)]+"
)


def glossary_version():
    path = root / "dictionary.txt"
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""

def glossary():
    sections = {"Общие": {}}
    current = sections["Общие"]
    path = root / "dictionary.txt"
    for line in (path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []):
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1], {})
        elif "=" in line:
            term, value = line.split("=", 1)
            current[term.strip().lower()] = value.strip()
    return sections

def matches(text, topic=""):
    groups = glossary()
    if topic and topic not in groups:
        raise ValueError("Неизвестная тема")
    terms = {}
    for name, entries in groups.items():
        if not topic or name in ("Общие",topic):
            terms.update(entries)
    if not terms:
        return {}
    pattern = r"(?<!\w)(?:" + "|".join(map(re.escape,sorted(terms,key=len,reverse=True))) + r")(?!\w)"
    return {m.group().lower():terms[m.group().lower()] for m in re.finditer(pattern,text,re.I)}

@lru_cache(maxsize=2)
def translator(profile):
    import ctranslate2
    from sentencepiece import SentencePieceProcessor
    medical = profile == "medical"
    folder = root / ("tico19" if medical else "translate-en_ru-1_9")
    source = folder / ("source.spm" if medical else "sentencepiece.model")
    target = folder / "target.spm" if medical else source
    model = ctranslate2.Translator(str(root/"medical" if medical else folder/"model"),
                                   device="cuda", compute_type="float32")
    return SentencePieceProcessor(model_file=str(source)), SentencePieceProcessor(model_file=str(target)), model

def translate(text,profile="general",topic=""):
    text = text.strip()
    if not text or len(text)>750:
        raise ValueError("Введите от 1 до 750 символов")
    terms = matches(text,topic)
    if text.lower() in terms:
        return terms[text.lower()]
    if profile == "llm":
        import engine
        translated = engine.translate_llm(text, topic, terms)
        if check_values(text, translated):
            translated = engine.translate_llm(text, topic, terms, strict=True)
        return translated
    if profile not in ("general","medical"):
        raise ValueError("Неизвестная модель")
    source, target, model = translator(profile)
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])|\n+",text)
    batch = [source.encode(s,out_type=str) for s in sentences if s.strip()]
    if any(len(seq)>490 for seq in batch):
        raise ValueError("Сократите предложение")
    if profile=="medical":
        for seq in batch:
            seq.append("</s>")
    results = model.translate_batch(batch,beam_size=4,max_decoding_length=600)
    return " ".join(target.decode(r.hypotheses[0]) for r in results)

def summarize(result):
    import re
    from engine import tokens
    terms = set(tokens(result["question"]))
    lines = []
    for i, item in enumerate(result["items"][:3],1):
        sentences = re.split(r"(?<=[.!?])\s+",item["body"])
        candidates = [s for s in sentences if 35 <= len(s) <= 600]
        if not candidates:
            candidates = [item["body"][:500]]
        best = max(candidates,key=lambda s:len(terms.intersection(tokens(s))))
        if re.search("[A-Za-z]{3}",best) and not re.search("[А-Яа-я]",best):
            best = checked_translation(best,translate(best))["text"]
        best = re.sub(r"\[\d+\]",lambda m:"\\"+m[0],best)
        lines.append(f"{best.strip()} [{i}]")
    return "Выдержки из книг (английские фрагменты переведены автоматически)\n"+"\n\n".join(lines)


def check_values(source, translated):
    """Report changed scientific notation, references and technical spans."""
    def number(token):
        return re.sub(r"[ \t]+", "", token).replace(",", ".").replace("−", "-").lower()

    def values(text):
        return Counter(number(token) for token in re.findall(NUMBER, text))

    units={'mg':'мг','kg':'кг','ml':'мл','cm':'см','mm':'мм','g':'г','min':'мин','km':'км'}
    def measured(text):
        pattern='('+NUMBER+r')\s*('+'|'.join([*units,*units.values()])+r')\b'
        return Counter((number(n),units.get(u,u)) for n,u in re.findall(pattern,text.lower()))

    original, output = values(source), values(translated)
    warnings = []
    if measured(source)!=measured(translated):
        warnings.append("Изменились единицы измерения.")
    negative=r"\b(?:not|never|without|не|нет|без|никогда)\b"
    if bool(re.search(negative,source,re.I))!=bool(re.search(negative,translated,re.I)):
        warnings.append("Проверьте отрицание.")
    missing = list((original-output).elements())
    extra = list((output-original).elements())
    if missing:
        warnings.append("Проверьте значения из оригинала: "+", ".join(missing))
    if extra:
        warnings.append("Новые значения в переводе: "+", ".join(extra))
    if Counter(re.findall(OPERATORS, source)) != Counter(re.findall(OPERATORS, translated)):
        warnings.append("В переводе изменились математические знаки.")

    def technical(text):
        tokens = []
        for match in PROTECTED.finditer(text):
            value = match[0]
            if value.startswith(("http://", "https://")):
                value = value.rstrip(".,;:!?")
            elif re.match(r"[\w]+[ \t]*[:=<>≤≥≠≈]", value):
                value = re.sub(NUMBER, lambda m: number(m[0]), value)
                value = re.sub(r"[ \t]+", "", value)
            tokens.append(value)
        return Counter(tokens)

    if technical(source) != technical(translated):
        warnings.append("В переводе изменились формулы, ссылки или код.")
    return warnings


def checked_translation(source, translated, topic=""):
    warnings = check_values(source, translated)
    return {
        "text": source if warnings else translated,
        "terms": matches(source, topic),
        "warnings": warnings,
        "original_used": bool(warnings),
    }
