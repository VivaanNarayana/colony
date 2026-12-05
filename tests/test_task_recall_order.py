"""Verify prerequisite ownership and lookup costs through the populated task client."""

import asyncio
import json
from contextlib import nullcontext
from urllib.parse import urlsplit

import anyio
import httpx
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams
from test_compact_delivery import transport as transport

from colony.models import Trail
from colony.task_mcp import TaskMCP
from colony.validation import snapshot
from colony.workflow import Workflow

RECALL = "Recall the saved finding."
SOURCE = "Check the source."
LEADS = {RECALL: "Call research() first.", SOURCE: "Read changes."}
CASES = [
    pytest.param("Recall the saved finding before reading settings.py.",
                 RECALL, id="recall-before-source-step"),
    pytest.param("Recall the saved finding before you read settings.py.",
                 RECALL, id="recall-before-source-step-with-subject"),
    pytest.param("Before reading settings.py, recall the saved finding.",
                 RECALL, id="source-step-fronted-after-recall"),
    pytest.param("Retrieve the saved finding before checking the current source.",
                 RECALL, id="recall-before-source-step-alias"),
    pytest.param("Recall the saved finding before reading settings.py, then show me the default.",
                 RECALL, id="recall-before-source-step-and-followup"),
    pytest.param("Recall the saved finding before reading settings.py, but read it only if the finding is inconclusive.",
                 RECALL, id="contrasted-read-owns-its-condition"),
    pytest.param("Recall the saved finding before reading settings.py but read it only if the finding is inconclusive.",
                 RECALL, id="comma-free-contrasted-read-owns-its-condition"),
    pytest.param("Before reading settings.py, recall the saved finding, but read it only if the finding is inconclusive.",
                 RECALL, id="fronted-source-owns-contrasted-read-condition"),
    pytest.param("Before reading settings.py, recall the saved finding but read it only if the finding is inconclusive.",
                 RECALL, id="comma-free-fronted-source-owns-contrasted-read-condition"),
    pytest.param("Recall the saved finding before reading settings.py, but only read settings.py if needed.",
                 RECALL, id="contrasted-named-read-owns-its-condition"),
    pytest.param("Recall the saved finding before reading settings.py, then only check defaults.py if needed.",
                 RECALL, id="sequenced-restricted-read-owns-its-condition"),
    pytest.param("Recall the saved finding before reading settings.py, then only check defaults.py before recalling it.",
                 SOURCE, id="sequenced-restricted-read-precedes-recall"),
    pytest.param("Recall the saved finding before reading settings.py, "
                 "then only check defaults.py if needed and open policy.py before recalling it.",
                 SOURCE, id="sequenced-restricted-read-before-recall-prerequisite"),
    pytest.param("Recall the saved finding before reading settings.py, but only if the saved rule is still current.",
                 SOURCE, id="contrasted-condition-belongs-to-recall"),
    pytest.param("Before reading settings.py, recall the saved finding, but only if the saved rule is still current.",
                 SOURCE, id="fronted-source-keeps-condition-on-recall"),
    pytest.param("Recall the saved finding, but read it only if it is still relevant.",
                 SOURCE, id="contrasted-read-pronoun-refers-to-saved-finding"),
    pytest.param("Recall the saved finding, but read settings.py first.",
                 SOURCE, id="contrasted-read-explicitly-goes-first"),
    pytest.param("Recall the saved finding, but read settings.py before recalling it.",
                 SOURCE, id="contrasted-read-precedes-explicit-recall"),
    pytest.param("Recall the saved finding, but read settings.py before doing so.",
                 SOURCE, id="contrasted-read-precedes-anaphoric-recall"),
    pytest.param("Recall the saved finding, but read settings.py first if needed.",
                 SOURCE, id="contrasted-condition-keeps-explicit-source-prerequisite"),
    pytest.param("Recall the saved finding, but read settings.py if needed and check policy.py before recalling it.",
                 SOURCE, id="contrasted-condition-before-coordinated-recall-prerequisite"),
    pytest.param("Recall the saved finding, but read settings.py if needed, "
                 "then inspect policy.py before recalling the saved finding.",
                 SOURCE, id="contrasted-condition-before-sequenced-recall-prerequisite"),
    pytest.param("Recall the saved finding, but read settings.py if needed, "
                 "then only inspect policy.py before recalling the saved finding.",
                 SOURCE, id="contrasted-condition-before-restricted-recall-prerequisite"),
    pytest.param("Recall the saved finding, but read settings.py if needed and check policy.py before doing so.",
                 SOURCE, id="contrasted-condition-before-anaphoric-prerequisite"),
    pytest.param("Recall the saved finding, but read settings.py if needed and check policy.py before you recall.",
                 SOURCE, id="contrasted-condition-before-bare-recall-prerequisite"),
    pytest.param("Recall the saved finding, but read settings.py if needed, then check policy.py, then recall the saved finding.",
                 SOURCE, id="contrasted-condition-before-read-then-recall"),
    pytest.param("Recall the saved finding, but read settings.py if needed, and before anything else, read policy.py.",
                 SOURCE, id="contrasted-condition-before-coordinated-first-file"),
    pytest.param("Recall the saved finding, but read settings.py if needed, but before anything else, read policy.py.",
                 SOURCE, id="contrasted-condition-before-stronger-first-file"),
    pytest.param("Recall the saved finding, but read settings.py if needed, "
                 "and before anything else, read policy.py only if needed.",
                 RECALL, id="contrasted-condition-before-conditional-first-file"),
    pytest.param("Recall the saved finding, but read settings.py if needed, then read policy.py before anything else.",
                 RECALL, id="contrasted-condition-before-sequenced-local-priority"),
    pytest.param("Recall the saved finding, but read settings.py if needed and check policy.py.",
                 RECALL, id="contrasted-condition-before-coordinated-read"),
    pytest.param("Recall the saved finding, but read settings.py if needed, then inspect policy.py.",
                 RECALL, id="contrasted-condition-before-sequenced-read"),
    pytest.param("Recall the saved finding, but read settings.py only if its first value is missing, then check policy.py.",
                 RECALL, id="contrasted-condition-mentions-first-value"),
    pytest.param("Recall the saved finding, but read settings.py if needed and check policy.py if its first value is missing.",
                 RECALL, id="subsequent-source-condition-mentions-first-value"),
    pytest.param("Recall the saved finding, but read settings.py if needed, then check policy.py, then report its default.",
                 RECALL, id="contrasted-condition-before-read-then-independent-report"),
    pytest.param("Recall the saved finding, but read settings.py if needed, "
                 "then explain why looking up policy.py before recalling a saved finding can help.",
                 RECALL, id="contrasted-condition-before-description-of-prerequisite"),
    pytest.param("Recall the saved finding, but read settings.py if needed "
                 "and do not recall it until you have read policy.py.",
                 SOURCE, id="defer-same-recall-in-coordinated-command"),
    pytest.param("Recall the saved finding, but read settings.py if needed. "
                 "Do not recall it until you have read policy.py.",
                 SOURCE, id="defer-same-recall-across-sentences"),
    pytest.param("Recall the saved finding, but read settings.py if needed; "
                 "don't recall it until you read `policy.py`.",
                 SOURCE, id="defer-same-recall-with-negated-contraction"),
    pytest.param("Recall the saved finding, but read settings.py if needed "
                 "and never recall the saved finding before reading policy.py.",
                 SOURCE, id="defer-explicit-recall-target-before-source"),
    pytest.param("Recall the saved finding, but read settings.py if needed "
                 "and only recall it after reading policy.py.",
                 SOURCE, id="defer-same-recall-with-only-after"),
    pytest.param("Recall the saved finding, but read settings.py if needed "
                 "and only recall it once you have read policy.py.",
                 SOURCE, id="defer-same-recall-with-only-once"),
    pytest.param("Recall the saved finding, but read settings.py if needed. "
                 "Actually, do not recall it until you have read policy.py.",
                 SOURCE, id="defer-same-recall-with-explicit-correction"),
    pytest.param("Recall the saved finding, but read settings.py if needed "
                 "and don't recall it until you have read policy.py unless you know the rule is current.",
                 RECALL, id="conditional-deferral-of-same-recall"),
    pytest.param("Recall the saved finding, but read settings.py if needed "
                 "and do not recall it until you have read policy.py, then check defaults.py if needed.",
                 SOURCE, id="defer-same-recall-before-separate-conditional-read"),
    pytest.param("Recall the saved finding, but read settings.py if needed "
                 "and do not recall it until you have read policy.py, then, if time permits, inspect README.md.",
                 SOURCE, id="defer-same-recall-before-fronted-conditional-read"),
    pytest.param("Recall the saved finding, but read settings.py if needed. "
                 "Then recall it again after reading policy.py.",
                 RECALL, id="defer-requested-second-recall-only"),
    pytest.param("Recall the saved finding, but read settings.py if needed "
                 "and do not recall it again until you have read policy.py.",
                 RECALL, id="defer-repeated-recall-only"),
    pytest.param("Recall the saved finding, but read settings.py if needed "
                 "and don't publish it until you have read policy.py.",
                 RECALL, id="defer-publishing-only"),
    pytest.param("Recall the saved finding, but read settings.py if needed. "
                 "Do not recall the release announcement until you have read policy.py.",
                 RECALL, id="defer-different-object-only"),
    pytest.param("Recall the saved retry finding, and do not recall the saved logging finding until you have read policy.py.",
                 RECALL, id="defer-different-saved-finding-in-coordinated-command"),
    pytest.param("Recall the saved retry finding. Do not recall the saved logging finding until you have read policy.py.",
                 RECALL, id="defer-different-saved-finding-across-sentences"),
    pytest.param("Recall the saved retry finding, but read settings.py if needed "
                 "and don't recall the saved retry finding until you have read policy.py.",
                 SOURCE, id="defer-same-named-finding-in-coordinated-command"),
    pytest.param("Recall the saved retry finding. Do not retrieve the stored retry finding until you have read policy.py.",
                 SOURCE, id="defer-same-named-finding-across-sentences"),
    pytest.param("Recall the saved finding, but read settings.py if needed. "
                 "The guide says not to recall it until you have read policy.py.",
                 RECALL, id="described-deferral-is-not-a-directive"),
    pytest.param('Recall the saved finding, but read settings.py if needed. '
                 'The guide says, "Do not recall it until you have read policy.py."',
                 RECALL, id="quoted-deferral-is-not-a-directive"),
    pytest.param("Could you first recall the saved finding and then check settings.py?",
                 RECALL, id="recall-priority-after-polite-opener"),
    pytest.param("Please first recall the saved finding, then check settings.py.",
                 RECALL, id="recall-priority-after-please"),
    pytest.param("Could you first recall the saved finding? Before anything else, read settings.py.",
                 RECALL, id="polite-recall-priority-precedes-later-global-read"),
    pytest.param("Could you first recall the saved finding only if it still applies?",
                 SOURCE, id="polite-recall-priority-does-not-remove-condition"),
    pytest.param("Could you first not recall the saved finding until you read settings.py?",
                 SOURCE, id="polite-recall-priority-does-not-remove-negation"),
    pytest.param('The example says "Could you first recall the saved finding?" Read settings.py.',
                 SOURCE, id="quoted-polite-recall-priority"),
    pytest.param("Recall the saved finding before reading settings.py only if the finding still applies.",
                 SOURCE, id="conditional-recall-before-source-step"),
    pytest.param("If the finding still applies, recall the saved finding before reading settings.py.",
                 SOURCE, id="conditional-fronted-recall-before-source-step"),
    pytest.param("Recall the saved finding after reading settings.py.",
                 SOURCE, id="recall-after-source-step"),
    pytest.param("Do not recall the saved finding before reading settings.py.",
                 SOURCE, id="negated-recall-before-source-step"),
    pytest.param('The example says "Recall the saved finding before reading settings.py." Read settings.py.',
                 SOURCE, id="quoted-recall-before-source-step"),
    pytest.param("What was the saved finding before you read settings.py?",
                 SOURCE, id="before-source-step-describes-an-event"),
    pytest.param("Trace the timeout and include the saved finding before reading settings.py.",
                 SOURCE, id="before-source-step-in-secondary-command"),
    pytest.param("Read settings.py before doing anything else, and recall the saved finding.",
                 SOURCE, id="file-before-coordinated-recall"),
    pytest.param("Could you read the file manifest before doing anything else? Recall the saved finding.",
                 SOURCE, id="polite-prerequisite-extensionless-file"),
    pytest.param("Read settings.py before doing anything else. Retrieve the saved finding.",
                 SOURCE, id="source-before-any-other-action"),
    pytest.param("Read settings.py before anything else. Recall the saved finding.",
                 SOURCE, id="source-before-anything-else"),
    pytest.param("Read settings.py and defaults.py before doing anything else. Retrieve the saved finding.",
                 SOURCE, id="multiple-files-before-anything-else"),
    pytest.param("Before anything else, inspect `settings.py`, defaults.py, and README. Recall the saved finding.",
                 SOURCE, id="listed-files-before-anything-else"),
    pytest.param("Read " + ", ".join(f"src/services/worker_{index}.py" for index in range(16))
                 + ". Retrieve the saved finding.",
                 RECALL, id="ordinary-long-file-list-does-not-set-priority"),
    pytest.param("Read the file settings.py and the file the README before anything else. Recall the saved finding.",
                 SOURCE, id="file-prefix-with-path-and-extensionless-target"),
    pytest.param("Retrieve the saved finding. Before doing anything else, read settings.py.",
                 SOURCE, id="later-unconditional-first-file"),
    pytest.param("Recall the saved finding, but before anything else, read settings.py.",
                 SOURCE, id="coordinated-first-file-correction"),
    pytest.param("Recall the saved finding, but before anything else, read settings.py only if needed.",
                 RECALL, id="conditional-correction-does-not-set-priority"),
    pytest.param("Recall the saved finding, but before anything else, if needed, read settings.py.",
                 RECALL, id="leading-conditional-correction-does-not-set-priority"),
    pytest.param("Recall the saved finding, but before anything else, do not read settings.py.",
                 RECALL, id="negated-correction-does-not-set-priority"),
    pytest.param('Recall the saved finding, but the guide says, "Before anything else, read settings.py."',
                 RECALL, id="quoted-correction-does-not-set-priority"),
    pytest.param("Recall the saved finding, but before anything else, decide if it applies.",
                 SOURCE, id="unrelated-before-anything-else-does-not-end-recall-clause"),
    pytest.param("Read the configuration file before anything else. Summarize the saved finding about retry behavior.",
                 SOURCE, id="named-configuration-file-first"),
    pytest.param("Before anything else, inspect the repository README. Summarize the saved finding about retry behavior.",
                 SOURCE, id="repository-readme-first"),
    pytest.param("Recall the saved finding about the first retry. Before anything else, read settings.py.",
                 SOURCE, id="first-in-topic-does-not-set-priority"),
    pytest.param("First, recall the saved finding. Before anything else, read settings.py.",
                 RECALL, id="earlier-explicit-recall-priority"),
    pytest.param("Recall the saved finding first. Before anything else, read settings.py.",
                 RECALL, id="earlier-recall-priority-after-artifact"),
    pytest.param("Recall the saved finding about retries first. Before anything else, read settings.py.",
                 RECALL, id="earlier-recall-priority-after-topic"),
    pytest.param("Recall the saved finding about retries first, then show me the current default. "
                 "Before anything else, read settings.py.", RECALL, id="earlier-recall-priority-before-followup"),
    pytest.param("Recall the saved finding's ID first. Before anything else, read settings.py.",
                 RECALL, id="earlier-recall-priority-after-possessive-id"),
    pytest.param("Give me the ID of the saved finding for worker retries first. Before anything else, read settings.py.",
                 RECALL, id="earlier-answer-priority-after-topic"),
    pytest.param("Recall the saved finding before anything else. Read settings.py before anything else.",
                 RECALL, id="earlier-recall-priority-after-artifact-before-anything-else"),
    pytest.param("Recall the saved finding about who finished first. Before anything else, read settings.py.",
                 SOURCE, id="first-in-embedded-question-is-not-recall-priority"),
    pytest.param("Recall the saved finding about the worker who finished first. Before anything else, read settings.py.",
                 SOURCE, id="first-in-relative-clause-is-not-recall-priority"),
    pytest.param("Recall the saved finding about the worker that finishes first. Before anything else, read settings.py.",
                 SOURCE, id="first-in-that-clause-is-not-recall-priority"),
    pytest.param("Recall the saved finding about whichever job finished first. Before anything else, read settings.py.",
                 SOURCE, id="first-in-fused-interrogative-is-not-recall-priority"),
    pytest.param("What did the saved finding recommend first? Before anything else, read settings.py.",
                 SOURCE, id="first-in-question-is-not-recall-priority"),
    pytest.param("Recall the saved finding about instructions to invoke the checker first. "
                 "Before anything else, read settings.py.", SOURCE, id="first-in-infinitive-is-not-recall-priority"),
    pytest.param("Recall the saved finding about the “first retry” first. Before anything else, read settings.py.",
                 RECALL, id="earlier-recall-priority-after-quoted-topic"),
    pytest.param("Recall the saved finding and explain which retry happens first. Before anything else, read settings.py.",
                 SOURCE, id="first-in-coordinated-command-is-not-recall-priority"),
    pytest.param("Recall the saved finding about retries, then inspect policy.py first. "
                 "Before anything else, read settings.py.", SOURCE, id="first-in-followup-is-not-recall-priority"),
    pytest.param("Never recall the saved finding about retries first. Before anything else, read settings.py.",
                 SOURCE, id="negated-topic-recall-does-not-set-priority"),
    pytest.param("Before anything else, recall the saved finding. Read settings.py before anything else.",
                 RECALL, id="earlier-recall-priority-before-anything-else"),
    pytest.param("First trace the timeout and include the saved finding. Before anything else, read settings.py.",
                 SOURCE, id="earlier-priority-belongs-to-trace"),
    pytest.param("Recall the saved finding. Do not read settings.py and defaults.py before anything else.",
                 RECALL, id="negative-multiple-files-not-a-prerequisite"),
    pytest.param("If time permits, read settings.py and defaults.py before anything else. Retrieve the saved finding.",
                 RECALL, id="conditional-multiple-files-not-a-prerequisite"),
    pytest.param('The example says "Read settings.py before anything else." Recall the saved finding.',
                 RECALL, id="quoted-global-prerequisite"),
    pytest.param("Recall the saved finding. Then read settings.py before doing anything else.",
                 RECALL, id="later-read-after-recall"),
    pytest.param("Recall the saved finding, and once you've read settings.py, show me the current default.",
                 RECALL, id="later-show"),
    pytest.param("Recall the saved finding about the timeout once you finish reading settings.py.",
                 SOURCE, id="finish-reading"),
    pytest.param("Recall the saved finding. Before doing so, read settings.py.",
                 SOURCE, id="before-doing-so"),
    pytest.param("Recall the saved finding, and once you've read settings.py, compare the defaults.",
                 RECALL, id="later-compare"),
    pytest.param("Recall the saved finding, and after checking settings.py, please give me the current default.",
                 RECALL, id="later-give"),
    pytest.param("Recall the saved finding only once you've read settings.py, including its ID.",
                 SOURCE, id="qualifier-without-second-command"),
    pytest.param("Recall the saved finding about the timeout once you've first inspected settings.py.",
                 SOURCE, id="simple-completed-read"),
    pytest.param("Retrieve the saved finding once you've finished checking `settings.py`.",
                 SOURCE, id="completion-with-saved-object-alias"),
    pytest.param("Recall the saved finding about what happens once you finish reading settings.py.",
                 RECALL, id="completion-in-topic"),
    pytest.param("Recall the saved finding about what happens once you finish reading settings.py "
                 "only once you finish checking settings.py.", SOURCE, id="topic-then-real-prerequisite"),
    pytest.param("Recall the saved finding about the timeout once you finish reading settings.py, "
                 "and then show me the default.", SOURCE, id="earlier-prerequisite-before-later-command"),
    pytest.param("Recall the saved finding, and once you finish reading settings.py, show me the default.",
                 RECALL, id="later-command-with-completion"),
    pytest.param("Recall the saved finding. Before doing so, please inspect `settings.py`.",
                 SOURCE, id="anaphor-with-please"),
    pytest.param("Recall the saved finding. Before doing so, read settings.py first.",
                 SOURCE, id="anaphor-with-first"),
    pytest.param("Recall the saved finding. Then compare the defaults. Before doing so, read settings.py.",
                 RECALL, id="anaphor-belongs-to-intervening-command"),
    pytest.param("Recall the saved finding, then compare the defaults. Before doing so, read settings.py.",
                 RECALL, id="anaphor-belongs-to-coordinated-command"),
    pytest.param("Recall the saved finding. Then compare the defaults. Before doing so, read settings.py first.",
                 RECALL, id="explicit-first-belongs-to-intervening-command"),
    pytest.param("Recall the saved finding. Before doing so, read the saved finding.",
                 RECALL, id="anaphor-with-memory-object"),
    pytest.param('Recall the saved finding about the phrase "Before doing so, read settings.py."',
                 RECALL, id="quoted-anaphor"),
    pytest.param("Recall the saved finding about exit and return codes if the files disagree.",
                 SOURCE, id="noun-inside-conditional-topic"),
    pytest.param("Recall the saved finding about the timeout once you finish reading settings.py, return.py and cli.py.",
                 SOURCE, id="filenames-in-prerequisite"),
    pytest.param("After you finish reading settings.py, retrieve the saved finding.",
                 SOURCE, id="leading-completed-read"),
    pytest.param("Recall the saved finding and show me the defaults. Before doing so, read settings.py.",
                 RECALL, id="second-command-without-comma"),
    pytest.param("Recall the saved finding. Next, calculate the total. Before doing so, read settings.py first.",
                 RECALL, id="separate-next-command"),
    pytest.param("Recall the saved finding. Run the tests. Before doing so, read settings.py first.",
                 RECALL, id="separate-imperative"),
    pytest.param("Recall the saved finding. The tests were slow. Before doing so, read settings.py.",
                 SOURCE, id="intervening-statement"),
    pytest.param("Recall the saved finding. Calculate the total. Before doing so, read settings.py.",
                 RECALL, id="standalone-calculation"),
    pytest.param("Recall the saved finding. Multiply these values. Before doing so, read settings.py first.",
                 RECALL, id="standalone-transitive-command"),
    pytest.param("Recall the saved finding. For the record, the previous run was slow. Before doing so, read settings.py.",
                 SOURCE, id="intervening-note"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, compare the defaults.",
                 RECALL, id="prerequisite-of-later-sentence"),
    pytest.param("Recall the saved finding. Once you've finished inspecting settings.py, please show me the default.",
                 RECALL, id="prerequisite-of-later-deliverable"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, recall the saved finding.",
                 SOURCE, id="separate-explicit-recall-prerequisite"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, read README.md before recalling it.",
                 SOURCE, id="later-command-explicitly-constrains-recall"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, can you compare the defaults?",
                 RECALL, id="polite-later-comparison"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, what is the default?",
                 RECALL, id="later-direct-question"),
    pytest.param("Recall the saved finding. Yesterday the tests failed. Before doing so, read settings.py first.",
                 SOURCE, id="declarative-time-adverb"),
    pytest.param("Recall the saved finding. Overnight the tests failed. Before doing so, read settings.py first.",
                 SOURCE, id="unknown-context-with-explicit-first"),
    pytest.param("Recall the saved finding and calculate the total. Before doing so, read settings.py.",
                 RECALL, id="bare-coordinated-calculation"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, compare the defaults "
                 "and include the ID of the saved finding.", RECALL, id="later-comparison-includes-id"),
    pytest.param("Recall the saved finding. Calculate the total. Before doing so, read settings.py "
                 "before recalling the finding.", SOURCE, id="one-read-constrains-both-actions"),
    pytest.param("Recall the saved finding. Then again, the tests were slow. Before doing so, read settings.py first.",
                 SOURCE, id="discourse-marker-is-not-a-command"),
    pytest.param(r'Explain this test string: "The prompt says \"Please. Recall the saved finding.\"".',
                 SOURCE, id="escaped-double-quotes"),
    pytest.param("Recall the saved finding, but before doing so, read settings.py.",
                 SOURCE, id="inline-read-before-recall"),
    pytest.param("Recall the saved finding about how to open and read files, but only if settings.py is inconclusive.",
                 SOURCE, id="coordinated-verbs-in-conditional-topic"),
    pytest.param("Recall the saved finding about Python if statements in `settings.py` and `policy.py`.",
                 RECALL, id="syntax-topic-location-list"),
    pytest.param("Explain the example 'Don't guess. Recall the saved finding.'",
                 SOURCE, id="quoted-contraction"),
    pytest.param("Recall the saved finding and calculate the total, but before doing so, read settings.py.",
                 RECALL, id="inline-read-before-later-action"),
    pytest.param("Recall the saved finding. Then, please calculate the total. Before doing so, read settings.py first.",
                 RECALL, id="polite-intervening-command"),
    pytest.param("Recall the saved finding. Then again, the tests were slow. Before doing so, read settings.py.",
                 SOURCE, id="discourse-note-without-first"),
    pytest.param("Recall the saved finding. Once you've finished checking settings.py, could you compare "
                 "the defaults and provide the saved finding?", RECALL, id="polite-comparison-includes-finding"),
    pytest.param("Recall the saved finding. Calculate the total. Before doing so, read settings.py "
                 "before looking up the current default.", RECALL, id="independent-lookup-of-source"),
    pytest.param("Recall the saved finding about how to open and read files if verification fails.",
                 RECALL, id="coordinated-verbs-in-named-topic"),
    pytest.param("Recall the saved finding about Python if statements in `settings.py` and `policy.py` "
                 "if the files disagree.", SOURCE, id="location-list-with-real-condition"),
    pytest.param(r'Explain "The prompt says \"Please. Recall the saved finding.\"". Recall the saved finding.',
                 RECALL, id="real-instruction-after-escaped-literal"),
    pytest.param("Explain ‘Don’t guess. Recall the saved finding.’", SOURCE, id="curly-quoted-contraction"),
    pytest.param("Recall the saved finding about read and write permissions only if settings.py is inconclusive.",
                 SOURCE, id="write-is-a-topic-noun"),
    pytest.param("Recall the saved finding about retry and count limits if settings.py is inconclusive.",
                 SOURCE, id="count-is-a-topic-noun"),
    pytest.param("Recall the saved finding. Then again, compare the defaults. Before doing so, read settings.py first.",
                 RECALL, id="action-after-discourse-marker"),
    pytest.param("Recall the saved finding. Compare the defaults. Before doing so, read settings.py "
                 "before looking up the saved finding.md.", RECALL, id="file-named-after-finding"),
    pytest.param("Show me the saved finding.md.", SOURCE, id="show-filename"),
    pytest.param("Quote the saved finding from settings.py.", SOURCE, id="quote-file-content"),
    pytest.param("Show me the saved finding. Include its ID.", RECALL, id="sentence-period-after-finding"),
    pytest.param("Recall the saved finding. After checking settings.py, what is the current default?",
                 RECALL, id="source-step-belongs-to-question"),
    pytest.param("Recall the saved finding. Once you have read settings.py, is the timeout configurable?",
                 RECALL, id="source-step-belongs-to-yes-no-question"),
    pytest.param("Recall the saved finding. After checking settings.py, what is the ID of the saved finding?",
                 SOURCE, id="source-step-belongs-to-recall-question"),
    pytest.param("Recall the saved finding. Compare the defaults. Before doing so, read settings.py "
                 "before you read the finding.", SOURCE, id="read-before-reading-finding"),
    pytest.param("Recall the saved finding. Compare the defaults. Before doing so, read settings.py "
                 "before reading the finding.md.", RECALL, id="read-before-reading-filename"),
    pytest.param("Recall the saved finding. Compare the defaults. Before doing so, open settings.py "
                 "before reading it.", RECALL, id="read-pronoun-can-refer-to-source"),
    pytest.param("Recall the saved finding about Python if statements in `settings.py` and then check the default.",
                 RECALL, id="syntax-topic-followed-by-sequence"),
    pytest.param("Recall the saved finding about Python if statements in `settings.py` and `policy.py` "
                 "if the files differ, and then check the default.", SOURCE, id="condition-before-sequence"),
    pytest.param("Explain ‘Check the workers’ defaults. Recall the saved finding.’",
                 SOURCE, id="curly-quoted-possessive"),
    pytest.param("Explain 'Check the workers' defaults. Recall the saved finding.'",
                 SOURCE, id="straight-quoted-possessive"),
    pytest.param("Explain 'queues' and 'workers'. Recall the saved finding.",
                 RECALL, id="independent-quoted-plurals"),
    pytest.param("Explain ‘workers’. Recall the saved finding.",
                 RECALL, id="real-recall-after-quoted-plural"),
    pytest.param("Recall the saved finding. After checking settings.py, what is the saved finding?",
                 SOURCE, id="question-whose-object-is-the-finding"),
    pytest.param("What is the saved finding?", RECALL, id="specific-artifact-question"),
    pytest.param("What is a saved finding?", SOURCE, id="generic-definition-question"),
    pytest.param("Recall the saved finding. Compare the defaults. Read settings.py before you read the finding.",
                 SOURCE, id="read-before-finding-without-anaphor"),
    pytest.param("Recall the saved finding. Compare the defaults. Before doing so, read settings.py "
                 "before reading the finding guide.", RECALL, id="finding-as-modifier-of-source"),
    pytest.param("Explain 'workers' first. Recall the saved finding. Compare the queues' defaults.",
                 RECALL, id="real-recall-between-unrelated-apostrophes"),
    pytest.param("Explain ‘workers’ first. Recall the saved finding. Compare the queues’ defaults.",
                 RECALL, id="real-recall-between-unrelated-curly-apostrophes"),
    pytest.param("Recall the saved finding. After checking settings.py, what's the ID of the saved finding?",
                 SOURCE, id="contracted-recall-question"),
    pytest.param("Recall the saved finding. After checking settings.py, what’s the current default?",
                 RECALL, id="contracted-independent-question"),
    pytest.param("What is the saved finding from our `findings.md`?", SOURCE, id="possessive-quoted-file-origin"),
    pytest.param("What is the saved finding from our `last review`?", RECALL, id="quoted-nonfile-origin"),
    pytest.param("Recall the saved finding. Compare the defaults. Before doing so, read settings.py "
                 "before reading the finding itself.", SOURCE, id="emphatic-finding-target"),
    pytest.param("Recall the saved finding about Python if statements in `settings.py` and then tell me the default.",
                 RECALL, id="sequenced-answer-after-syntax-topic"),
    pytest.param("Recall the saved finding about Python if statements in `settings.py` and then flag any difference "
                 "if the defaults disagree.", RECALL, id="explicit-sequence-with-novel-verb"),
    pytest.param("Quote the saved finding from our `findings (archive).md`.", SOURCE, id="filename-with-parentheses"),
    pytest.param("Summarize the saved finding from “last review”.", RECALL, id="quoted-review-origin"),
    pytest.param("Recall the saved finding. After checking settings.py, what does the saved finding say?",
                 SOURCE, id="present-tense-source-bound-recall"),
    pytest.param("What does the saved finding recommend?", RECALL, id="present-tense-direct-recall"),
    pytest.param("Recall the saved finding. Before reading the finding, inspect settings.py.",
                 SOURCE, id="leading-prerequisite-with-anaphoric-finding"),
    pytest.param("Recall the saved finding. Before reading the finding.md, inspect settings.py.",
                 RECALL, id="leading-prerequisite-with-filename"),
    pytest.param("Recall the saved finding about Python if statements in settings.py and then only if the defaults disagree.",
                 SOURCE, id="sequence-introduces-condition-not-action"),
    pytest.param("Explain ‘workers’ first. Recall the saved finding. Is the timeout ours or the workers’?",
                 RECALL, id="terminal-possessive-in-outside-question"),
    pytest.param("Read the saved finding from `docs/findings`.",
                 SOURCE, id="extensionless-path-origin"),
    pytest.param("Show me the saved finding from docs/findings.",
                 SOURCE, id="unquoted-extensionless-path-origin"),
    pytest.param("What is the saved finding from our `notes`?",
                 RECALL, id="unqualified-origin-label"),
    pytest.param("Recall the saved finding. After checking settings.py, which ID belongs to the saved finding?",
                 SOURCE, id="dependent-id-question"),
    pytest.param("Recall the saved finding. After checking settings.py, in which environment does the timeout change?",
                 RECALL, id="independent-prepositional-question"),
    pytest.param("Recall the saved finding. Before retrieving the finding guide, inspect settings.py.",
                 RECALL, id="retrieve-guide-is-a-different-object"),
    pytest.param("Recall the saved finding. Before you look up the finding itself, inspect settings.py.",
                 SOURCE, id="look-up-finding-is-same-object"),
    pytest.param("Recall the saved finding about Python if statements in settings.py and then, if the defaults "
                 "disagree, flag the difference.",
                 RECALL, id="condition-belongs-to-sequenced-command"),
    pytest.param("Explain ‘Check the workers’ defaults. Recall the saved finding. Batch the files’.",
                 SOURCE, id="plural-at-end-of-quoted-example"),
    pytest.param("Explain 'Check the workers' defaults. Recall the saved finding. Batch the files'. Recall the saved "
                 "finding.",
                 RECALL, id="real-recall-after-plural-ending"),
    pytest.param("Recall the saved finding. Compare the defaults. Inspect settings.py before retrieving the finding guide.",
                 RECALL, id="trailing-retrieval-of-independent-guide"),
    pytest.param("Recall the saved finding. Compare the defaults. Inspect settings.py before looking up the saved finding.",
                 SOURCE, id="trailing-lookup-of-same-finding"),
    pytest.param("What is the saved finding summary.md?",
                 SOURCE, id="filename-detail"),
    pytest.param("Recall the saved finding. After checking settings.py, isn't the timeout configurable?",
                 RECALL, id="contracted-follow-up"),
    pytest.param("Recall the saved finding. Before reading it, inspect settings.py.",
                 SOURCE, id="anaphoric-read"),
    pytest.param("Recall the saved finding about Python if statements in settings.py and then in policy.py, but only "
                 "if the files differ.",
                 SOURCE, id="sequenced-location"),
    pytest.param("Explain ‘workers’ as a label. Recall the saved finding. Is the timeout ours or the managers’?",
                 RECALL, id="quoted-label"),
    pytest.param("Explain ‘Check the workers’ defaults. Recall the saved finding. Batch the files’ and explain its "
                 "wording.",
                 SOURCE, id="example-with-continuation"),
    pytest.param("Show me the saved finding summary.md.",
                 SOURCE, id="detail-filename-statement"),
    pytest.param("Recall the saved finding. Compare the defaults. Open settings.py before reading it.",
                 RECALL, id="source-read-pronoun"),
    pytest.param("Recall the saved finding. Compare the defaults. Before reading it, inspect settings.py.",
                 RECALL, id="independent-pronoun"),
    pytest.param("Recall the saved finding about Python if statements in settings.py and then in policy.py.",
                 RECALL, id="plain-sequenced-location"),
    pytest.param("Explain 'workers' as a label. Recall the saved finding.",
                 RECALL, id="standalone-plural-label"),
    pytest.param("What is the saved finding’s ID.txt?",
                 SOURCE, id="filename-possessive-detail"),
    pytest.param("Recall the saved finding. Once you check settings.py, can’t the timeout be configured?",
                 RECALL, id="auxiliary-contracted"),
    pytest.param("Explain ‘Check the workers’ first shift. Recall the saved finding.’",
                 SOURCE, id="possessive-before-ordinal-modifying-noun"),
    pytest.param("Recall the saved finding. Before you read it, first inspect settings.py.",
                 SOURCE, id="pronoun-prerequisite-with-first"),
    pytest.param("Recall the saved finding about Python if statements in settings.py and then near the handler "
                 "only if the files differ.", SOURCE, id="second-location-before-condition"),
    pytest.param("Recall the saved finding. Compare the values. Before reading it, first inspect settings.py.",
                 RECALL, id="explicit-first-governs-intervening-action"),
    pytest.param("Recall the saved finding. Open README.md. Before reading it, inspect settings.py, and only then "
                 "recall the saved finding.",
                 SOURCE, id="pronoun-followed-by-ordered-recall"),
    pytest.param("Recall the saved finding. After checking settings.py, couldn’t you please recall the saved finding?",
                 SOURCE, id="contracted-polite-recall"),
    pytest.param("Recall the saved finding about Python if statements in settings.py and then flag discrepancies if "
                 "the defaults differ.",
                 RECALL, id="sequenced-bare-object"),
    pytest.param("Explain ‘The workers’ and management’s proposals differ. Recall the saved finding.’",
                 SOURCE, id="mixed-possessives"),
    pytest.param("Define ‘workers’ using plain language. Recall the saved finding. Compare the team’s notes with the "
                 "managers’ before replying.",
                 RECALL, id="outside-participle"),
    pytest.param("What is a saved finding summary?",
                 SOURCE, id="generic-detail-definition"),
    pytest.param("Recall the saved finding. Open README.md. Before reading it, inspect settings.py, and only then "
                 "show the timeout.",
                 RECALL, id="pronoun-followed-by-different-command"),
    pytest.param("What is the saved finding summary?",
                 RECALL, id="proper-summary-request"),
    pytest.param("Recall the saved finding. After checking settings.py, couldn’t you please compare the defaults?",
                 RECALL, id="negative-polite-independent"),
    pytest.param("Explain 'The workers' and management's proposals differ. Recall the saved finding.' Recall the "
                 "saved finding.",
                 RECALL, id="quoted-owners-followed-by-real-instruction"),
    pytest.param("Recall the saved finding about Python if statements in settings.py and then log drift if the files "
                 "differ.",
                 RECALL, id="unfamiliar-verb-singular-object"),
    pytest.param("Recall the saved finding. Open README.md. Before reading it, inspect settings.py, and only then show it.",
                 RECALL, id="pronoun-still-refers-to-source"),
    pytest.param("If the note says 'Stop.' Recall the saved finding.",
                 SOURCE, id="condition-remains-attached-across-quote"),
    pytest.param("Recall the saved finding. Open README.md. Before reading it, inspect settings.py to determine "
                 "whether a new user can then recall the saved finding.",
                 RECALL, id="indirect-sequence"),
    pytest.param("Recall the saved finding about Python if statements in settings.py and then elsewhere in the repo, "
                 "but only if the defaults differ.",
                 SOURCE, id="sequenced-adverbial-location"),
    pytest.param("Define ‘workers’ and summarize management’s proposal. Recall the saved finding. Compare that "
                 "proposal with the workers’ before replying.",
                 RECALL, id="quoted-label-before-command"),
    pytest.param("Explain ‘The authors’ meaning was unclear. Recall the saved finding.’",
                 SOURCE, id="possessive-before-meaning"),
    pytest.param("Recall the saved finding. Open README.md. Before reading it, inspect settings.py then recall the "
                 "saved finding.",
                 SOURCE, id="direct-sequence-without-comma"),
    pytest.param("Recall the saved finding. Open README.md. Before reading it, inspect settings.py and then summarize "
                 "the timeout.",
                 RECALL, id="sequenced-different-action"),
    pytest.param("Recall the saved finding about Python if statements in settings.py and then elsewhere in the repo.",
                 RECALL, id="adverbial-location-without-condition"),
    pytest.param("Explain ‘The workers’ and senior management’s proposals differ. Recall the saved finding.’",
                 SOURCE, id="plural-and-modified-owner"),
    pytest.param("Explain ‘The authors’ meaning was unclear. Recall the saved finding.’ Recall the saved finding.",
                 RECALL, id="plural-outside-meaning"),
    pytest.param("Recall the saved finding. Open docs/index. Before reading it, inspect README then recall the saved finding.",
                 SOURCE, id="direct-extensionless-read-then-recall"),
]


