"""Shared chat weights, author votes, and stable chat candidate IDs."""

import hashlib
import re


# High-value "funny" signals: laughter emotes & words across supported languages
# (EN, DE, ES, FR, PL, RU, UK).
# \b and repeat minimums matter: single 'ja' is German for 'yes', 'ah' is generic.
# Repeats like (?:ja){2,} or (?:ha){2,} correctly match laughter without false positives.
_LAUGH_PATTERN = re.compile(
    r'\b(?:'
    # Global / Twitch emotes
    r'kekw+|omegalul|lulw?|kekl|lmf?ao+|rofl|rotfl|icant|pepelaugh|4head|xd+|xdd+'
    # Latin laughter (EN/DE/FR/ES/PL)
    r'|(?:ha){2,}\w*|(?:ah){2,}\w*|(?:ja){2,}\w*|(?:je){2,}\w*|(?:he){2,}\w*'
    # French
    r'|mdr+|ptdr+|xptdr+'
    # Polish
    r'|beka|smieszne'
    # Cyrillic laughter (RU/UK)
    r'|(?:ах){2,}\w*|(?:ха){2,}\w*|(?:гх){2,}\w*'
    r'|ор+у|пха+ха*|ржу|ржак\w*|уга+р\w*|кек\w*|ло+л+|жиза|смешн\w*|смішн\w*'
    r')\b',
    re.IGNORECASE,
)
_LAUGH_EMOJI = ('😂', '🤣', '💀', '☠', '😹', '😭')

# Lower-value "hype / surprise" signals across languages.
_HYPE_PATTERN = re.compile(
    r'\b(?:'
    # EN / Global
    r'pog+(?:ers|u)?|omg+|wtf+|wth+|letsgo+|sheesh+|holy\s+shit'
    # ES
    r'|ostia+|madre\s+mia|increible|lpm'
    # FR
    r'|ouah+|dingue|incroyable'
    # DE
    r'|krass+|wahnsinn|heftig|alter'
    # PL
    r'|masakra|kozak|niezle'
    # RU / UK
    r'|о[гб]о+|ниче[сг]е\w*|нічого\s+собі|ва+у|вот\s+это|капець|капєц|пздц'
    r')\b',
    re.IGNORECASE,
)


def message_weight(text, reaction_weight=4):
    """Graded weight for one chat message from its laughter/emote intensity.

    Plain message -> 1.0. The more (and the funnier) the reactions, the closer
    to (1 + reaction_weight). Laughter counts double vs generic hype, and the
    score saturates so a single spam message can't dominate a window.
    """
    if not text:
        return 1.0
    laugh_hits = len(_LAUGH_PATTERN.findall(text))
    laugh_hits += sum(text.count(e) for e in _LAUGH_EMOJI)
    hype_hits = len(_HYPE_PATTERN.findall(text))
    intensity = min(1.0, (2 * laugh_hits + hype_hits) / 4.0)
    return 1.0 + reaction_weight * intensity


def keep_best_vote(votes, author, weight):
    """Retain the strongest vote for an author (or a window-author pair)."""
    previous = votes.get(author)
    if previous is None or weight > previous:
        votes[author] = weight


def candidate_id(video_id, peak_seconds, window_seconds):
    """Stable identity independent of rank, prompt, or reranker version."""
    payload = f"{video_id}|{float(peak_seconds):.3f}|{int(window_seconds)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]
