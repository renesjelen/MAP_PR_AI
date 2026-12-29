"""Consensus reranking within the final five. No query-specific hints."""
import numpy as np
from projectmap.intent import words


def promote(best, original, contextual, query, nodes, summaries, neighbors, pairs, scorer):
    if not scorer or len(best) != 5:
        return best
    evidence = np.vstack((original, contextual))[:, list(best)]
    if not np.isfinite(evidence).all():
        return best
    mean = evidence.astype(float).mean(axis=0)
    candidate = int(mean.argmax())
    if not candidate or (mean == mean[candidate]).sum() != 1:
        return best

    keys = [nodes[i]["id"] for i in best]
    labels = [words(nodes[i]["label"]) for i in best]
    try:
        # One local batch, grouped by source: purpose, graph context, action and role.
        texts = [label + " " + source[key] for source in (summaries, neighbors)
                 for label, key in zip(labels, keys)]
        texts.extend(label + " " + " ".join(pairs[key]) for label, key in zip(labels, keys))
        scores = np.asarray(scorer(query, texts), dtype=float)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, OverflowError):
        return best
    if scores.shape != (15,) or not np.isfinite(scores).all():
        return best
    scores = scores.reshape(3, 5)
    combined = scores.mean(axis=0)
    if (combined[candidate] - np.delete(combined, candidate).max() < 1.0
            or np.count_nonzero(scores.argmax(axis=1) == candidate) < 2):
        return best
    return [best[candidate], *(i for j,i in enumerate(best) if j != candidate)]