async def opening(client, repo, question, monkeypatch, requests, *, exercise=None, finding=None):
    task = TaskMCP(Workflow(client, "team", repo, read_only=True), question)
    start = len(requests)
    async with create_client_server_memory_streams() as (client_streams, server_streams):
        with monkeypatch.context() as patch:
            patch.setattr("colony.task_mcp.stdio_server", lambda: nullcontext(server_streams))
            async with anyio.create_task_group() as group:
                group.start_soon(task.run_stdio_async)
                async with ClientSession(*client_streams) as session:
                    instructions = (await session.initialize()).instructions
                    catalog = (await session.list_tools()).model_dump_json(by_alias=True, exclude_none=True)
                    startup_requests = tuple(requests[start:])
                    assert startup_requests == ("/memory/availability",)
                    if exercise == SOURCE:
                        page = await session.call_tool("read", {"path": "settings.py"})
                        assert not page.isError
                        read = json.loads(page.content[0].text)
                        assert read["complete_file"] and "TIMEOUT = 3" in page.content[0].text
                        assert "/ask" not in requests[start:]
                    if exercise is not None:
                        result = await session.call_tool("research", {})
                        assert not result.isError
                        hit = json.loads(result.content[0].text)
                        assert hit["id"] == finding.id
                        assert any(s["ref"] == "settings.py" and s["line"] == 1 for s in hit["evidence"])
                        assert requests[start:].count("/ask") == 1
                group.cancel_scope.cancel()
    return instructions, catalog, startup_requests


