# Sell the News

## Mac desktop app · 2.6.0

[Setup and data guide](desktop/README.md) · [Reversal and backtesting](desktop/docs/reversal/2.6.md) · [Frozen models](desktop/channels/models/) · [Research API](desktop/research/integrated/research_api.py)

Sell the News runs local market research, daily chart review and LEAN backtests on Apple Silicon Macs. The repository includes the V1.8 and V1.9 inference code, shared channel detector, six frozen model artifacts and a [SHA-256 manifest](desktop/channels/models/weights.json). Supply your own market history and provider credentials. Review databases, private labels and personalized adjustments stay on your device.

The [MIT license](LICENSE) covers the project's original code and frozen model weights. Third-party components and data remain subject to their respective licenses and terms. Model scores are experimental and do not predict a probability of profit.

## Why I Started This Project

I have always been skeptical of the notion that mathematical sophistication alone can guarantee consistent profits in financial markets.

Even investors who have conducted extensive research and built a compelling investment thesis remain exposed to a constant stream of new information throughout their holding period. An FOMC decision, an unexpected CPI or PPI reading, an earnings release from an industry peer, or a development in a company's underlying business can call into question the very assumptions on which an investment decision was made.

Financial markets are extraordinarily sensitive to information. Yet much of what determines how markets respond to new information remains difficult to quantify. How much of the news has already been priced in? What expectations are embedded in current valuations? How do investors interpret the same information under different market conditions?

A seemingly strong earnings report can trigger a sustained rally on one occasion and a sharp sell-off on another. Even under broadly comparable market conditions, similar fundamentals can give rise to markedly different price dynamics.

What makes financial markets particularly fascinating is that their participants are capable of learning, adapting, and anticipating one another's behavior. Once an empirical regularity is discovered, disseminated, and widely exploited, the resulting changes in investor behavior may gradually erode the very regularity that gave rise to them.

In a market that evolves from one moment to the next, it is difficult to imagine discovering a law as universal and enduring as Newton's law of gravitation.

I began this project with little expectation of uncovering a timeless formula for profitable trading. The questions that interest me run deeper. Why do certain empirical relationships hold during some periods and break down during others? Why does seemingly identical information elicit entirely different market reactions? Why do stock prices sometimes diverge so dramatically from the underlying businesses they represent?

**Ultimately, what I hope to do is make sense of the apparent disorder of financial markets.**

## Research Entries

- **Strategy 2 — US Equity Box Reversal & Structural Failure Early Warning**: Pre-registered protocol, causal F1–F6 factor ablations, walk-forward calibrated probability models, dollar-EV position sizing, unit/parity tests, empirical findings, and a standalone QuantConnect Cloud Python project. See [research/strategy2-box-reversal/README.md](research/strategy2-box-reversal/README.md) ([中文说明](research/strategy2-box-reversal/README.zh-CN.md)).
