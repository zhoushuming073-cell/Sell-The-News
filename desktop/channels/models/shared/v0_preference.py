"""Numerical inference extracted from sealed V7 1.8. See tests/channels/extract.py."""

import numpy as np

WIDTH = 40

from . import v0_sequence as seq

from . import v0_edges as edges

from . import v0_joint as joint


def pools(x, rails, context=None):
    fr = joint.fraction(x, rails)
    traversal, pair = joint.measures(fr)
    paths = seq._features(x)[-1]
    blocks = paths + [traversal, pair]
    if context is not None:
        extended = np.concatenate([context, x], axis=1)
        blocks += seq._features(extended)[-1][:2]
    return blocks


def partial(blocks, weights, reviewed, personal):
    features = seq._transform(blocks, weights)
    if not personal:
        return features
    return np.column_stack([features, features * np.asarray(reviewed)[:, None]])


def predict_many(bundle, bars, rail=None, personal=True):
    x = seq._prices(bars)
    if rail is None:
        rail = edges.predict_many(bundle["geometry"], bars)
    history = (
        np.log(np.asarray(bars)[:, :-WIDTH, :4]) if bundle.get("context") else None
    )
    z = partial(
        pools(x, rail, history),
        bundle["norm"],
        np.repeat(float(personal), len(x)),
        bundle["personal"],
    )
    prob = bundle["model"].predict_proba(z)
    return dict(rail=rail, shape=prob[:, 1], raw=prob)
