"""Classify explicit source and memory instructions for the task adapter."""

import re

# Match an affirmative request for an existing artifact in the bound task question.
# A mention of memory in a source question is insufficient to change the first action.
_SAVED_FINDING = r"(?:previously\s+)?(?:saved|stored|prior|previous)\s+"
_FINDING_QUALIFIER = r"(?:[\w.+#…-]+\s+){0,2}"
_FINDING = (
    r"(?:(?:the|a|our|my|your|that)\s+)?"
    rf"(?:{_SAVED_FINDING}{_FINDING_QUALIFIER}findings?"
    r"|findings?\s+(?:that\s+)?(?:we|you|I)\s+(?:saved|stored))"
)
_FILE_ACTION = r"(?:read|check|inspect|open|look\s+up|retrieve)"
_FILE_GERUND = r"(?:reading|checking|inspecting|opening|looking\s+up|retrieving)"
_SOURCE_SUBJECT = r"(?:(?:we|you)(?:[’']ve|\s+have)?\s+|hav(?:e|ing)\s+)?(?:first\s+)?"
_SOURCE_VERB = rf"(?:{_FILE_GERUND}|read|(?:check|inspect|open)(?:ed)?|look(?:ed)?\s+up|retrieved?)\b"
_SOURCE_STEP = _SOURCE_SUBJECT + _SOURCE_VERB
_RECALL_SOURCE_STEP = _SOURCE_SUBJECT + rf"(?:finish(?:ed|ing)?\s+{_FILE_GERUND}\b|{_SOURCE_VERB})"
_FROM_ORIGIN = r"\bfrom\s+(?:(?:the|a|an|our|my|your|this|that|its|their)\s+)?"
_PATH_LIKE = r"(?:[\w./\\-]*[/\\][\w./\\-]+|[\w./\\-]+\.\w+)"
_NON_FILE_END = rf"(?![/\\]|\.\w|\s+{_FROM_ORIGIN}(?:file\b|{_PATH_LIKE}))"
_DETAIL_END = rf"(?:id|identifier|contents?|rule|summary)\b{_NON_FILE_END}"
_FIRST_ACTION = r"before\s+(?:(?:doing|you\s+do)\s+)?anything\s+else\b"
_FINDING_BOUNDARY = (
    rf"(?:[’']s)?\s+{_DETAIL_END}"
    r"|\s+(?:about|for|from|on|and|after|earlier|first)\b"
    rf"|\s+(?:once\s+{_RECALL_SOURCE_STEP}|(?:but\s+)?{_FIRST_ACTION})|\s*[.!?;,]|\s*$"
)
_FINDING_END = rf"{_NON_FILE_END}(?={_FINDING_BOUNDARY})"
# The suffix orders a direct request. It can describe an event when it follows a question.
_DIRECT_RECALL_END = (
    rf"{_NON_FILE_END}(?={_FINDING_BOUNDARY}|\s+before\s+{_RECALL_SOURCE_STEP}"
    rf"|\s+but\s+(?:only\s+)?{_FILE_ACTION}\b)"
)
_FINDING_DETAIL = r"(?:the\s+(?:id|identifier|content|rule|summary)\s+of\s+)?"
_RECALL_ALIAS = re.compile(
    rf"\b(?:read|look\s+up|retrieve)(?=\s+{_FINDING_DETAIL}{_FINDING}{_DIRECT_RECALL_END})"
    r"|\b(?:(?P<ongoing>reading|looking\s+up|retrieving)|(?P<past>looked\s+up|retrieved))"
    rf"(?=\s+{_FINDING_DETAIL}{_FINDING}{_FINDING_END})",
    re.IGNORECASE,
)
_RECALL_ALIAS_FORM = {None: "recall", "ongoing": "recalling", "past": "recalled"}
_ANSWER_ACTION = r"(?:include|give(?:\s+me)?|provide|return|show(?:\s+me)?|tell\s+(?:me|us)|report|summarize|describe|quote)"
_ASK_YOU = r"(?:(?:can|could|will|would)|(?:ca|could|wo|would)n[’']t)\s+you\s+"
_RECALL_REQUEST = re.compile(
    rf"""(?:^|[.!?;,\n])\s*(?:and\s+)?
    (?P<priority>first(?:\s*,)?\s+|{_FIRST_ACTION}\s*,\s*)?(?:{_ASK_YOU})?(?:please\s+)?
    (?P<polite_priority>first(?:\s*,)?\s+(?:please\s+)?)?
    (?P<other_action>(?:trace|compare|verify)\s+(?:[^\s.!?;,]+\s+){{1,60}}and\s+(?:also\s+)?(?=include\b|provide\b))?
    (?:
        (?P<recall_action>{_ANSWER_ACTION}|recall)\s+
        {_FINDING_DETAIL}{_FINDING}(?(other_action){_FINDING_END}|{_DIRECT_RECALL_END})
      | what(?:\s+(?:is|was)|[’']s)\s+(?:the\s+(?:id|identifier|content|rule)\s+of\s+{_FINDING}{_FINDING_END}
                               |in\s+{_FINDING}{_FINDING_END}
                               |(?=(?:the|our|my|your|that)\s+){_FINDING}{_FINDING_END}
                               |(?!(?:a|an)\s+){_FINDING}(?:[’']s)?\s+{_DETAIL_END})
      | what\s+(?:does|did)\s+{_FINDING}\s+(?:say|state|contain|report|recommend|show|record|describe)\b
      | (?:which|what)\s+(?:id|identifier)\s+(?:belongs?\s+to|identifies|corresponds?\s+to|is\s+(?:for|associated\s+with))\s+
        {_FINDING}{_FINDING_END}
      | what\s+did\s+(?:we|you|I)\s+(?:save|store)(?=\s+(?:earlier|previously|about|last\s+time)\b|\s*\?|\s*$)
    )""",
    re.IGNORECASE | re.VERBOSE,
)
_RECALL_PREFIX_GUARD = re.compile(
    r"(?:^|,)\s*(?:please\s+)?(?:(?:if|unless|when)\b|(?:do\s+not|don[’']t|never)\s*(?:,|$))"
    r"|^\s*for example\b|,\s*for example\s*$",
    re.IGNORECASE,
)
_NEXT_ACTION = rf"(?:{_FILE_ACTION}|verify|determine|test|explain|report|summarize|compare)"
_ADDITIONAL_ACTION = r"(?:trace|run|list|search|write|calculate|compute|count|multiply)"
_COMMAND = rf"(?:{_NEXT_ACTION}|{_ADDITIONAL_ACTION}|{_ANSWER_ACTION}|recall)(?=[.!?]?(?:\s|$))"
_DIRECT_COORDINATION = re.compile(rf"\s+and\s+(?={_COMMAND})", re.I)
_POLITE_COMMAND = rf"(?:{_ASK_YOU}|please\s+)"
_QUESTION = (
    r"(?:(?:(?:in|on|at|to|for|of|from|by|under|with|within|without|through|over)\s+)?"
    r"(?:what|who(?:m|se)?|which|where|why|when|how)|[a-z]+n[’']t|is|are|was|were|do|does|did|has|have|can|could|would|will|should)"
    r"\b(?=[^!?;\n]*\?)"
)
_INDEPENDENT_ACTION = rf"(?:{_POLITE_COMMAND}|{_COMMAND}|{_QUESTION})"
_SOURCE_BEFORE_COMMAND = rf"(?:after|once)\s+{_RECALL_SOURCE_STEP}[^!?;\n]*?,\s*(?={_INDEPENDENT_ACTION})"
_THEN = r"\b(?:and\s+)?then"
_ORDERED_ACTION = (
    rf"(?:\band\s+(?:{_NEXT_ACTION}(?=\s)|{_POLITE_COMMAND}{_COMMAND}"
    rf"|(?:{_ADDITIONAL_ACTION}|{_ANSWER_ACTION})\s+(?:me|us|the|an?|this|that|its?|their|both|whether|how)\b)"
    rf"|(?:,\s*and|{_THEN}\s*,?)\s+{_INDEPENDENT_ACTION}"
    rf"|{_THEN}\s*,?\s*(?:after|once)\s+{_RECALL_SOURCE_STEP}"
    rf"|\band\s+{_SOURCE_BEFORE_COMMAND})"
)
_LEADING_SOURCE_COMMAND = re.compile(rf"\s*{_SOURCE_BEFORE_COMMAND}", re.I)
_COMMAND_START = re.compile(rf"\s*(?:(?:and\s+)?(?:then(?:\s+again)?|next)[, ]+)?{_INDEPENDENT_ACTION}", re.I)
_CONTEXT_NOTE = re.compile(
    r"\s*(?:for\s+(?:the\s+record|context)\b|(?:then\s+again[, ]+)?(?:(?:yesterday|today|previously|currently)[, ]+)?"
    r"(?:the|this|these|those|it|they)\s+)", re.I
)
_ANAPHOR = r"before\s+(?:doing|you\s+do)\s+so,?\s+"
_BEFORE_DOING_SO = re.compile(rf"\s*{_ANAPHOR}(?:please\s+)?(?:first\s+)?{_FILE_ACTION}\b", re.I)
_FINDING_OBJECT = rf"(?:{_FINDING_DETAIL}{_FINDING}|(?:the|that|this)\s+finding)"
_READ_FINDING = rf"(?:(?:you\s+)?read|reading)\s+{_FINDING_OBJECT}(?:\s+itself)?{_FINDING_END}"
_BEFORE_READING_IT = re.compile(
    rf"\s*before\s+(?:(?:you\s+)?read|reading)\s+it(?:\s+itself)?(?:\s*,\s*|\s+)(?:please\s+)?(?:first\s+)?{_FILE_ACTION}\b", re.I
)
_BEFORE_RECALL_TARGET = re.compile(
    rf"\bbefore\s+(?:(?:(?:you\s+)?(?:recall|retrieve|look\s+up)|recalling|retrieving|looking\s+up)\s+"
    rf"(?:{_FINDING_OBJECT}(?:\s+itself)?{_FINDING_END}|it\b{_NON_FILE_END})|{_READ_FINDING})", re.I
)
_THEN_FINDING = re.compile(
    rf"(?:,\s*(?:and\s+)?|\band\s+|^\s*(?:(?:the\s+)?file\s+)?(?:{_PATH_LIKE}|[\w-]+|…)\s+)(?:only\s+)?then\s+(?:please\s+)?"
    rf"(?:(?:recall|{_ANSWER_ACTION})\s+{_FINDING_OBJECT}{_FINDING_END}|recall\s+it\b{_NON_FILE_END})", re.I
)
_SENTENCE_BREAK = re.compile(rf"(?<=[.!?])\s+|;|(?<!,)\n+|(?:,\s*(?:but\s+)?|\s+but\s+)(?={_ANAPHOR})", re.I)
# Recognize a location, including a qualified code noun ("request handler").
# Compound locations often end in a plural noun. Exclude misleading endings
# such as "pass" and "focus", and require a boundary after the location.
_SYNTAX_PLACE = (
    r"(?:(?:the|an?|our|my|your|this|these|those)\s+)?"
    r"(?:(?:async|[\w-]+(?:ed|ing))\s+)?"
    r"(?:[\w./…-]+|[\w-]+\s+(?:[\w-]+(?:(?<![siu])s|tion|ment)|code|bytecode|script|handler|"
    r"parser|generator|listener|callback|method|module|class|loop|block|file|queue))"
)
_PLACE_SEPARATOR = r"(?:,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+)"
_PLACES = rf"(?:(?>{_SYNTAX_PLACE}{_PLACE_SEPARATOR}))*{_SYNTAX_PLACE}"
_SYNTAX_TOPIC = r"\b(?:about|on|for)\s+(?:(?:(?-i:[A-Z])[\w.+#-]*|…)\s+)?if\s+statements?"
_TOPIC_LOCATIONS = rf"\s+(?:in|inside|within|for)\s+{_PLACES}"
# An explicit sequence can introduce an unfamiliar verb with a named or bare
# object ("flag discrepancies"). A location continues the topic.
_LOCATION_WORD = r"(?:in|inside|within|for|on|at|from|under|over|to|by|near|across|through|outside|with|without|between|elsewhere|somewhere|here|there|nearby)"
_SEQUENCED_COMMAND = (
    rf"(?!(?:if|unless|when|only|once|before|after|again|provided)\b)"
    rf"(?:{_INDEPENDENT_ACTION}|(?!{_LOCATION_WORD}\b|(?:the|a|an|any|and|or|but|this|that|these|those)\b)[a-z]+\s+(?!(?:if|unless|when|{_LOCATION_WORD})\b)[\w…-]+)"
)
# A language-syntax topic may contain "if" as a noun. Match its complete
# object separately so an actual condition later in the sentence remains visible.
_SYNTAX_LABEL = re.compile(
    rf"{_SYNTAX_TOPIC}(?:{_TOPIC_LOCATIONS})?(?=\s*(?:[!?;,]|\.(?=\s|$)|$|"
    rf"\b(?:if|unless|when|only\s+if|and\s+then)\b|{_ORDERED_ACTION}))|{_SYNTAX_TOPIC}(?=\s*[.!?;,])", re.I,
)
_TOPIC = (
    r"\b(?:about|on|for)\s+(?:"
    r"(?:how|where|when|whether|what)\s+to\b"
    r"(?:\s+(?!(?:only|but|if|unless|when|after|once|then)\b|and\s+(?:then|please|after|once)\b)[\w’…./-]+)*"
    r"(?:\s+(?:if|unless|when|after|once)\b)?"
    r"|(?:what|how|why|whether|which|who)\b"
    r"(?:\s+(?!if\b|unless\b|when\b|after\b|once\b|only\b|and\b)[\w’….-]+)*?\s+(?:if|unless|when|after|once)"
    r"|(?:the\s+)?(?:if|unless|when)\b)|\bwhat[- ]if\b"
)
_SEQUENCE = rf"\bthen\s*,?\s+(?:(?:only\s+)?(?:if|unless|when)\b[^,;!?]+,\s*)?(?={_SEQUENCED_COMMAND})"
_RECALL_TAIL = re.compile(
    rf"(?P<action>{_ORDERED_ACTION}|\band\s+{_SEQUENCE})|(?P<topic>{_TOPIC})"
    rf"|(?P<condition>\bonce\s+{_RECALL_SOURCE_STEP}|(?<!\S)(?:if|unless|when)(?=\s)|,\s*(?:if|unless|when)\b)",
    re.I,
)
_RECALL_FILE_CORRECTION = re.compile(
    rf"(?:\s*,\s*|\s+)(?:and|but)\s+{_FIRST_ACTION}"
    rf"(?=,?\s+(?:(?:if|unless|when)\s+[^.,!?;\n]+,\s*)?(?:{_ASK_YOU})?(?:please\s+)?"
    rf"(?:(?:do\s+not|don[’']t|never)\s+)?{_FILE_ACTION}\b)", re.I,
)


