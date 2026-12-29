# Sell the News

## Portable research API · v1

[新版客户端接入指南](desktop/docs/research-api.md) · [完整输入示例](desktop/examples/research-v1.json) · [独立 Python 入口](desktop/research/research_api.py)

This branch adds a desktop-independent snapshot API for company valuation, consensus data, premarket conditions, peer and supply-chain analysis, and daily evidence scores. The reference workbench is optional. Scores are experimental and have no verified trading performance.

## Mac desktop app

[Sell the News 0.6.0](desktop/) reads local US equity data for charting, historical replay, and backtesting with QuantConnect LEAN. It supports 5, 15, 30, and 60-minute charts alongside daily, weekly, and monthly views.

The repository contains the source and build scripts for Apple Silicon Macs. Supply your own Parquet data. See the [setup and data format guide](desktop/README.md) and the [strategy guide](desktop/docs/strategy.md) (both in Chinese).

## Why I Started This Project

I have always been skeptical of the notion that mathematical sophistication alone can guarantee consistent profits in financial markets.

Even investors who have conducted extensive research and built a compelling investment thesis remain exposed to a constant stream of new information throughout their holding period. An FOMC decision, an unexpected CPI or PPI reading, an earnings release from an industry peer, or a development in a company's underlying business can call into question the very assumptions on which an investment decision was made.

Financial markets are extraordinarily sensitive to information. Yet much of what determines how markets respond to new information remains difficult to quantify. How much of the news has already been priced in? What expectations are embedded in current valuations? How do investors interpret the same information under different market conditions?

A seemingly strong earnings report can trigger a sustained rally on one occasion and a sharp sell-off on another. Even under broadly comparable market conditions, similar fundamentals can give rise to markedly different price dynamics.

What makes financial markets particularly fascinating is that their participants are capable of learning, adapting, and anticipating one another's behavior. Once an empirical regularity is discovered, disseminated, and widely exploited, the resulting changes in investor behavior may gradually erode the very regularity that gave rise to them.

In a market that evolves from one moment to the next, it is difficult to imagine discovering a law as universal and enduring as Newton's law of gravitation.

I began this project with little expectation of uncovering a timeless formula for profitable trading. The questions that interest me run deeper. Why do certain empirical relationships hold during some periods and break down during others? Why does seemingly identical information elicit entirely different market reactions? Why do stock prices sometimes diverge so dramatically from the underlying businesses they represent?

**Ultimately, what I hope to do is make sense of the apparent disorder of financial markets.**