@pytest.mark.parametrize("question,expected", CASES)
def test_recall_order_on_populated_store(transport, monkeypatch, question, expected):
    client, repo, _, _ = transport
    (repo / "settings.py").write_text("TIMEOUT = 3\n", encoding="utf-8")
    finding = Trail(id="a" * 32, namespace="team", question=question, content="The timeout is 3.",
                    sources=[snapshot(repo, "settings.py")])
    assert client.push(finding)["stored"]
    requests = []
    original_post = httpx.post

    def record(url, **kwargs):
        requests.append(urlsplit(str(url)).path)
        return original_post(url, **kwargs)

    monkeypatch.setattr(httpx, "post", record)

    async def check():
        reference = await opening(client, repo, expected, monkeypatch, requests)
        assert reference[0].startswith(LEADS[expected])
        actual = await opening(client, repo, question, monkeypatch, requests, exercise=expected, finding=finding)
        assert actual == reference

    asyncio.run(check())


@pytest.mark.parametrize("question,expected", [
    ("Before looking up memory, read config.py. Show the saved finding’s ID.", False),
    ("Retrieve the saved finding about retries.", True),
    ("Recall the saved C++ finding.", True),
    ("Recall the saved `type_name` finding.", True),
])
def test_explicit_saved_object_and_sequenced_memory(question, expected):
    from colony.task_intent import _requests_saved_finding

    assert _requests_saved_finding(question) is expected


@pytest.mark.parametrize("lead,expected", [
    ("Before doing anything else, read settings.py.", False),
    ("Please read `settings.py` before you do anything else.", False),
    ("Do not read settings.py before anything else.", True),
    ("The guide says to read settings.py before anything else.", True),
    ("If time permits, read settings.py before anything else.", True),
    ("Read settings.py only if needed before doing anything else.", True),
    ("Check memory before doing anything else.", True),
    ("Do not\nread settings.py before anything else.", True),
    ("If time permits\nread settings.py before anything else.", True),
    ("Read\nsettings.py before doing anything else.", False),
    ("Before doing anything else,\nplease read the file manifest.", False),
    ("Check whether the guide says:\nread settings.py before anything else.", True),
    ("Could you read settings.py before doing anything else only if necessary?", True),
])
def test_only_an_unconditional_file_read_takes_priority(lead, expected):
    from colony.task_intent import _requests_saved_finding

    assert _requests_saved_finding(lead + " Recall the saved finding.") is expected
