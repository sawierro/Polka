import math


def metrics(order,expected,k):
    ranks=[i+1 for i,key in enumerate(order[:k]) if key in expected]
    dcg=sum(1/math.log2(i+1) for i in ranks)
    ideal=sum(1/math.log2(i+2) for i in range(min(k,len(expected))))
    return dict(recall=len(ranks)/len(expected) if expected else None,
                mrr=1/ranks[0] if ranks else 0,ndcg=dcg/ideal if ideal else None)
