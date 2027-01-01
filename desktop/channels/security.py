"""Point-in-time roster classification. From the audited V7 universe filters."""

from functools import lru_cache
import re

NORMAL = {"common", "adr", "reit"}
# Priority is important. "Warrant to buy common stock" must never be a common share.
RULES = [
    (kind, re.compile(pattern, re.I))
    for kind, pattern in [
        (
            "test",
            r"\btest (issue|stock|security|symbol|only)\b|^test\b|\b(?:nasdaq|nyse) test\b",
        ),
        (
            "preferred",
            r"\b(?:pfd|pref(?:erred|erence)?|prfd|preferreds|perpetual|noncumulative|non-cumulative|cumulative redeemable)\b",
        ),
        ("warrant", r"\b(?:warrants?|wts?|wt exp|wts exp|wt expiring)\b"),
        (
            "right",
            r"\b(?:right(?:s)?(?: to| exp|$| for| entitl| distribut)|contingent value|cvr|contra)\b",
        ),
        (
            "unit",
            r"\b(?:units?|ut[s]? of beneficial|limited partner(?:ship)? interest|common limited partner|partnership interests?)\b",
        ),
        (
            "debt",
            r"\b(?:notes?|debentures?|bonds? due|senior unsecured|subordinated debt|capital securities|trust securities|secured debt|subordinated due|due 20[23456789]\d)\b|[0-9.]+\s*%",
        ),
        (
            "etp",
            r"\b(?:etfs?|etns?|etps?|exchange[ -]traded|exchange traded notes?|ishares|spdr|direxion|proshares|proshares trust|wisdomtree|vaneck|vanguard|powershares|ipath|etracs|velocityshares|graniteshares|global x|invesco db|ultrapro|ultrashort|teucrium|microsectors|adrhedged|yieldmax|defiance etfs|roundhill|leverage shares|market vectors|etfis|index tracking|rex shares)\b",
        ),
        (
            "fund",
            r"\b(?:funds?|closed[ -]?end|managed distributions?|income portfolio|municipal income|municipal bond|high yield|floating rate|muni(?:vest|yield|holdings|assets|value|income|bond|enhanced|intermediate)|tax[ -]?(?:free|exempt|advantaged)|taxable municipal|premium income|diversified dividend|buy[ -]write|strategic income|opportunit(?:y|ies) trust|dividend trust|fixed income|income trust|income term trust|income securities|strategic municipals|bond trust|total return|convertible securities|government securities|investment portfolio|master portfolio|portfolio trust|corporate income|s&p 500|commodity index|royalty trust|physical (?:gold|silver|bitcoin)|gold shares|bitcoin trust|ethereum trust)\b",
        ),
        (
            "fund",
            r"^(?:blackrock |nuveen |eaton vance |gabelli |guggenheim |john hancock |first trust |pimco |franklin (?:limited|universal|templeton)|cohen (?:&|and) steers |aberdeen |abrdn |mfs |pioneer (?:diversified|municipal|high|floating)|neuberger berman |dreyfus |voya |alliancebernstein |putnam |invesco (?:advantage|california|trust|municipal|high|quality|value)|virtus |western asset |tortoise |claymore |columbia seligman |doubleline |blackstone (?:strategic|senior|long)|pimco |brookfield (?:real assets|high))(?!(?:inc\.?|ltd\.?|plc|group inc\.?|financial inc\.?)\s*(?:common stock)?\s*$)",
        ),
        ("when_issued", r"\bwhen (?:issued|distributed)\b|\b[Ww]/[Ii]\b"),
        (
            "adr",
            r"\b(?:adrs?|adss?|american (?:sponsored )?deposit(?:o|a)ry|deposit(?:o|a)ry receipt|sponsored ads|sponsored depositary|depositary shares? (?:each )?(?:representing|eviden))\b",
        ),
        (
            "reit",
            r"\b(?:reits?|real estate investment trusts?|mortgage trust|realty trust|properties trust|hospitality trust|residential trust|industrial trust|property trust|apartment trust)\b",
        ),
        (
            "common",
            r"\b(?:common (?:stock|shares?|equity|st(?:k|ock)|voting)|ordinary (?:shares?|stock)|capital stock|subordinate voting shares?|limited voting shares?|class [a-d] stock|registered shares?|registry shares?|multiple voting shares?|common beneficial interest|shares of beneficial interest|non[- ]voting shares?|voting ordinary|ordinary registered|common shs|com (?:new|stk|cl|ser)|common$)\b",
        ),
    ]
]
CORP = re.compile(
    r"\b(?:incorporated|inc|corporation|corp|company|holdings?|limited|bank|ltd|plc|bancorp|bancshares|group|sa|co|n\.?v|s\.a|a/s|s\.p\.a|ag|s\.e|pbc)\b",
    re.I,
)
SUFFIX = re.compile(r"\.(?:PR\w*|WS\w*|W\w*|U\w*|R\w*|CVR\w*|WI\w*|WD\w*|UN\w*)$")


