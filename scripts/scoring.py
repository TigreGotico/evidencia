"""Scores of probabilities against 0/1 labels."""


def auroc(scores, labels):
    """The share of positive-negative pairs ranked correctly; a tie counts half."""
    pos = [s for s, y in zip(scores, labels, strict=True) if y]
    neg = [s for s, y in zip(scores, labels, strict=True) if not y]
    wins = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def accuracy(scores, labels, threshold):
    return sum((s >= threshold) == bool(y) for s, y in zip(scores, labels, strict=True)) / len(labels)


def best_accuracy(scores, labels):
    return max(accuracy(scores, labels, t) for t in sorted(set(scores)) + [float("inf")])


def bins(scores, labels, n=10):
    """Count, mean probability and share positive in ``n`` equal-width bins of [0, 1]; 1.0 is in the last bin."""
    grouped = [[] for _ in range(n)]
    for s, y in zip(scores, labels, strict=True):
        grouped[min(int(s * n), n - 1)].append((s, y))
    return [{"low": i / n, "high": (i + 1) / n, "count": len(g),
             "mean_probability": sum(s for s, _ in g) / len(g) if g else None,
             "share_positive": sum(y for _, y in g) / len(g) if g else None}
            for i, g in enumerate(grouped)]


def ece(scores, labels, n=10):
    """Expected calibration error: the gap between mean probability and share positive, weighted by bin count."""
    return sum(b["count"] * abs(b["mean_probability"] - b["share_positive"])
               for b in bins(scores, labels, n) if b["count"]) / len(labels)