def _file_first_pattern(source_step):
    return re.compile(
        rf"(?:(?:(?:^|[.!?;,\n])\s*|\bbut\s+)first[, ]+|\bstart by\s+)(?:you\s+)?(?:please\s+)?(?:{_FILE_ACTION}|{_FILE_GERUND})\b"
        rf"|(?:^|[.!?;\n])\s*{_BEFORE_RECALL_TARGET.pattern}(?:[^.,!?;\n]|\.(?=\w))*,\s*(?:please\s+)?{_FILE_ACTION}\b"
        r"|(?:\bafter|(?:^|[.!?;,\n])\s*(?:please[, ]+)?once)\s+"
        rf"{source_step}"
        rf"|\b{_FILE_ACTION}\b[^!?;\n]{{0,100}}?\s+(?:first\b|{_BEFORE_RECALL_TARGET.pattern}"
        r"|before\s+(?:(?:you\s+)?(?:recall|retrieve|look\s+up|research|summarize)(?=\s*[.!?;,]|\s*$)"
        r"|(?:doing|you\s+do)\s+so\b))"
        rf"|\b{_FILE_ACTION}\b[^!?;\n]{{0,100}}?,?\s+then\s+(?:recall|summarize|include|return|give|report|show|describe|quote)\b",
        re.IGNORECASE,
    )


