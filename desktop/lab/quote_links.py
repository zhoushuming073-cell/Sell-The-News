"""Continue a LEAN lot across a proven one-for-one ticker change.

The historical lot keeps its original key. Only a dated, published corporate
action can provide a new quote source. Never splice historical symbols or
create a new signal for the expired ticker. A subsequent code collision,
another issuer, or an unverified exchange blocks a crossing account.
"""

from collections import Counter, defaultdict
import re

TICKER = re.compile(r"[A-Z][A-Z0-9.-]{0,14}")
CUSIP = re.compile(r"[0-9A-Z]{8}[0-9]")


def proven_rename(symbol, target, cusip, related, key, terms):
    if not (
        key
        and TICKER.fullmatch(symbol)
        and TICKER.fullmatch(target or "")
        and symbol != target
        and cusip == related
        and CUSIP.fullmatch(cusip or "")
        and cusip != "000000000"
        and all(v is None for v in terms)
    ):
        return False
    total = 0
    for i, character in enumerate(cusip):
        n = int(character, 36) * (1 + i % 2)
        total += n // 10 + n % 10
    return total % 10 == 0


def route(feed, day, bars, actions):
    """Run in the same chronological order for LEAN export and reconciliation."""
    links = feed.links
    if not links and not any(row[1] == "rename" for row in actions):
        return actions
    result = []
    events = defaultdict(list)
    for row in actions:
        events[row[0]].append(row)
    incoming = Counter(row[4] for row in actions if row[1] == "rename")

    def conflicting(old):
        # Some raw partitions carry the previous close for an expired ticker
        # as an OHLC-flat, zero-volume row. It cannot be traded. Keep treating
        # every positive-volume row or non-flat record as conflicting evidence.
        row = bars.get(old)
        return row is not None and (row.volume != 0 or row.high != row.low)

    for old, (target, _, _, _) in list(links.items()):
        # Never use a resurrected old ticker as a quote for a carried lot.
        # A second transfer needs separate identity evidence. Do not keep
        # borrowing prices from an expired intermediate symbol.
        if (
            conflicting(old)
            or target in incoming
            or any(row[1] == "rename" for row in events.get(target, ()))
        ):
            del links[old]
            result.append((old, "rename_conflict", 0.0, day))
    for row in actions:
        if row[1] != "rename":
            result.append(row)
            continue
        old, _, _, start, target, cusip, key = row
        if (
            conflicting(old)
            or old in links
            or old in incoming
            or target in links
            or target in feed.bench
            or old in feed.bench
            or incoming[target] != 1
            or len(events[old]) != 1
            or events.get(target)
        ):
            result.append((old, "unverified_rename", 0.0, day))
            continue
        links[old] = (target, start, cusip, key)
        result.append(row)
    for old, (target, start, _, _) in list(links.items()):
        # A new action in the old name after the transfer could indicate a
        # reused ticker. Only a delayed pre-transfer distribution is unambiguous.
        original = events.get(old, ())
        if day > start and any(
            row[1] != "late_dividend" or row[4] >= start for row in original
        ):
            del links[old]
            result.append((old, "rename_conflict", 0.0, day))
            continue
        if target in bars:
            bars[old] = bars[target]
        else:
            bars.pop(old, None)
        for row in events.get(target, ()):
            if row[1] == "late_dividend" and row[4] < start:
                continue
            result.append((old, *row[1:]))
    return result


def verify_links(links, day, bars, protected, identities):
    """Require direct evidence for every replacement of a protected quote."""
    verified = set()
    for old in protected:
        if old not in links:
            continue
        target, start, _, _ = links[old]
        if target in protected:
            raise ValueError(f"{day} {old} 与更名代码 {target} 同时持仓或委托")
        if old in bars and (target not in bars or bars[old] is not bars[target]):
            raise ValueError(f"{day} {old} 更名行情来源不符")
        prior, epoch, _ = identities.get(target, ("", None, None))
        if prior >= start and epoch and epoch != start:
            raise ValueError(f"{day} {target} 更名后出现另一发行人")
        verified.add(old)
    return verified
