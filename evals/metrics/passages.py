"""Passage metrics on half-open spans of immutable source text."""
from math import log2
from random import Random
from statistics import mean


def covers(hit, span):
    return (hit['revision_id'] == span['revision_id']
            and hit['start'] <= span['start'] and span['end'] <= hit['end'])


def intersects(hit, span):
    return (hit['revision_id'] == span['revision_id']
            and hit['start'] < span['end'] and span['start'] < hit['end'])


def check_scope(case, hits):
    for hit in hits:
        if hit['revision_id'] not in case['allowed_revision_ids']:
            raise ValueError(f"{case['query_id']}: outside scope")
        if any(intersects(hit, s) for s in case['forbidden_spans']):
            raise ValueError(f"{case['query_id']}: forbidden span")


def score(case, hits):
    """Credit each group once, even when two hits cover alternative evidence."""
    check_scope(case, hits)
    groups = case['evidence_groups']
    if not groups:
        return {'returned_any': bool(hits)}
    found = set()
    seen_partial = set()
    grades = []
    first = complete = None
    for rank, hit in enumerate(hits[:50], 1):
        matches = {i for i, group in enumerate(groups)
                   if any(covers(hit, span) for span in group)}
        partial = {i for i, span in enumerate(case['partial_spans']) if covers(hit, span)}
        grade = 2 if matches - found else 1 if partial - seen_partial and not matches else 0
        grades.append(grade)
        found.update(matches)
        seen_partial.update(partial)
        if matches and first is None:
            first = rank
        if complete is None and len(found) == len(groups):
            complete = rank
    ideal = [2] * len(groups) + [1] * len(case['partial_spans'])

    def dcg(values):
        return sum((2 ** g - 1) / log2(i + 2) for i, g in enumerate(values[:10]))

    return dict(recall50=len(found) / len(groups), all50=complete is not None,
                ndcg10=dcg(grades) / dcg(ideal), mrr=1 / first if first else 0,
                complete_rank=complete, groups_found=sorted(found), grades=grades)


def paired_delta(base, candidate, samples=10000, seed=41):
    """Resample whole book families, retaining all questions in each draw."""
    if samples < 1:
        raise ValueError('samples must be positive')
    by_id = {r['query_id']: r for r in candidate}
    if not base or len(by_id) != len(base) or len(candidate) != len(base):
        raise ValueError('Different or duplicate question sets')
    clusters = {}
    seen = set()
    for row in base:
        key = row['query_id']
        other = by_id.get(key)
        if (key in seen or not other or row['cluster'] != other['cluster']
                or row['split'] != other['split'] or row['split'] != base[0]['split']):
            raise ValueError('Unpaired observations')
        seen.add(key)
        if 'ndcg10' not in row or 'ndcg10' not in other:
            if 'ndcg10' in row or 'ndcg10' in other:
                raise ValueError('Answerability changed')
            continue
        clusters.setdefault(row['cluster'], []).append(other['ndcg10'] - row['ndcg10'])
    if len(clusters) < 2:
        raise ValueError('Need at least two independent clusters')
    blocks = [clusters[k] for k in sorted(clusters)]
    rng = Random(seed)
    draws = sorted(mean(v for block in rng.choices(blocks, k=len(blocks)) for v in block)
                   for _ in range(samples))
    return dict(delta=mean(v for block in blocks for v in block), clusters=len(blocks),
                low=draws[int(.025 * (samples - 1))], high=draws[int(.975 * (samples - 1))],
                seed=seed, samples=samples)