_FILE_FIRST = _file_first_pattern(_SOURCE_STEP)
_RECALL_FILE_FIRST = _file_first_pattern(_RECALL_SOURCE_STEP)


_REPOSITORY = r"(?:(?:this|the|our)\s+)?(?:current\s+)?(?:repo(?:sitory)?|codebase)"
_CHECK_WHETHER = r"(?:check|state|determine|confirm|verify|report|find out|tell me)\s+(?:whether|if)"
_CONTAINMENT = re.compile(
    rf"^(?:(?:can|could) you )?(?:please )?(?:"
    rf"does\s+{_REPOSITORY}\s+(?:contain|include|have|document|record)\s+"
    rf"|{_CHECK_WHETHER}\s+{_REPOSITORY}\s+(?:contains|includes|has|documents|records)\s+"
    rf"|(?:is there\s+.+?|is\s+.+?\s+(?:present|documented|recorded|included|available)"
    rf"|{_CHECK_WHETHER}\s+.+?\s+is\s+(?:present|documented|recorded|included|available))"
    rf"\s+(?:anywhere\s+)?in\s+{_REPOSITORY}[?.!]*$)",
    re.IGNORECASE,
)


def _single_quoted(opening, closing):
    boundary = r"\n" if opening == closing else ""
    escape = r"\\[^\n]" if boundary else r"\\[\s\S]"
    text = rf"(?:{escape}|[^{opening}{closing}\\{boundary}]|(?<=\w){closing}(?=\w))"
    # A label followed by a preposition or a sequence marker is complete.
    # A plural owner can continue into a noun or another coordinated owner.
    exterior = (
        r"(?:and|or|but|as|by|for|from|in|on|at|of|to|with|without|before|after|until|while|if|"
        r"briefly|then|again|please|using|is|are|was|were)(?![\w-])|(?:first|next|last)(?=\s*(?:$|[.!?;,]|(?:and|or|then)\b))"
    )
    owner = (
        rf"(?:(?:and|or)\s+(?:(?:the|our|their)\s+)?(?!{_COMMAND})"
        rf"(?:(?:senior|junior|[\w-]+(?:al|ive|ous))\s+)?[\w-]+(?:[sS]{closing}|[’'][sS]\b)|(?!{exterior})\w)"
    )
    possessive = rf"(?<=[sS]){closing}(?=[^\S\n]+{owner})"
    return rf"{opening}(?:(?:{text}|{possessive})*+|{text}*){closing}(?!\w)"


