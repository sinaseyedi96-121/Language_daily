#!/usr/bin/env python3
"""
generate_lessons.py - runs on the Mac (launchd), never on GitHub.

Keeps LESSONS_AHEAD lessons ready in lessons/pending/. Each lesson is written
by Claude Code in headless mode (Sonnet, medium effort) using the Claude
subscription this Mac is logged into. ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN
are stripped from the environment, so it can never fall back to the paid API.

    python3 generate_lessons.py            # pull, top up the buffer, commit + push
    python3 generate_lessons.py --dry-run  # write ONE lesson, print it, change nothing
    python3 generate_lessons.py --no-git   # top up locally, no pull/commit/push

Standard library only (runs on the stock macOS python3).
"""

import argparse
import fcntl
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime

import config as C

MODEL = "sonnet"
EFFORT = "medium"
CLAUDE_TIMEOUT = 900          # seconds per lesson
ATTEMPTS = 3                  # tries per lesson before giving up this run
LOCK_FILE = os.path.join(C.ROOT, ".generator.lock")
AUTO_LEVELS = ["A2", "A1", "A2", "A1"]   # levels for auto-picked words, in order

# A daily theme keeps the words varied and gives each post a topic.
THEMES = [
    ("Al supermercato", "at the supermarket"),
    ("Dal medico e in farmacia", "at the doctor and the pharmacy"),
    ("Le faccende di casa", "household chores"),
    ("Cercare casa in affitto", "renting a flat"),
    ("Bollette e banca", "bills and the bank"),
    ("Uffici e burocrazia", "public offices and paperwork"),
    ("Treni e autobus", "trains and buses"),
    ("Al bar e al ristorante", "at the cafe and restaurant"),
    ("Al lavoro", "at work: colleagues and meetings"),
    ("Il tempo e le stagioni", "weather and seasons"),
    ("Emozioni e stati d'animo", "feelings and moods"),
    ("Chiacchiere e nuove amicizie", "small talk and making friends"),
    ("Al telefono e in chat", "phone calls and messages"),
    ("La macchina e la strada", "the car and driving"),
    ("Vestiti e negozi", "clothes and shops"),
    ("Il corpo e la salute", "the body and health"),
    ("In cucina", "cooking"),
    ("Tempo libero e sport", "free time and sport"),
    ("Imprevisti e problemi", "mishaps and problems"),
    ("Guasti e riparazioni", "things breaking and repairs"),
    ("Posta e pacchi", "post and parcels"),
    ("Studio e università", "studying and university"),
    ("Feste e tradizioni", "Italian holidays and traditions"),
    ("Appuntamenti e programmi", "appointments and plans"),
    ("Dire la propria opinione", "giving your opinion"),
    ("Soldi e acquisti online", "money and online shopping"),
    ("Vicini e condominio", "neighbours and the apartment building"),
    ("Viaggi e vacanze", "travel and holidays"),
    ("Lamentarsi e chiedere aiuto", "complaining and asking for help"),
    ("Espressioni di tutti i giorni", "everyday expressions and idioms"),
]

# Practical A1/A2 grammar curriculum, one topic per lesson, then it loops.
GRAMMAR_TOPICS = [
    "Stare + gerundio (sto mangiando) for what is happening right now",
    "Present tense of regular verbs: -are, -ere, -ire",
    "Essere and avere, and avere expressions (ho fame, ho freddo, ho bisogno di)",
    "Piacere: mi piace, mi piacciono",
    "Very common irregular verbs: andare, fare, venire, uscire",
    "Modal verbs: potere, volere, dovere + infinitive",
    "Time expressions: da, fa, tra/fra (vivo qui da due anni)",
    "Possessives: il mio, la tua, i suoi, and family words without the article",
    "Making plurals and noun gender: -o/-i, -a/-e, -e/-i",
    "Adjective agreement: rosso, rossa, rossi, rosse, grande, grandi",
    "C'è and ci sono: saying what there is",
    "Simple comparisons: più... di, meno... di, and -issimo",
    "Prepositions of place: a, in, da (a Roma, in Italia, dal medico)",
    "Question words: chi, che cosa, dove, quando, come, perché, quanto",
    "Questo and quello: this and that",
    "Telling the time and talking about days and dates",
    "Adverbs of frequency: sempre, spesso, a volte, mai (non... mai)",
    "Quantities: un po' di, qualche, alcuni, molto, troppo",
    "Passato prossimo with avere: ho mangiato, ho visto",
    "Passato prossimo with essere: sono andato/a, sono arrivati/e",
    "Definite articles: il, lo, la, l', i, gli, le, and when to use each",
    "Articulated prepositions: del, al, dal, nel, sul (di/a/da/in/su + article)",
    "Reflexive verbs in the present: mi alzo, ti chiami, si veste",
    "Direct object pronouns: lo, la, li, le",
    "Indirect object pronouns: mi, ti, gli, le",
    "Imperfetto for habits and descriptions: ero, avevo, andavo",
    "Futuro semplice for simple plans: andrò, farò, sarò",
    "Polite requests: vorrei, potrebbe",
    "Informal imperative (tu): vieni, aspetta, non andare",
    "Fixed polite Lei phrases in shops and offices: scusi, mi dica, si accomodi",
]

