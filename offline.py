from pathlib import Path
from functools import lru_cache
import re
import gpu

root = Path(__file__).parent / "models"

def glossary():
    sections = {"Общие": {}}
    current = sections["Общие"]
    for line in (root/"dictionary.txt").read_text(encoding="utf-8-sig").splitlines():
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
        return engine.translate_llm(text, topic, terms)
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
            best = translate(best)
        lines.append(f"{best.strip()} [{i}]")
    return "Выдержки из книг (английские фрагменты переведены автоматически)\n"+"\n\n".join(lines)


def check_values(source, translated):
    """Report differences, allowing decimal commas in Russian."""
    from collections import Counter
    def values(text):
        numbers = re.findall(r"(?<![0-9])[-−+]?\d+(?:[.,]\d+)?%?",text)
        return Counter(number.replace(",",".").replace("−","-") for number in numbers)
    original = values(source)
    output = values(translated)
    warnings = []
    if original != output:
        missing = list((original-output).elements())
        extra = list((output-original).elements())
        if missing:
            warnings.append("Проверьте числа из оригинала: "+", ".join(missing))
        if extra:
            warnings.append("Новые числа в переводе: "+", ".join(extra))
    operators = r"[=<>≤≥±≠≈∑√∞∫^]"
    if Counter(re.findall(operators,source)) != Counter(re.findall(operators,translated)):
        warnings.append("В переводе изменились математические знаки.")
    return warnings
