"""Provider-agnostic LLM client + a grounding guard.

The LLM never computes anything. It receives a JSON fact sheet that our code produced and
is asked to explain it. Before we accept its text we extract every number it wrote and check
that each one exists in the fact sheet (allowing for rounding). Any unknown number ->
the text is rejected and the deterministic template summary is used instead, and the UI
shows which source the summary came from."""

import json
import re

import httpx

from ..config import get_settings

NUM_RE = re.compile(r"(?<![A-Za-z])[-+]?\d[\d,]*\.?\d*")


def llm_enabled() -> bool:
    s = get_settings()
    return bool(s.llm_base_url and s.llm_model)


def _flatten_numbers(obj, out):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        out.add(float(obj))
    elif isinstance(obj, str):
        for m in NUM_RE.findall(obj):
            v = _to_float(m)
            if v is not None:
                out.add(v)
    elif isinstance(obj, dict):
        for v in obj.values():
            _flatten_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _flatten_numbers(v, out)


def _to_float(s):
    try:
        return float(s.replace(",", "").rstrip("."))
    except ValueError:
        return None


def check_grounding(text: str, facts) -> dict:
    """Every number in `text` must match a fact-sheet number (±2% or same after rounding),
    or be a small ordinal/count (<= 10), or a value in km that equals a fact in metres."""
    known = set()
    _flatten_numbers(facts, known)
    unknown = []
    for m in NUM_RE.findall(text):
        v = _to_float(m)
        if v is None or abs(v) <= 10:
            continue
        ok = any(
            abs(v - k) <= max(0.02 * abs(k), 0.51) or abs(v * 1000 - k) <= 0.05 * abs(k) or abs(v - k / 1000) <= 0.06
            for k in known
        )
        if not ok:
            unknown.append(m)
    return {"grounded": not unknown, "unknown_numbers": unknown[:10], "checked_numbers": len(NUM_RE.findall(text))}


def chat(system: str, user: str, max_tokens=600) -> str:
    s = get_settings()
    url = s.llm_base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if s.llm_api_key:
        headers["Authorization"] = f"Bearer {s.llm_api_key}"
    r = httpx.post(url, headers=headers, timeout=s.llm_timeout_s, json={
        "model": s.llm_model, "temperature": 0.2, "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    })
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()


SYSTEM = (
    "You are a retail expansion analyst for Savomart, a neighbourhood grocery chain in Chennai. "
    "You explain pre-computed site analytics to a Business Development manager. "
    "STRICT RULES: use ONLY numbers that appear in the JSON facts; never estimate, convert or invent "
    "figures (no populations, incomes, rents or percentages that are not in the facts). If something is "
    "unknown, say it is unknown. Be concise and concrete. Plain text, no markdown headings."
)


def grounded_summary(task: str, facts: dict, fallback: str) -> tuple[str, str, dict]:
    """Returns (text, source, check). source in {'llm', 'template', 'template (llm rejected)', ...}."""
    if not llm_enabled():
        return fallback, "template", {"grounded": True, "note": "No LLM configured"}
    try:
        text = chat(SYSTEM, f"{task}\n\nFACTS (JSON):\n{json.dumps(facts, default=str)}")
    except Exception as e:  # provider down / quota / timeout: degrade gracefully
        return fallback, "template (llm unavailable)", {"grounded": True, "note": f"LLM error: {e.__class__.__name__}"}
    check = check_grounding(text, facts)
    if not check["grounded"]:
        return fallback, "template (llm rejected)", {**check, "rejected_text": text[:1500]}
    return text, f"llm:{get_settings().llm_model}", check