ARTICLE_RE = re.compile(r"^(il|lo|la|i|gli|le|un|uno|una|un')\s+|^l['’]\s*", re.IGNORECASE)
PERSIAN_RE = re.compile(r"[؀-ۿ]")


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def key_of(word):
    """Normalised vocab key: lowercase, no leading article."""
    return ARTICLE_RE.sub("", (word or "").strip()).strip().lower()


def display(word, article):
    word = ARTICLE_RE.sub("", (word or "").strip()).strip()
    if not article:
        return word
    return f"{article}{word}" if article.endswith("'") else f"{article} {word}"


# --------------------------------------------------------------------------- #
#  JSON schema Claude must answer in (validated by Claude Code itself)
# --------------------------------------------------------------------------- #
def _obj(props, required=None):
    return {"type": "object", "properties": props,
            "required": required or list(props), "additionalProperties": False}


_S = {"type": "string"}
_S_OR_NULL = {"type": ["string", "null"]}
EXAMPLE_SCHEMA = _obj({"it": _S, "en": _S, "fa": _S})
LESSON_SCHEMA = _obj({
    "new_words": {"type": "array", "items": _obj({
        "word": _S, "article": _S_OR_NULL, "plural": _S_OR_NULL, "level": _S,
        "english": _S, "farsi": _S, "usage": _S,
        "synonyms": {"type": "array", "items": _S},
        "family": {"type": "array", "items": _obj({"word": _S, "english": _S})},
        "examples": {"type": "array", "items": EXAMPLE_SCHEMA},
    })},
    "review_words": {"type": "array", "items": _obj({
        "word": _S, "article": _S_OR_NULL, "english": _S, "farsi": _S,
        "example": EXAMPLE_SCHEMA,
    })},
    "grammar_tip": _obj({
        "topic": _S, "explanation": _S,
        "examples": {"type": "array", "items": EXAMPLE_SCHEMA},
    }),
})

SYSTEM_PROMPT = f"""You are an Italian teacher writing one short daily lesson for a
Telegram channel. The learner is a native Farsi (Persian) speaker who also reads
English, learning the practical Italian needed for daily life in Italy, at
{C.LEVEL} level.

Choosing NEW words (when asked to pick them yourself):
- High-frequency, practical, spoken Italian that fits today's theme: things you
  say at home, in shops, at the doctor, at work, in offices, with neighbours.
- A1 means the most basic daily words (la chiave, aprire, la spesa, stanco).
  A2 is a small step up, still everyday (la bolletta, prenotare, lo scontrino,
  in ritardo). Never B1 or above, never rare, literary, bureaucratic-jargon or
  newspaper-only words. Prefer concrete over abstract. Mix nouns, verbs,
  adjectives and common fixed expressions.

Words the learner ASKED for: each may be written in Italian, given as an English
or Farsi meaning, or misspelled. Always teach the correct, most natural Italian
word for it, in the order given, before the words you pick.

Field rules for every word:
- "word": the headword WITHOUT its article; verbs in the infinitive.
- Nouns: "article" is the definite article (il, lo, la, l', i, gli, le) and
  "plural" is the plural WITH its article (e.g. "i frigoriferi"). Other parts
  of speech: both null. Invariable nouns still get a plural (e.g. "le città").
- "level": "A1" or "A2" (for a word the learner asked for, its real level).
- "english": the natural English meaning, short.
- "farsi": the natural meaning in standard Iranian Persian, in Persian script,
  as an Iranian would actually say it (not a word-for-word crib). Use the
  zero-width non-joiner where Persian spelling needs it (می‌خواهم).
- "usage": one short practical note in English (register, typical
  collocation, false friend, common mistake), or "".
- "synonyms": 0-3 real, common Italian synonyms (with article for nouns).
- "family": 0-3 common words from the same root, each with an English gloss.
  Never invent weak synonyms or family members just to fill the list.
- "examples": exactly {C.EXAMPLES_PER_WORD} natural, spoken sentences a native would
  really say, each with an English ("en") and Persian ("fa") translation.
- ALL Italian sentences (new words, reviews, grammar) stay at A1/A2 level:
  short (about 4-10 words), common words, mostly present tense or passato
  prossimo. No subjunctive, no complex subordinate clauses.
- "english" and "en" are also read aloud, so write plain words: no slashes,
  brackets or abbreviations.

REVIEW words: return exactly the words given (same spelling and article), each
with a short English and Farsi meaning and ONE fresh example sentence.

Grammar tip: on the topic given, 2-4 clear, simple, practical sentences in English
(plain text, no markdown or HTML), plus 2 short example sentences with English
and Persian translations.

All Italian must be correct and natural, with accents (è, perché, più, città)."""