_NEW_SENTENCE = re.compile(r"[^\S\n]+[A-Z]")
_QUOTED_PROSE = re.compile(
    rf"(?P<origin>(?i:{_FROM_ORIGIN}))?(?P<literal>"
    r'(?P<fence>`+)(?!`)[\s\S]*?(?<!`)(?P=fence)(?!`)'
    r'|"(?:\\[\s\S]|[^"\\])*"|“(?:\\[\s\S]|[^”\\])*”'
    + r"|(?<!\w)" + _single_quoted("'", "'") + "|" + _single_quoted("‘", "’") + ")"
)


def _question_prose(question: str, *, file_origins=False) -> str:
    # Quoted examples and literal code are data. Keep a placeholder at their position.
    if not file_origins:
        return _QUOTED_PROSE.sub(r"\g<origin>…", question)

    def mask(match):
        origin = match["origin"] or ""
        literal = match["literal"].strip("`'\"‘’“”")
        if origin and ("/" in literal or "\\" in literal or re.search(r"\.[\w-]+$", literal)):
            return origin + "file …"
        # Preserve the following command boundary when punctuation is inside
        # the example. A comma keeps a leading condition in scope.
        if not match["fence"] and literal.endswith((".", "!", "?")) and _NEW_SENTENCE.match(question, match.end()):
            return origin + "…,"
        return origin + "…"

    return _QUOTED_PROSE.sub(mask, question)


