"""Hardware profile, local model catalog and routing preferences."""
import json
import math
from pathlib import Path
import tempfile

import engine
from llm import registry


TASKS = {"explain": "Объяснение", "summary": "Саммари и ответ по книгам"}
CATALOG = {
    engine.CHAT: {
        "name": "Qwen 2.5 3B", "quantization": "Q4_K_M",
        "vram": 0, "ram": 8, "launch": "Ollama · CPU или GPU",
        "tasks": list(TASKS),
        "purpose": "Быстрые пояснения и короткие обзоры. На CPU работает медленнее.",
    },
    engine.STRONG: {
        "name": "Qwen 2.5 14B", "quantization": "Q3_K_M",
        "vram": 6, "ram": 16, "launch": "Ollama · CPU + GPU, 16 слоёв на GPU",
        "tasks": list(TASKS),
        "purpose": "Подробный разбор и сопоставление нескольких источников. Требует больше времени.",
    },
}
ROUTERS = {
    "balanced": "По задаче · быстрая модель для объяснений, мощная для саммари",
    "compact": "Экономный · самая лёгкая совместимая модель для обеих задач",
}


def profile_path():
    return engine.STATE / "model_setup.json"


def stored_profile():
    path = profile_path()
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def profile_from(data):
    memory = {}
    for key, low, high in (("vram", 0, 256), ("ram", 1, 2048)):
        value = data.get(key)
        if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
            raise ValueError(f"Укажите {key.upper()} в ГБ (от {low} до {high}).")
        memory[key] = value
    router = data.get("router")
    if not isinstance(router, str) or router not in ROUTERS:
        raise ValueError("Выберите оркестратор.")
    return {**memory, "router": router}


def recommendations(profile):
    compatible = [tag for tag, entry in CATALOG.items()
                  if profile["ram"] >= entry["ram"] and profile["vram"] >= entry["vram"]]
    result = {}
    for task in TASKS:
        choices = [tag for tag in compatible if task in CATALOG[tag]["tasks"]]
        high_quality = profile["router"] == "balanced" and task == "summary"
        result[task] = choices[-1 if high_quality else 0] if choices else None
    return result, compatible


def configure(data):
    action = data.get("action", "get")
    if action not in ("get", "recommend", "save"):
        raise ValueError("Неизвестное действие настройки моделей.")
    profile = stored_profile() if action == "get" else profile_from(data)
    detected = engine.models()
    try:
        version = engine.ollama('version',timeout=1).get('version') if detected.keys() & CATALOG.keys() else None
    except (ValueError,AttributeError):
        version = None
    response = {
        "profile": profile, "tasks": TASKS, "routers": ROUTERS,
        "catalog": {tag: {**entry, "installed": tag in detected, "profile":registry.profile(tag,detected.get(tag),version)} for tag, entry in CATALOG.items()},
    }
    if profile is not None:
        recommended, compatible = recommendations(profile)
        response.update(recommended=recommended, compatible=compatible)
    if action == "save":
        requested = data.get("overrides", {})
        if not isinstance(requested, dict) or set(requested) - TASKS.keys():
            raise ValueError("Неизвестная задача модели.")
        overrides = {}
        for task, tag in requested.items():
            if not isinstance(tag, str) or tag not in compatible or task not in CATALOG[tag]["tasks"]:
                raise ValueError("Выберите модель, подходящую для этой задачи и конфигурации.")
            overrides[task] = tag
        profile["overrides"] = overrides
        path = profile_path()
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
                tmp = out.name
                json.dump(profile, out, ensure_ascii=False)
            Path(tmp).replace(path)
        finally:
            if tmp:
                Path(tmp).unlink(missing_ok=True)
    return response


def model_for(task, strong=False):
    profile = stored_profile()
    if strong is True:
        if profile and engine.STRONG not in recommendations(profile)[1]:
            raise ValueError('Для выбранной модели требуется не менее 6 ГБ VRAM и 16 ГБ RAM.')
        return engine.STRONG
    if profile is None:
        return engine.CHAT
    recommended, compatible = recommendations(profile)
    chosen = profile.get("overrides", {}).get(task)
    if not compatible:
        raise ValueError('Для заданного объёма памяти нет совместимой модели.')
    if chosen in compatible:
        return chosen
    selected = recommended[task]
    installed = engine.models()
    if selected and selected not in installed:
        return next((tag for tag in compatible if tag in installed and task in CATALOG[tag]["tasks"]), selected)
    return selected or engine.CHAT