# --------------------------------------------------------------------------- #
#  STATE + PLANNING
# --------------------------------------------------------------------------- #
def load_state():
    state = C.load_json(C.GENERATOR_STATE, {})
    state.setdefault("next_lesson", 1)
    state.setdefault("grammar_index", 0)
    state.setdefault("inbox_consumed", 0)   # highest inbox id already taught
    state.setdefault("vocab", {})
    return state


def unconsumed_inbox(state):
    inbox = C.load_json(C.PUBLISHER_STATE, {}).get("inbox", [])
    return [i for i in inbox if i["id"] > state["inbox_consumed"]]


def _interval(count):
    return C.REVIEW_INTERVALS[count] if count < len(C.REVIEW_INTERVALS) else None


def retire_missed_reviews(vocab, n):
    """A due word not picked within REVIEW_WINDOW lessons moves to its next stage."""
    for v in vocab.values():
        while v["next_review"] is not None and v["next_review"] + C.REVIEW_WINDOW < n:
            v["review_count"] += 1
            step = _interval(v["review_count"])
            v["next_review"] = None if step is None else v["next_review"] + step


def pick_reviews(vocab, n, limit):
    due = [(k, v) for k, v in vocab.items()
           if v["next_review"] is not None and v["next_review"] <= n]
    random.shuffle(due)                               # fair tie-breaks
    # recent slot: a word at its first review, on time first
    fresh = sorted((kv for kv in due if kv[1]["review_count"] == 0),
                   key=lambda kv: -kv[1]["next_review"])
    # older slot: words shown least often first, so coverage spreads out
    older = sorted((kv for kv in due if kv[1]["review_count"] > 0),
                   key=lambda kv: (kv[1].get("times_reviewed", 0), -kv[1]["next_review"]))
    picked = fresh[:1] + older[:1]                    # one recent + one older word
    for kv in due:
        if len(picked) >= limit:
            break
        if kv not in picked:
            picked.append(kv)
    return [{"key": k, "word": v["word"], "article": v.get("article")} for k, v in picked[:limit]]


def plan_lesson(state, n):
    vocab = state["vocab"]
    retire_missed_reviews(vocab, n)
    asked = unconsumed_inbox(state)[:C.NEW_WORDS_PER_LESSON]
    auto = C.NEW_WORDS_PER_LESSON - len(asked)
    return {
        "lesson": n,
        "theme": THEMES[(n - 1) % len(THEMES)],
        "grammar_topic": GRAMMAR_TOPICS[state["grammar_index"] % len(GRAMMAR_TOPICS)],
        "asked": asked,
        "auto_levels": AUTO_LEVELS[:auto],
        "reviews": pick_reviews(vocab, n, C.REVIEWS_PER_LESSON),
        "known": [display(v["word"], v.get("article")) for v in vocab.values()],
    }


