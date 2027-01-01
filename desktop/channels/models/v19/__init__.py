"""Two independent human preference heads on the confirmed V0 rails."""

from . import shape, entry
import numpy as np


def predict(bars, lines):
    x = bars[:, -40:, :4]
    values = np.column_stack((shape.predict(x, lines), entry.predict(x, lines)))
    if not np.isfinite(values).all() or np.any((values < 0) | (values > 100)):
        raise ValueError("双评分异常")
    return values
