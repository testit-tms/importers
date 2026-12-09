"""Allure link-pattern helpers: short ID -> URL."""
import json
import logging
import os
import re
from typing import Dict, Iterable, Optional

URL_PATTERN = re.compile(
    r"^(ht|f)tp(s?)\:\/\/[0-9a-zA-Z]([-.\w]*[0-9a-zA-Z])*(:(0-9)*)*(\/?)"
    r"([a-zA-Z0-9\-\.\?\,\'\/\\\+&amp;%\$#_]*)?$"
)

_ALLURE_LINK_PATTERN_KEY = re.compile(
    r'^allure\.link\.([^.]+)\.pattern\s*=\s*(.+)$'
)


def is_valid_url(url: str) -> bool:
    return bool(url) and bool(URL_PATTERN.fullmatch(url))


def parse_link_patterns(raw: Optional[str]) -> Dict[str, str]:
    """Parse JSON object of type -> pattern with {} placeholder."""
    if not raw or not str(raw).strip():
        return {}

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        logging.warning(f'Invalid link patterns JSON: {exc}')
        return {}

    if not isinstance(data, dict):
        logging.warning('Link patterns JSON must be an object of type -> pattern')
        return {}

    patterns: Dict[str, str] = {}
    for key, value in data.items():
        if not key or not value:
            continue
        patterns[str(key).lower()] = str(value)
    return patterns


def _allure_properties_candidates(results_dir: str) -> Iterable[str]:
    yield os.path.join(results_dir, 'allure.properties')
    yield os.path.join(os.path.dirname(os.path.abspath(results_dir)), 'allure.properties')


def _parse_allure_properties_file(path: str) -> Dict[str, str]:
    patterns: Dict[str, str] = {}
    with open(path, encoding='utf-8') as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith('#') or line.startswith('!'):
                continue
            match = _ALLURE_LINK_PATTERN_KEY.match(line)
            if match:
                patterns[match.group(1).lower()] = match.group(2).strip()
    return patterns


def load_allure_properties_patterns(results_dir: Optional[str]) -> Dict[str, str]:
    """Load allure.link.<type>.pattern from allure.properties near results."""
    if not results_dir:
        return {}

    for path in _allure_properties_candidates(results_dir):
        if not os.path.isfile(path):
            continue
        try:
            patterns = _parse_allure_properties_file(path)
        except OSError as exc:
            logging.warning(f'Failed to read {path}: {exc}')
            continue
        if patterns:
            return patterns
    return {}


def resolve_link_url(
        url: Optional[str],
        link_type: Optional[str],
        patterns: Optional[Dict[str, str]]) -> Optional[str]:
    """Return a valid URL, or None if the link should be skipped."""
    if not url:
        return None

    url = str(url).strip()
    if not url:
        return None
    if is_valid_url(url):
        return url

    patterns = patterns or {}
    key = (link_type or '').lower()
    pattern = patterns.get(key)
    if not pattern or '{}' not in pattern:
        return None

    resolved = pattern.replace('{}', url, 1)
    return resolved if is_valid_url(resolved) else None