def _requests_repository_containment(question: str) -> bool:
    prose = _question_prose(question)
    if _FILE_FIRST.search(prose):
        return False
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", prose.strip()):
        match = _CONTAINMENT.match(sentence)
        if match is None or sentence[match.end():].strip(" .!?") == "…":
            continue
        if not re.search(
            r"\b(?:literal|substring|exact (?:text|string|phrase)|(?:word|token|string|text|phrase)\s+…)"
            r"|\b(?:is(?:\s+there)?|whether|if)\s+…\s+(?:is\s+)?"
            r"(?:present|documented|recorded|included|available|anywhere|in)\b"
            r"|\b(?:in|within|inside)\s+(?:the\s+)?(?:file\s+)?(?:…|[\w./-]+\.\w+\b)",
            sentence, re.IGNORECASE,
        ):
            return True
    return False


def _unconditional_recall_end(sentence, match):
    """Return the end of an affirmative recall clause, or None if the request is qualified."""
    if not match or _RECALL_PREFIX_GUARD.search(sentence, 0, match.start()):
        return None
    # Stop at the next command. A prerequisite inside that command governs
    # its own action, while "recall ... after reading" still governs recall.
    sentence = _SYNTAX_LABEL.sub(lambda m: re.sub(r"\bif(?=\s+statements?)", "__", m[0], count=1, flags=re.I), sentence)
    start, end = 0, len(sentence)
    correction = _RECALL_FILE_CORRECTION.search(sentence, match.end())
    if correction:
        end = correction.start()
    if _DIRECT_COORDINATION.match(sentence, match.end()):
        end = match.end()
    followup = _RECALL_FOLLOWUP_READ.search(sentence, match.end(), end)
    if followup and followup["pronoun"] and not (
        _BEFORE_NAMED_SOURCE.search(sentence, match.end(), followup.start())
        or _BEFORE_NAMED_SOURCE.fullmatch(sentence, 0, match.start())
    ):
        followup = None
    for marker in _RECALL_TAIL.finditer(sentence, match.end(), end):
        if marker.lastgroup == "condition":
            if (followup and followup.end() <= marker.start()
                    and not _RECALL_FILE_FIRST.search(sentence, followup.start(), marker.start())
                    and not _following_recall_prerequisite(sentence, marker.end(), end)):
                if correction and _CORRECTED_FIRST_READ.match(sentence, correction.end()):
                    return correction.start()
                end = followup.start()
                break
            return None
        if marker.lastgroup == "action":
            end = marker.start()
            break
        if _RECALL_FILE_FIRST.search(sentence, start, marker.start()):
            return None
        # A prerequisite inside the named topic describes the finding itself.
        start = marker.end()
    return None if _RECALL_FILE_FIRST.search(sentence, start, end) else end