@lru_cache(None)
def decide(symbol, name, flag, industry, src, exchange=""):
    if flag in ("test", "etf"):
        return ("test" if flag == "test" else "etp", "high")
    if SUFFIX.search(symbol):
        suf = symbol.split(".")[-1]
        return (
            "preferred"
            if suf.startswith("PR")
            else "unit"
            if suf.startswith("U")
            else "when_issued"
            if suf.startswith(("WI", "WD"))
            else "warrant"
            if suf.startswith("W")
            else "right",
            "high",
        )
    if not name:
        return "unconfirmed", "unverified"
    if "Power Bonds" in name:
        return "debt", "high"
    clean = " ".join(name.replace("\u2019", "'").replace("\u2013", "-").split())
    if re.search(r"^Advance Auto Parts Inc\.?$", clean, re.I):
        return "common", "medium"
    if re.match(
        r"^WisdomTree(?: Investments)?[, ]+Inc\.?\s*(?:- )?(?:Common Stock)?$",
        clean,
        re.I,
    ):
        return "common", "high"
    if re.search(
        r"(?:^| )depositary (?:shs|shares) representing series [a-z]", clean, re.I
    ):
        return "preferred", "medium"
    if re.match(
        r"^(?:CVR Energy|Tortoise Acquisition Corp|Franklin Templeton|Voya Financial|American Vanguard|Preferred Bank|Virtus Investment Partners|Eaton Vance Corporation)\b",
        clean,
        re.I,
    ) and re.search(r"\bcommon stock\b", clean, re.I):
        return "common", "high"
    if clean.lower() == "eaton vance corporation":
        return "common", "medium"
    for kind, pattern in RULES:
        if pattern.search(clean):
            if kind == "common" and industry == "reit":
                return "reit", "medium"
            return kind, "high"
    if industry == "reit":
        return "reit", "medium"
    if re.search(
        r"\b(?:L\.?P\.?|M\.?L\.?P\.?|partners L\.?P\.?|L\.?L\.?C\.?)$", clean, re.I
    ):
        return "partnership", "medium"
    if exchange in ("ARCA", "BATS") and symbol != "CBOE":
        return "unconfirmed", "unverified"
    if CORP.search(clean) and (len(symbol) <= 4 or symbol.endswith((".A", ".B", ".C"))):
        return "common", "medium"
    return "unconfirmed", "unverified"


def board_kind(s, n, flag, r, src):
    if re.search(
        r"(?:\bM[. ]?L[. ]?P\b|\blimited partner(?:ship)?\b|\b(?:L[.]?P[.]?)(?: |$))",
        n,
        re.I,
    ) and not re.search("preferred|warrant", n, re.I):
        return "partnership", "high"
    if re.search(
        r"\b(?:ETF|ETN|ETP|exchange[- ]traded|[234]X (?:long|short|daily|bull|bear)|proshares|t-rex|direxion)\b",
        n,
        re.I,
    ):
        return "etp", "high"
    if re.search(
        r"\bclosed.end\b|investment company|publicly traded partnership", n, re.I
    ):
        return "fund", "high"
    return decide(s, n, flag, r, src)


@lru_cache(None)
def sec_kind(s, n):
    # SEC NSCC descriptions are truncated. Restrict positive cases to identifiable
    # share classes. An "Inc" suffix by itself is not sufficient for admission here.
    if re.search(
        r"\b(?:BANK MONTREAL (?:QUE|S-NETWORK)|UBS AG LONDON BRH|UBS AG LDN BR|EA SER TR|FIDELITY COVINGTON TR CRYPTO|EXCHANGE TRD CONC TR|SCHWAB STRATEGIC TR CRYPTO|VS TR -1X SHORT VIX|ET[FNPS]|DIREXION|PROSHARES|TR ADR|ISHARES|GRANITESHARES|PROSHRS|ISHRS|LEVERAGE SHS|T[- ]REX|YIELDMAX|TR SHS|SPDR|PROSHARE|TR II|ULTRAPRO|TRUST SH|FD TR|FD SERS|SHS TR|TR SER|TR ETF|VANECK|ROUNDHILL|DEF[IY]ANCE|INVESCO EXCH|MICROSECTORS|WISDOMTREE TR|GLOBAL X|FDS|ULTRA(SHORT|PRO)|AXS TR|STRATEGY SHS|TIDAL TR|SHORT DAILY|DAILY (?:[23]X|BULL|BEAR))\b",
        n,
        re.I,
    ):
        return "etp"
    kind, conf = decide(s, n, "", "", "sec")
    if kind not in NORMAL | {"unconfirmed"}:
        return kind
    if re.search(
        r"\b(?:WARR?N?TS?|WTS|WT|WS |WARR|WARRAN|WT S|PFD|PREF|PRFD|UNIT|UNITS|SERIES [A-Z] PREF|NOTE|BONDS?|DEB|DUE|CVR|RT|RTS|L P|LP|LTD PRTNR)\b",
        n,
    ):
        return "other"
    if re.search(
        r"\b(?:AD[SRS]|SPONSORED (?:AD|DEPO)|AMERN DEP|SPON ADR|DEPOSITARY)\b", n
    ):
        return "adr"
    if re.search(
        r"\b(?:COM(?:MON)?|ORD(?:INARY)? (?:SH|ST)|CL(?:ASS)? [ABCD]|(?:LTD|PLC|CORP|INC) (?:SHS|ORD)|REIT)\b",
        n,
    ) and not re.search(
        r"\b(?:TR|TRUST|FD|FUND|PRTNS|PTNRS|PARTNERS|PFD|LP|NTS|TRADED|SER(?:IES)? [A-Z]|ETF|ETN|PARTNR|TRS)\b",
        n,
    ):
        return "common"
    return "unconfirmed"
