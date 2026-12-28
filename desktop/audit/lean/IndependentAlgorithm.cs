using System;
using System.IO;
using System.Linq;
using System.Globalization;
using System.Collections.Generic;
using QuantConnect;
using QuantConnect.Algorithm;
using QuantConnect.Data;
using QuantConnect.Orders;
using QuantConnect.Orders.Fees;
using QuantConnect.Orders.Slippage;
using QuantConnect.Securities;

// Independent signal implementation. LEAN owns the data feed, actions, fills, and portfolio.
public class IndependentAlgorithm : QCAlgorithm
{
    private Symbol symbol;
    private readonly Queue<decimal> history = new();
    private readonly string scenario = Environment.GetEnvironmentVariable("AUDIT_CASE");
    private void LogCsv(string file, FormattableString line) =>
        File.AppendAllText(scenario + "." + file + ".csv", line.ToString(CultureInfo.InvariantCulture) + "\n");

    public override void Initialize()
    {
        SetStartDate(2022, 1, 1);
        SetEndDate(2025, 12, 31);
        SetCash(100000);
        Settings.DailyPreciseEndTime = true;
        var security = AddEquity(scenario=="split" ? "NVDA" : "SPY", Resolution.Daily,
            fillForward:false, leverage:1, dataNormalizationMode:DataNormalizationMode.Raw);
        symbol = security.Symbol;
        security.SetFeeModel(new ConstantFeeModel(scenario=="fee" ? 1m : 0m));
        security.SetSlippageModel(new NullSlippageModel());
        security.SetSettlementModel(new ImmediateSettlementModel());
        SetRiskFreeInterestRateModel(new ConstantRiskFreeRateInterestRateModel(0m));
        SetBenchmark(_ => 1m); // Daily-only test. Compare risk statistics separately from the cash ledger.
    }

    public override void OnData(Slice data)
    {
        if(data.Dividends.TryGetValue(symbol, out var div))
            LogCsv("actions",$"{Time:yyyy-MM-dd},dividend,{div.Distribution}");
        if(data.Splits.TryGetValue(symbol,out var split))
            LogCsv("actions",$"{Time:yyyy-MM-dd},split,{split.SplitFactor},{split.Type}");
        if(!data.Bars.TryGetValue(symbol, out var bar) || bar.IsFillForward) return;
        var price = bar.Close;
        var qty = Portfolio[symbol].Quantity;
        var nav = Portfolio.TotalPortfolioValue;
        LogCsv("daily",$"{bar.Time:yyyy-MM-dd},{price},{qty},{Portfolio.Cash},{nav}");
        var hold = scenario=="hold" || scenario=="split";
        var box = scenario=="box";
        var window = hold ? 1 : box ? 20 : 40;
        history.Enqueue(price);
        if(history.Count>window) history.Dequeue();
        if(history.Count<window) return;
        bool enter=true, exit=false;
        if(box)
        {
            var range=history.Max()-history.Min();
            if(range==0) return;
            var rank=(price-history.Min())/range;
            enter=rank<=.15m;
            exit=rank>=.60m;
        }
        else if(!hold)
        {
            enter=history.Skip(30).Average()>history.Average();
            exit=!enter;
        }
        var target=decimal.Floor(nav*(hold?.95m:box?.8m:.90m)/price);
        var delta=qty==0 && enter ? target : exit ? -qty : 0;
        if(delta!=0) MarketOnOpenOrder(symbol,delta,tag:bar.Time.ToString("yyyy-MM-dd"));
    }

    public override void OnOrderEvent(OrderEvent e)
    {
        if(e.Status==OrderStatus.Filled)
            LogCsv("fills",$"{Transactions.GetOrderById(e.OrderId).Tag},{Time:yyyy-MM-dd},{e.FillQuantity},{e.FillPrice},{e.OrderFee.Value.Amount},{Portfolio.Cash}");
        else if(e.Status==OrderStatus.Invalid || e.Status==OrderStatus.Canceled)
            LogCsv("invalid",$"{Time:yyyy-MM-dd},{e.Status},{e.Message}");
    }
}
