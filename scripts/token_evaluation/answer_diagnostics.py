"""Private post-answer checks. These do not grade answers or affect prompts."""
import json
import re

from .initial_trace import inventory_record

_SMALL = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
          "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]


def _explicit_waits(text, count, delay):
    """Require both a count attached to waits and a per-wait duration in the answer."""
    text = re.sub(r'"[^"]*"|“[^”]*”', ' ', text.lower())
    text = re.sub(r"[\x60*_]", "", text)
    number = str(count)
    if 0 <= count < len(_SMALL):
        number += "|" + _SMALL[count]
    if count == 0:
        number += "|no"
    number = rf"(?<![\w.+-])(?:{number})\b"
    duration = (rf"(?<![\w.+-]){delay}\s*[- ]?(?:ms|milliseconds?)\b"
                r"(?!\s*(?:(?:in )?total|timeout|deadline))")
    waits = r"(?:waits?|sleeps?|pauses?)"
    count_patterns = (
        rf"{number}\s+(?:intervening |intermediate |such )?(?:{duration}\s+)?{waits}\b",
        rf"\b{waits}(?: count)?\s*(?:is|of|=|:)?\s*(?:at most |up to )?{number}\s+times\b",
        rf"\b(?:{waits} count|maximum waits?|max waits?|waits\s*[:=])\s*(?:is|=|:)?\s*{number}(?!\s*(?:ms|milliseconds?))",
    )
    if not any(re.search(pattern, text) for pattern in count_patterns):
        return False
    return bool(re.search(
        rf"(?:\bwait schedule\s+(?:is|of)\s+{duration}|"
        rf"{duration}\s+delay occurs (?:only )?between retryable (?:submissions|attempts)\b|"
        rf"\b{waits}\b(?:\s+(?:of|for|is|are|each|lasts?|lasting|up to|at|delay|duration|times|between)){{0,3}}"
        rf"[, :=-]+{duration}|"
        rf"{duration}[\s-]+(?:each|per wait|between|{waits})\b|"
        rf"\b(?:each for|each|per wait|delay)\s*(?:is|of|=|:)?\s*{duration})", text))


def check(text, task, trace):
    result = {}
    delivered = inventory_record(trace) and trace.get('outcome') == 'delivered'
    expected = task.get('oracle', {}).get('facts')
    schedule = isinstance(expected, dict) and all(type(expected.get(k)) is int for k in ('wait_count', 'delay_ms'))
    if not delivered and not schedule:
        return result
    try:
        public = json.loads(text)
    except (TypeError, ValueError):
        public = None
    if delivered:
        sources = public.get('sources') if isinstance(public, dict) else None
        result['inventory_sources_missing'] = not (
            isinstance(sources, list) and any(isinstance(source, str) and source.strip() for source in sources))
    if schedule:
        facts = public.get('facts') if isinstance(public, dict) else []
        answer = ' '.join(f for f in facts if isinstance(f, str)) if isinstance(facts, list) else ''
        result['explicit_wait_schedule'] = _explicit_waits(answer, expected['wait_count'], expected['delay_ms'])
    return result
