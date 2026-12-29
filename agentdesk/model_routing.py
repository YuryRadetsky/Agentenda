"""Conservative routing for short, text-only Codex drafts."""
import json
from pathlib import Path
import re

LIGHT = 'gpt-6-luna'
SIMPLE = re.compile(
    r'^(?:переведи(?:те)?|сократи(?:те)?|исправь(?:те)? опечатки|перефразируй(?:те)?|'
    r'отсортируй(?:те)?|составь список|придумай заголовок|translate|shorten|fix typos|'
    r'rephrase|sort|summari[sz]e|write a title)\b', re.I)
COMPLEX = re.compile(
    r'архитектур|ревью|безопас|код\b|миграци|исслед|анализ|диагност|уязвим|'
    r'architect|review|secur|code\b|migrat|research|analy[sz]|debug|vulnerab|'
    r'\b(?:и затем|а затем|and then)\b', re.I)


def available(slug=LIGHT):
    # The catalog can confirm availability only. Never take CLI arguments from it.
    try:
        path = Path.home()/'.codex'/'models_cache.json'
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 8_000_000:
            return False
        models = json.loads(path.read_text(encoding='utf-8'))['models']
        return any(isinstance(m, dict) and m.get('slug') == slug
                   and m.get('visibility') == 'list' and m.get('supported_in_api') is True
                   for m in models)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return False


def select_model(provider, configured, step, spec, brief):
    if (provider != 'codex' or configured not in ('inherit', 'default', '')
            or step not in ('plan', 'produce') or spec.get('quality_gate')
            or len(brief) > 400 or not SIMPLE.match(brief.strip())
            or COMPLEX.search(brief+' '+spec.get('title','')+' '+spec.get('deliverable',''))):
        return configured
    return LIGHT if available() else configured
