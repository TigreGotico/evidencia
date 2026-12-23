"""Check a gate case file and print its counts.

    python scripts/check_cases.py eval/gates_pt_heldout.json

A case id holds no ``-``, which marks the generated row ids. A file is split when a case or a source carries
``split``. In a split file each case is in one split with all its passages, no article is in two splits, no question
repeats, and each case says in ``second_label`` what a second labeller made of it. A file without splits is one set of
cases, in which the same question can be put to several gates. A ``chain`` case has two gold passages, of which the
first gives the clue and is its partial, and names one ``unrelated`` passage from another article.
"""
import json
import re
import sys
from collections import Counter

from gate_eval import CATEGORIES, build_cases

SPLITS = ("dev", "test")
SECOND_LABELS = ("agree", "adjudicated", "none")
PASSAGE_KEYS = ("gold", "partial", "distractor", "related", "evidence", "unrelated")
REQUIRED = {"answerable": ("gold", "distractor", "right", "wrong"), "wrong_evidence": ("evidence",),
            "unanswerable": ("related",), "hard_grounding": ("evidence", "right", "wrong"),
            "hard_sufficiency": ("evidence", "label")}
SPLIT_KEYS = ("split", "labelled_by", "second_label")
GATES = ("select", "sufficient", "grounded")


def unique_keys(pairs):
    repeated = [k for k, n in Counter(k for k, _ in pairs).items() if n > 1]
    if repeated:
        raise ValueError(f"repeated key {repeated[0]!r}")
    return dict(pairs)


def cases(data):
    return [(category, case) for category in CATEGORIES for case in data[category]]


def passages(case):
    """The passage ids that a case names."""
    for key in PASSAGE_KEYS:
        value = case.get(key, [])
        yield from [value] if isinstance(value, str) else value


def normalised(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def article(source):
    return source["title"].strip().casefold()


def check_shape(data):
    """The tables, keys and values that the other checks read."""
    errors = [f"no {name!r} table" for name in ("corpus", *CATEGORIES) if name not in data]
    if errors:
        return errors
    split_keys = SPLIT_KEYS if is_split(data) else ()
    errors += [f"passage {p}: its source has no title" for p, s in data.get("sources", {}).items() if "title" not in s]
    for category, case in cases(data):
        name = case.get("id")
        errors += [f"case {name}: no {key}" for key in ("id", "question", *REQUIRED[category], *split_keys)
                   if key not in case]
        errors += [f"case {name}: empty {key}" for key in ("question", "right", "wrong", "gold", "evidence")
                   if key in case and not (case[key].strip() if isinstance(case[key], str) else case[key])]
    return errors


def check_answerable(data):
    errors, sources = [], data.get("sources", {})
    for c in data["answerable"]:
        gold = set(c["gold"])
        if c["distractor"] in gold:
            errors.append(f"case {c['id']}: the distractor is a gold passage")
        if "partial" in c and not (c["partial"] and set(c["partial"]) < gold):
            errors.append(f"case {c['id']}: partial is not a proper non-empty subset of gold")
        if not c.get("chain"):
            continue
        if not (len(c["gold"]) == len(gold) == 2 and c.get("partial") == c["gold"][:1]):
            errors.append(f"case {c['id']}: a chain needs two gold passages and the first of them as partial")
        unrelated = c.get("unrelated")
        if not (isinstance(unrelated, str) and unrelated):
            errors.append(f"case {c['id']}: a chain needs one unrelated passage")
            continue
        articles = {article(sources[p]) for p in gold if p in sources}
        if unrelated in gold or unrelated in sources and article(sources[unrelated]) in articles:
            errors.append(f"case {c['id']}: unrelated passage {unrelated} is from the article of a gold passage")
    return errors


def check_splits(data):
    errors, sources = [], data.get("sources", {})
    errors += [f"passage {p}: no source" for p in data["corpus"] if p not in sources]
    errors += [f"passage {p}: split {s.get('split')!r}" for p, s in sources.items() if s.get("split") not in SPLITS]
    articles = {}
    for source in sources.values():
        articles.setdefault(article(source), set()).add(source.get("split"))
    errors += [f"article {title!r} is in two splits" for title, splits in articles.items() if len(splits) > 1]
    texts = Counter(normalised(t) for t in data["corpus"].values())
    errors += [f"passage {p}: its text repeats" for p, t in data["corpus"].items() if texts[normalised(t)] > 1]
    for _, case in cases(data):
        if case.get("split") not in SPLITS:
            errors.append(f"case {case['id']}: split {case.get('split')!r}")
        if case.get("second_label") not in SECOND_LABELS:
            errors.append(f"case {case['id']}: second_label {case.get('second_label')!r}")
        errors += [f"case {case['id']}: passage {p} is not in split {case.get('split')!r}"
                   for p in passages(case) if p in sources and sources[p].get("split") != case.get("split")]
    questions = Counter(normalised(c["question"]) for _, c in cases(data))
    errors += [f"case {c['id']}: the question repeats" for _, c in cases(data)
               if questions[normalised(c["question"])] > 1]
    return errors


def is_split(data):
    return any("split" in item for item in [*data.get("sources", {}).values(), *(c for _, c in cases(data))])


def check(data):
    """The errors in a case file; empty when it is sound."""
    errors = check_shape(data)
    if errors:
        return errors
    ids = Counter(c["id"] for _, c in cases(data))
    errors = [f"case {i}: the id repeats" for i, n in ids.items() if n > 1]
    errors += [f"case {i}: the id can collide with a generated row id" for i in ids if "-" in i]
    errors += [f"case {c['id']}: unknown passage {p}" for _, c in cases(data) for p in passages(c)
               if p not in data["corpus"]]
    errors += [f"case {c['id']}: right equals wrong" for _, c in cases(data)
               if "right" in c and normalised(c["right"]) == normalised(c["wrong"])]
    errors += [f"case {c['id']}: label {c['label']!r}" for c in data["hard_sufficiency"]
               if type(c["label"]) is not int or c["label"] not in (0, 1)]
    errors += check_answerable(data)
    split = is_split(data)
    if split:
        errors += check_splits(data)
    for name in SPLITS if split else (None,):
        have = {category for category, c in cases(data) if name is None or c.get("split") == name}
        errors += [f"no {category} case" + (f" in split {name}" if name else "")
                   for category in CATEGORIES if category not in have]
    return errors


def counts(data):
    """Count tables: cases per category and gate rows per gate, in total and in each split."""
    names = ("all", *SPLITS) if is_split(data) else ("all",)
    subsets = {n: {c: [x for x in data[c] if n == "all" or x.get("split") == n] for c in CATEGORIES}
               for n in names}
    table = {"category": {c: [len(subsets[n][c]) for n in names] for c in CATEGORIES}}
    gates = {n: dict(zip(GATES, build_cases({**subsets[n], "corpus": data["corpus"]}))) for n in names}
    table["gate rows"] = {g: [len(gates[n][g]) for n in names] for g in GATES}
    table["gate rows, positive"] = {g: [sum(row[-1] for row in gates[n][g]) for n in names] for g in GATES}
    return names, table


def main(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f, object_pairs_hook=unique_keys)
    except ValueError as e:
        print(f"{path}: {e}")
        return 1
    errors = check(data)
    for error in errors:
        print(error)
    if not errors:
        names, table = counts(data)
        print(f"{path}: {len(data['corpus'])} passages")
        for title, rows in table.items():
            print(f"{title:24}" + "".join(f"{n:>7}" for n in names))
            for row, values in rows.items():
                print(f"  {row:22}" + "".join(f"{v:>7}" for v in values))
    print(f"errors={len(errors)}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