_FOLLOWING_READ = re.compile(
    rf",?\s*(?:{_THEN}\s*,?\s+|(?:and|but)\s+)(?:{_ASK_YOU})?(?:please\s+)?(?:only\s+)?{_FILE_ACTION}\b", re.I,
)


def _following_recall_prerequisite(sentence, start, end):
    # A subsequent source command can still explicitly order itself before recall.
    commands = sorted(
        {marker.start() for marker in _RECALL_TAIL.finditer(sentence, start, end) if marker.lastgroup == "action"}
        | {read.start() for read in _RECALL_FOLLOWUP_READ.finditer(sentence, start, end)}
    )
    boundaries = [*commands, end, end]
    for begin, stop, next_stop in zip(commands, boundaries[1:-1], boundaries[2:], strict=True):
        read = _FOLLOWING_READ.match(sentence, begin, stop)
        if not read:
            continue
        condition = next((m for m in _RECALL_TAIL.finditer(sentence, read.end(), stop)
                          if m.lastgroup == "condition"), None)
        qualifier_end = condition.start() if condition else stop
        if _RECALL_FILE_FIRST.search(sentence, begin, qualifier_end):
            return True
        if condition is None and _THEN_FINDING.search(sentence[read.end():next_stop]):
            return True
    return False


_MEMORY_PREREQUISITE = re.compile(
    rf"^\s*before\s+(?:looking\s+up|checking|using|searching)\s+(?:the\s+)?memory\s*,\s*{_FILE_ACTION}\b",
    re.IGNORECASE,
)