def build_user_message(plan):
    total = len(plan["asked"]) + len(plan["auto_levels"])
    parts = [f"Lesson {plan['lesson']}. Today's theme: {plan['theme'][1]} "
             f"(\"{plan['theme'][0]}\").",
             f"Teach exactly {total} NEW words, in this order:"]
    if plan["asked"]:
        asked = "; ".join(i["text"] for i in plan["asked"])
        parts.append(f"- First, the words I asked for (in this order): {asked}")
    if plan["auto_levels"]:
        levels = ", ".join(plan["auto_levels"])
        parts.append(f"- Then {len(plan['auto_levels'])} words you pick for the theme, "
                     f"at these levels in this order: {levels}.")
    if plan["known"]:
        parts.append("Do not pick any of these words, I already know them: "
                     + ", ".join(plan["known"]))
    if plan["reviews"]:
        parts.append("REVIEW words (return exactly these): "
                     + ", ".join(display(r["word"], r["article"]) for r in plan["reviews"]))
    else:
        parts.append('No review words today: return "review_words" as [].')
    parts.append(f"Grammar tip topic: {plan['grammar_topic']}")
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
#  CLAUDE CODE (headless, subscription login, no tools)
# --------------------------------------------------------------------------- #
def call_claude(user_message):
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    cmd = [
        "claude", "-p",
        "--model", MODEL, "--effort", EFFORT,
        "--output-format", "json",
        "--json-schema", json.dumps(LESSON_SCHEMA),
        "--system-prompt", SYSTEM_PROMPT,
        "--tools", "",                    # no tools: it only writes text
        "--strict-mcp-config",            # no MCP servers
        "--setting-sources", "",          # ignore user/project settings + hooks
        "--disable-slash-commands",
        "--no-session-persistence",
    ]
    with tempfile.TemporaryDirectory() as cwd:   # neutral folder, no CLAUDE.md
        r = subprocess.run(cmd, input=user_message, capture_output=True, text=True,
                           timeout=CLAUDE_TIMEOUT, cwd=cwd, env=env)
    if r.returncode != 0:
        raise RuntimeError(f"claude exited {r.returncode}: {(r.stderr or r.stdout)[-1000:]}")
    out = json.loads(r.stdout)
    if out.get("is_error"):
        raise RuntimeError(f"claude error: {str(out.get('result'))[:1000]}")
    lesson = out.get("structured_output")
    if lesson is None:
        lesson = json.loads(out.get("result") or "{}")
    return lesson


def _check_example(ex, where):
    if not (ex.get("it") and ex.get("en") and ex.get("fa")):
        raise ValueError(f"{where}: example missing it/en/fa")
    if not PERSIAN_RE.search(ex["fa"]):
        raise ValueError(f"{where}: Farsi example is not in Persian script")


def validate(lesson, plan):
    want = len(plan["asked"]) + len(plan["auto_levels"])
    words = lesson.get("new_words") or []
    if len(words) != want:
        raise ValueError(f"expected {want} new words, got {len(words)}")
    for w in words:
        name = w.get("word") or "?"
        if not (w.get("word") and w.get("english") and w.get("farsi")):
            raise ValueError(f"{name}: missing word/english/farsi")
        if not PERSIAN_RE.search(w["farsi"]):
            raise ValueError(f"{name}: Farsi meaning is not in Persian script")
        w["word"] = ARTICLE_RE.sub("", w["word"].strip()).strip() if w.get("article") else w["word"].strip()
        w["examples"] = (w.get("examples") or [])[:C.EXAMPLES_PER_WORD]
        if not w["examples"]:
            raise ValueError(f"{name}: no examples")
        for ex in w["examples"]:
            _check_example(ex, name)

    # keep only the review words we actually asked for
    wanted = {r["key"] for r in plan["reviews"]}
    reviews = [r for r in (lesson.get("review_words") or []) if key_of(r.get("word")) in wanted]
    for r in reviews:
        _check_example(r.get("example") or {}, r.get("word"))
    lesson["review_words"] = reviews

    tip = lesson.get("grammar_tip") or {}
    if not (tip.get("explanation") and tip.get("examples")):
        raise ValueError("grammar tip incomplete")
    for ex in tip["examples"]:
        _check_example(ex, "grammar")
    return lesson


def generate(plan):
    msg = build_user_message(plan)
    last = None
    for attempt in range(1, ATTEMPTS + 1):
        try:
            started = time.time()
            lesson = validate(call_claude(msg), plan)
            log(f"Lesson {plan['lesson']} written by Claude in {time.time() - started:.0f}s.")
            return lesson
        except (RuntimeError, ValueError, json.JSONDecodeError, subprocess.TimeoutExpired) as e:
            last = e
            log(f"Lesson {plan['lesson']} attempt {attempt} failed: {e}")
    raise RuntimeError(f"giving up on lesson {plan['lesson']}: {last}")


