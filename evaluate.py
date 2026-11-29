"""
BM25 vs. BM25 + date signal, rated blind by two people. Put this file in the repo root.

    python evaluate.py make     # writes ratings_luke.csv, ratings_ethan.csv, eval_key.json
    (each person fills the "rating" column of their own file with 0, 1 or 2)
    python evaluate.py score    # prints the slide numbers
"""
import csv
import json
import math
import os
import random
import sys

K = 5
RATERS = ["luke", "ethan"]
METHODS = {"BM25": (1, 0, 0), "BM25 + date signal": (1, 0, 0.5)}
MAX_MILES = 25

# (label shown to raters, occasion, cuisines, vibes, budget $ per person or None)
QUERIES = [
    ("First date, Italian, chill, quiet", "first", ["Italian"], ["Chill"], None),
    ("First date, any food, chill", "first", [], ["Chill"], None),
    ("Anniversary, steakhouse, romantic", "anniversary", ["Steakhouse"], ["Romantic"], None),
    ("Anniversary, French, romantic", "anniversary", ["French"], ["Romantic"], None),
    ("Casual night, Mexican, lively", "casual", ["Mexican"], ["Lively"], None),
    ("Casual night, Italian/pizza, cozy", "casual", ["Italian"], ["Cozy"], None),
    ("First date, Japanese, cozy, about $40", "first", ["Japanese"], ["Cozy"], 40),
    ("Anniversary, seafood, romantic, about $90", "anniversary", ["Seafood"], ["Romantic"], 90),
    ("First date, cafe, cozy, about $20", "first", ["Café"], ["Cozy"], 20),
    ("Casual night, American, lively", "casual", ["American"], ["Lively"], None),
]


def make():
    import quiz
    from datastore import PRICE_TARGET, Store, miles

    if any(os.path.exists(f"ratings_{r}.csv") for r in RATERS):
        sys.exit("Rating files already exist. Delete them first if you really want to start over.")
    store = Store(os.path.dirname(os.path.abspath(__file__)))
    if store.source == "sample" and "--sample" not in sys.argv:
        sys.exit("Only made-up sample data found. Run: python osm_pull.py")
    city = store.cities[0]
    print("Evaluating in", city["name"])
    near = [i for i, m in enumerate(store.meta)
            if miles(city["lat"], city["lng"], m["lat"], m["lng"]) <= MAX_MILES]

    rows, key = [], {"city": city["name"], "queries": []}
    rng = random.Random(470)
    for label, occ, cuisines, vibes, budget in QUERIES:
        prefs = {"occasion": occ, "cuisines": cuisines, "vibes": vibes}
        q, lex, exp, _ = quiz.build(prefs, "quiet" if "quiet" in label else "")
        idx = near
        if budget:
            cheap = [i for i in near if PRICE_TARGET.get(store.meta[i].get("price"), 0) <= budget * 1.25]
            idx = cheap if len(cheap) >= K else near
        runs = {}
        for name, w in METHODS.items():
            ids, score, _, _ = store.s.score(q, w=w, extra_lex=lex, extra_expand=exp, idx=idx)
            order = sorted(range(len(ids)), key=lambda j: -score[j])[:K]
            runs[name] = [int(ids[j]) for j in order]
        pool = sorted({i for r in runs.values() for i in r})
        rng.shuffle(pool)  # raters can't tell which method returned what
        items = {}
        for i in pool:
            rid = str(len(rows) + 1)
            items[rid] = i
            r = store.restaurant(i)
            reviews = [" ".join(x.split())[:300] for x in store.s.reviews[i][:3]]
            rows.append({"id": rid, "query": label, "restaurant": r["name"], "rating": "",
                         "categories": ", ".join(r["categories"]),
                         "price": "$" * r["price"] if r["price"] else "?",
                         "facts": "; ".join(r["facts"]),
                         **{f"review{n + 1}": (reviews[n] if n < len(reviews) else "") for n in range(3)}})
        back = {i: rid for rid, i in items.items()}
        key["queries"].append({"query": label, "pool": list(items),
                               "runs": {n: [back[i] for i in r] for n, r in runs.items()}})

    for rater in RATERS:
        with open(f"ratings_{rater}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    with open("eval_key.json", "w") as f:
        json.dump(key, f, indent=1)
    print(f"{len(rows)} restaurants to rate. Fill ratings_luke.csv and ratings_ethan.csv.")


def read(rater, ids):
    path = f"ratings_{rater}.csv"
    for enc in ("utf-8-sig", "cp1252", "mac_roman"):
        try:
            with open(path, newline="", encoding=enc) as f:
                rows = list(csv.DictReader(f))
            break
        except UnicodeDecodeError:
            continue
    got = {r["id"].strip(): (r["rating"] or "").strip() for r in rows}
    bad = [i for i in ids if got.get(i) not in ("0", "1", "2")]
    if bad:
        sys.exit(f"{path}: rating must be 0, 1 or 2. Fix id(s): {', '.join(bad[:15])}")
    return {i: int(got[i]) for i in ids}


def dcg(gains):
    return sum(g / math.log2(n + 2) for n, g in enumerate(gains))


def score():
    with open("eval_key.json") as f:
        key = json.load(f)
    ids = [i for q in key["queries"] for i in q["pool"]]
    a, b = (read(r, ids) for r in RATERS)
    rel = {i: (a[i] + b[i]) / 2 for i in ids}
    res = {m: {"ndcg": [], "p": []} for m in METHODS}
    for q in key["queries"]:
        ideal = dcg(sorted((rel[i] for i in q["pool"]), reverse=True)[:K])
        for m, run in q["runs"].items():
            res[m]["ndcg"].append(dcg([rel[i] for i in run]) / ideal if ideal else 0)
            res[m]["p"].append(sum(rel[i] >= 1 for i in run) / K)
    mean = lambda x: sum(x) / len(x)
    n = len(key["queries"])
    print(f"\n{n} queries, {key['city']}, {len(ids)} rated restaurants")
    for m, r in res.items():
        print(f"{m}: NDCG@{K} = {mean(r['ndcg']):.3f}, Precision@{K} = {mean(r['p']):.3f}")
    d = [y - x for x, y in zip(res["BM25"]["ndcg"], res["BM25 + date signal"]["ndcg"])]
    win = sum(v > 1e-9 for v in d)
    loss = sum(v < -1e-9 for v in d)
    print(f"Date signal NDCG per query: better on {win}, worse on {loss}, tied on {n - win - loss}")
    print(f"Raters gave the same score: {100 * mean([a[i] == b[i] for i in ids]):.0f}%")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    {"make": make, "score": score}.get(cmd, lambda: print(__doc__))()