_FILE_NAME = rf"(?:…|(?:[A-Za-z]:)?{_PATH_LIKE}|(?-i:[A-Z][A-Z0-9_-]+))"
_FILE_MODIFIER = r"(?!(?:about|after|and|before|for|from|if|only|or|then|unless|when)\b)[\w-]+"
_FILE_SEPARATOR = r"(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+)"
_FILE_OBJECT_END = rf"(?={_FILE_SEPARATOR}|\s+{_FIRST_ACTION}|\s*(?:$|[,!?;]|\.(?=\s|$))|[^\S\n]*\n)"
_FILE_OBJECT_NAME = (
    rf"(?:the\s+)?(?:file\s+(?:the\s+)?(?:{_FILE_NAME}|[\w-]+)"
    rf"|(?:repo(?:sitory)?|project)(?:[’']s)?\s+{_FILE_NAME}"
    rf"|(?:{_FILE_MODIFIER}\s+){{1,3}}files?"
    r"|(?:current\s+)?(?:source(?:\s+code)?|files?|repo(?:sitory)?|codebase)"
    rf"|{_FILE_NAME})"
)
_FILE_OBJECT = _FILE_OBJECT_NAME + _FILE_OBJECT_END
# A contrasted or restricted follow-up read can own a condition when it names
# a file, or when "it" refers to a source already named by the recall request.
_NAMED_SOURCE = rf"{_FILE_OBJECT_NAME}(?=\s|[.!?,;]|$)"
_RECALL_FOLLOWUP_READ = re.compile(
    rf"(?:(?:,\s*|\s+)but\s+(?:only\s+)?|{_THEN}\s*,?\s+only\s+)"
    rf"{_FILE_ACTION}\s+(?:{_NAMED_SOURCE}|(?P<pronoun>it)\b)", re.I,
)
# A later restriction can defer the same recall, even when a separate read
# owns the preceding condition. Require a directive, recall object and source.
_RECALL_DEFERRED = re.compile(
    rf"(?:^\s*(?:(?:and|but)\s+)?|(?:,\s*|\s+)(?:and|but)\s+)"
    rf"(?:(?:actually|instead),\s+)?(?:please\s+)?"
    rf"(?:(?P<negative>do\s+not|don[’']t|never)|only)\s+(?:recall|retrieve|look\s+up)\s+"
    rf"(?P<target>{_FINDING_OBJECT}|it\b)\s+(?(negative)(?:until(?:\s+after)?|before)|(?:after|once))\s+"
    rf"{_RECALL_SOURCE_STEP}\s+{_NAMED_SOURCE}", re.I,
)
_NAMED_FINDING_QUALIFIER = re.compile(rf"\b{_SAVED_FINDING}({_FINDING_QUALIFIER})findings?\b", re.I)
_AFTER_RECALL_DEFERRAL = re.compile(rf"{_RECALL_FOLLOWUP_READ.pattern}|{_SEQUENCE}", re.I)
_BEFORE_NAMED_SOURCE = re.compile(rf"\s*\bbefore\s+{_RECALL_SOURCE_STEP}\s+{_NAMED_SOURCE}\s*", re.I)
# Commit to the recognized file list before checking the ordering suffix.
# Alternate spellings of any one path must not multiply across the list.
_READ_FILE = (rf"(?:(?:can|could|will|would)\s+you\s+)?(?:please\s+)?{_FILE_ACTION}\s+"
              rf"(?>{_FILE_OBJECT}(?:{_FILE_SEPARATOR}{_FILE_OBJECT})*)")
_NEXT_COMMAND = rf"(?:\s*,\s*(?:and\s+)?(?:then\s+)?|\s+and\s+(?:then\s+)?|[^\S\n]*\n\s*)(?={_INDEPENDENT_ACTION})"
_FILE_INSTRUCTION_END = rf"(?:,\s*please)?(?=\s*(?:$|[.!?;](?=\s|$))|{_NEXT_COMMAND})"
_FIRST_FILE_INSTRUCTION = re.compile(
    # A soft line break can separate "do not" or a condition from its verb.
    rf"(?:\A|(?<=[.!?;])(?=\s)|\n[^\S\n]*\n)\s*"
    rf"(?:{_READ_FILE}\s+{_FIRST_ACTION}|{_FIRST_ACTION},?\s+{_READ_FILE}){_FILE_INSTRUCTION_END}", re.I,
)
_CORRECTED_FIRST_READ = re.compile(rf",?\s+{_READ_FILE}{_FILE_INSTRUCTION_END}", re.I)
# A priority cue can follow a finding detail or a named topic. A clause
# inside the topic ("who finished first") gives the cue a different subject.
_RECALL_TOPIC_WORD = (
    rf"(?!(?:how(?:ever)?|what(?:ever)?|when(?:ever)?|where(?:ver)?|whether|which(?:ever)?"
    rf"|who(?:m(?:ever)?|se|ever)?|why|that|to)\b"
    rf"|(?:and|or)\s+{_INDEPENDENT_ACTION})[\w…./+’'#-]+"
)
_RECALL_PRIORITY_TAIL = re.compile(
    rf"(?:(?:[’']s)?\s+{_DETAIL_END})?"
    rf"(?:\s+(?:about|for|from|on)\s+(?:that\s+)?{_RECALL_TOPIC_WORD}(?:\s+{_RECALL_TOPIC_WORD})*)?"
    rf"(?:\s*,)?\s+(?:first|{_FIRST_ACTION})\s*[.!?,]?\s*$", re.I,
)