def record(state, plan, lesson):
    n = plan["lesson"]
    vocab = state["vocab"]
    for w in lesson["new_words"]:
        k = key_of(w["word"])
        if k and k not in vocab:
            vocab[k] = {"word": w["word"], "article": w.get("article"), "first_lesson": n,
                        "review_count": 0, "next_review": n + C.REVIEW_INTERVALS[0]}
    for r in lesson["review_words"]:
        v = vocab[key_of(r["word"])]
        v["review_count"] += 1
        step = _interval(v["review_count"])
        v["next_review"] = None if step is None else n + step
        v["last_review"] = n
        v["times_reviewed"] = v.get("times_reviewed", 0) + 1
    if plan["asked"]:
        state["inbox_consumed"] = max(i["id"] for i in plan["asked"])
    state["grammar_index"] = (state["grammar_index"] + 1) % len(GRAMMAR_TOPICS)
    state["next_lesson"] = n + 1


def lesson_document(plan, lesson):
    return {
        "lesson": plan["lesson"],
        "theme": {"it": plan["theme"][0], "en": plan["theme"][1]},
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "generated_by": f"Claude Code on Mac ({MODEL}, {EFFORT} effort)",
        "new_words": lesson["new_words"],
        "review_words": lesson["review_words"],
        "grammar_tip": lesson["grammar_tip"],
    }


# --------------------------------------------------------------------------- #
#  GIT
# --------------------------------------------------------------------------- #
def git(*args, check=True):
    r = subprocess.run(["git", *args], cwd=C.ROOT, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r


def commit_and_push(lesson_numbers):
    git("add", "--", "lessons/pending", "state/generator.json")
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        return
    nums = ", ".join(f"{n:04d}" for n in lesson_numbers) or "pending"
    git("commit", "-q", "-m", f"Prepare lesson {nums} (Claude Code on Mac)")
    for attempt in range(3):
        if (git("pull", "--rebase", "-q", check=False).returncode == 0
                and git("push", "-q", check=False).returncode == 0):
            log(f"Pushed lesson(s) {nums}.")
            return
        time.sleep(15)
    raise RuntimeError("git push failed after 3 attempts")


# --------------------------------------------------------------------------- #
#  MAIN
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="generate one lesson, print it, change nothing")
    ap.add_argument("--no-git", action="store_true", help="skip git pull/commit/push")
    args = ap.parse_args()

    lock = open(LOCK_FILE, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("Another generator run is in progress; exiting.")
        return

    use_git = not (args.dry_run or args.no_git)
    if use_git:
        git("pull", "--rebase", "--autostash", "-q")

    state = load_state()

    if args.dry_run:
        plan = plan_lesson(state, state["next_lesson"])
        log(f"[dry-run] {build_user_message(plan)[:400]}...")
        doc = lesson_document(plan, generate(plan))
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        try:
            import publish
            print("\n===== TELEGRAM PREVIEW =====\n")
            for m in publish.build_messages(doc):
                print(m, "\n----- (message break) -----")
        except ImportError:
            pass
        log("[dry-run] nothing saved, nothing pushed.")
        return

    need = C.LESSONS_AHEAD - len(C.lesson_files(C.PENDING_DIR))
    if need <= 0:
        log(f"{C.LESSONS_AHEAD} lessons already ready; nothing to do.")
        return

    made, error = [], None
    try:
        for _ in range(need):
            plan = plan_lesson(state, state["next_lesson"])
            doc = lesson_document(plan, generate(plan))
            C.save_json(os.path.join(C.PENDING_DIR, f"{plan['lesson']:04d}.json"), doc)
            record(state, plan, doc)
            C.save_json(C.GENERATOR_STATE, state)
            made.append(plan["lesson"])
    except Exception as e:   # keep what was made, report the failure
        error = e
        log(f"ERROR: {e}")

    if use_git:
        commit_and_push(made)
    log(f"Done: made {len(made)} lesson(s); "
        f"{len(C.lesson_files(C.PENDING_DIR))} ready; vocab {len(state['vocab'])} words.")
    if error:
        sys.exit(1)


if __name__ == "__main__":
    main()