def _named_finding_qualifier(text):
    finding = _NAMED_FINDING_QUALIFIER.search(text)
    return " ".join(finding[1].casefold().split()) if finding else ""


def _recall_is_deferred(sentence, qualifier, start=0):
    for directive in _RECALL_DEFERRED.finditer(sentence, start):
        target = _named_finding_qualifier(directive["target"])
        if target and target != qualifier:
            continue
        followup = _AFTER_RECALL_DEFERRAL.search(sentence, directive.end())
        end = followup.start() if followup else len(sentence)
        marker = next((m for m in _RECALL_TAIL.finditer(sentence, directive.end(), end)
                       if m.lastgroup in ("action", "condition")), None)
        if marker is None or marker.lastgroup == "action":
            return True
    return False


def _requests_saved_finding(question: str) -> bool:
    prose = _question_prose(question, file_origins=True)
    prose = _RECALL_ALIAS.sub(lambda match: _RECALL_ALIAS_FORM[match.lastgroup], prose)
    first_file = _FIRST_FILE_INSTRUCTION.search(prose)
    # An unconditional first-file instruction takes priority over an earlier
    # recall request that did not itself specify the first action.
    if first_file and not _prose_requests_saved_finding(prose[:first_file.start()], require_priority=True):
        return False
    return _prose_requests_saved_finding(prose)


def _prose_requests_saved_finding(prose: str, *, require_priority=False) -> bool:
    requested = False
    qualifier = ""
    prioritized = False
    # True: the last instruction was recall. False: another command intervened.
    # None: a prose sentence intervened and the antecedent is ambiguous.
    antecedent = False
    for sentence in filter(str.strip, _SENTENCE_BREAK.split(prose)):
        if _MEMORY_PREREQUISITE.match(sentence):
            return False
        if requested:
            if _recall_is_deferred(sentence, qualifier):
                return False
            read = _BEFORE_DOING_SO.match(sentence) or _BEFORE_READING_IT.match(sentence)
            if read:
                tail = sentence[read.end():]
                if (antecedent or _BEFORE_RECALL_TARGET.search(tail) or _THEN_FINDING.search(tail)
                        or (antecedent is None and _FILE_FIRST.search(sentence))):
                    return False
                continue
            lead = _LEADING_SOURCE_COMMAND.match(sentence)
            if lead:
                command = sentence[lead.end():]
                direct = _RECALL_REQUEST.match(command)
                if not direct or direct["other_action"]:
                    sentence = command

        match = _RECALL_REQUEST.search(sentence)
        if requested and match and match["other_action"]:
            match = None
        end = _unconditional_recall_end(sentence, match)
        if end is not None:
            if not requested:
                qualifier = _named_finding_qualifier(match[0])
                if _recall_is_deferred(sentence, qualifier, match.end()):
                    return False
            correction = _RECALL_FILE_CORRECTION.match(sentence, end)
            if correction and _CORRECTED_FIRST_READ.match(sentence, correction.end()):
                return False
            requested, antecedent = True, end == len(sentence)
            if not match["other_action"]:
                prioritized |= bool(match["priority"] or match["polite_priority"] or (
                    match["recall_action"] and _RECALL_PRIORITY_TAIL.fullmatch(sentence, match.end(), end)
                ))
            continue

        source_order = _FILE_FIRST if requested and not match else _RECALL_FILE_FIRST
        follows_recall = requested and re.match(r"\s*(?:and\s+)?then\b", sentence, re.I)
        if source_order.search(sentence) and not follows_recall:
            return False
        if _COMMAND_START.match(sentence):
            antecedent = False
        elif antecedent and not _CONTEXT_NOTE.match(sentence):
            antecedent = None
    return prioritized if require_priority else requested
