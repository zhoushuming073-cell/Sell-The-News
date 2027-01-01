// LEAN plug-ins for the Lab daily-bar commission and risk settings.
// The LEAN brokerage owns order status, split handling, settlement and positions.
using System;
using QuantConnect;
using QuantConnect.Data.Market;
using QuantConnect.Orders;
using QuantConnect.Orders.Fees;
using QuantConnect.Orders.Fills;
using QuantConnect.Securities;

namespace SellTheNews;

public sealed class DailyFee : FeeModel
{
    readonly decimal flat, perShare, rate, minimum, cap;
    public DailyFee(decimal flat, decimal share, decimal bps, decimal minimum, decimal cap)
    {
        this.flat=flat; perShare=share; rate=bps/10000m; this.minimum=minimum; this.cap=cap;
    }

    public decimal Cost(decimal quantity, decimal price)
    {
        var size = Math.Abs(quantity);
        var sum = Math.Max(minimum, flat + size*(perShare + price*rate));
        // feeCap is stored as a percentage in the validated config.
        return cap > 0 ? Math.Min(sum, size*price*cap/100m) : sum;
    }

    public override OrderFee GetOrderFee(OrderFeeParameters p) =>
        new(new CashAmount(Cost(p.Order.Quantity, p.Security.Price), "USD"));
}

public sealed class DailyFill : EquityFillModel
{
    readonly decimal slip, loss, profit;
    readonly bool optimistic;
    readonly SecurityPortfolioManager portfolio;
    public decimal Reserved {get; set;}
    // Properties belong to one security only. No state is shared across runs.
    public int OpeningDay {get; set;}
    public string OpeningMiss {get; private set;} = "";
    public decimal OpeningDividend {get; set;}
    public decimal LastOpenLimit {get; private set;}
    public int BracketDay {get; set;}
    public bool NewPosition {get; set;}
    public bool Expiring {get; set;}
    public bool Overdue {get; set;}
    public decimal Midpoint {get; set;}
    public decimal LastSlippage {get; private set;}

    public DailyFill(SecurityPortfolioManager portfolio, decimal bps, decimal loss, decimal profit, bool optimistic)
    {
        this.portfolio = portfolio;
        this.slip=bps/10000m; this.loss=loss; this.profit=profit; this.optimistic=optimistic;
    }

    // Apply bps to the actual native fill, never to the same session's later close.
    OrderEvent Price(Security asset, Order order, OrderEvent e, decimal floor=0, decimal cap=0)
    {
        if (e.Status != OrderStatus.Filled) return e;
        var qty=e.FillQuantity;
        var px=e.FillPrice * (1 + Math.Sign(qty)*slip);
        if (order is LimitOrder l)
            px = qty>0 ? Math.Min(px,l.LimitPrice) : Math.Max(px,l.LimitPrice);
        if (floor>0) px = Math.Max(px, floor);
        if (cap>0) px = Math.Min(px, cap);
        var commission=((DailyFee)asset.FeeModel).Cost(qty,px);
        if (asset.Holdings.Quantity+qty<0 || portfolio.Cash-Reserved < qty*px+commission)
        {
            e.FillQuantity=0; e.FillPrice=0; e.Status=OrderStatus.Invalid;
            e.Message="Insufficient settled cash or position at fill";
            return e;
        }
        LastSlippage = Math.Abs(qty*(px-e.FillPrice));
        e.FillPrice=px;
        e.OrderFee=new OrderFee(new CashAmount(commission,"USD"));
        return e;
    }

    public override OrderEvent MarketOnOpenFill(Security a,MarketOnOpenOrder o) =>
        Price(a,o,base.MarketOnOpenFill(a,o));
    public override OrderEvent MarketOnCloseFill(Security a,MarketOnCloseOrder o) =>
        Price(a,o,base.MarketOnCloseFill(a,o));
    static bool Eligible(Order o, Security a, TradeBar b, int stamp)
    {
        if (o.Status is OrderStatus.Canceled or OrderStatus.CancelPending or
            OrderStatus.Filled or OrderStatus.Invalid || b == null ||
            b.Volume<=0 || b.IsFillForward || b.EndTime.Date!=a.LocalTime.Date) return false;
        var d=b.EndTime;
        return stamp==(d.Year*10000+d.Month*100+d.Day);
    }

    public void Opening(int day)
    {
        OpeningDay=day;
        OpeningDividend=LastOpenLimit=0;
        OpeningMiss="no_quote";
    }

    // A pre-submitted, auction-only buy limit. Never check a later intraday low
    // and never roll a missed auction forward, including halts and stale quotes.
    public override OrderEvent LimitFill(Security a,LimitOrder o)
    {
        if (!o.Tag.StartsWith("lab-auction:",StringComparison.Ordinal))
            return Price(a,o,base.LimitFill(a,o));
        var e=new OrderEvent(o,a.LocalTime.ConvertToUtc(a.Exchange.TimeZone),OrderFee.Zero);
        var bar=a.Cache.GetData<TradeBar>();
        if (!Eligible(o,a,bar,OpeningDay) || o.Quantity<=0 ||
            bar.Time.ConvertToUtc(a.Exchange.TimeZone)<o.Time) return e;
        // LEAN already adjusts open orders for splits. Apply only dividends
        // actually reported before this auction, never a future factor.
        var limit=o.LimitPrice-OpeningDividend;
        LastOpenLimit=limit;
        if (limit<=0 || bar.Open>limit)
        {
            OpeningMiss="above_limit";
            return e;
        }
        OpeningMiss="";
        e.FillPrice=bar.Open;
        e.FillQuantity=o.Quantity;
        e.Status=OrderStatus.Filled;
        e.Message="auction:open";
        return Price(a,o,e,cap:limit);
    }

    static decimal SellLimit(decimal price)
    {
        var scale=price>=1m ? 100m : 10000m;
        return Math.Ceiling(price*scale)/scale;
    }

    // The strategy has no intraday callback. The pre-declared bracket is
    // evaluated by LEAN against the daily bar before strategy code sees it.
    // For a fresh opening fill the child is NOT in that same opening auction.
    public override OrderEvent MarketFill(Security a,MarketOrder o)
    {
        if (!o.Tag.StartsWith("lab-bracket:",StringComparison.Ordinal))
            return Price(a,o,base.MarketFill(a,o));
        var e=new OrderEvent(o,a.LocalTime.ConvertToUtc(a.Exchange.TimeZone),OrderFee.Zero);
        var bar=a.Cache.GetData<TradeBar>();
        if (!Eligible(o,a,bar,BracketDay) || o.Quantity>=0 ||
            -o.Quantity!=a.Holdings.Quantity || a.Holdings.Quantity<=0) return e;
        var basis=a.Holdings.AveragePrice;
        var low=basis*(1-loss);
        bool middle=Midpoint>0 && (profit==0 || Midpoint<=basis*(1+profit));
        var high=SellLimit(middle ? Midpoint : profit>0 ? basis*(1+profit) : 0);
        var down=loss>0 && bar.Low<=low;
        var up=high>0 && bar.High>=high;
        if (NewPosition && bar.Open>=high && bar.High==bar.Open && bar.Close<high) up=false;
        var gapDown=!NewPosition && down && bar.Open<=low;
        var gapUp=!NewPosition && up && bar.Open>=high;
        if (!down && !up && !Expiring && !Overdue) return e;
        bool atLimit=false;
        if (Overdue)
        {
            e.FillPrice=bar.Open;
            e.Message="timeout:gap";
        }
        else if (!down && !up)
        {
            e.FillPrice=bar.Close;
            e.Message="timeout:close";
        }
        else
        {
            var gap=gapDown || gapUp;
            var stop=gap ? gapDown : down && (!up || !optimistic);
            atLimit=!stop;
            // When the user explicitly allows entry above the midpoint, the
            // first post-auction sell cannot print below the session's low.
            e.FillPrice=gap ? bar.Open : stop ? Math.Min(bar.Open,low) : Math.Max(bar.Low,high);
            e.Message=(stop ? "stop" : middle ? "mid" : "take") +
                (gap ? ":gap" : down && up ? ":ambiguous" : ":range");
        }
        e.FillQuantity=o.Quantity;
        e.Status=OrderStatus.Filled;
        return Price(a,o,e,floor:atLimit ? high : 0m);
    }
    public override OrderEvent StopMarketFill(Security a,StopMarketOrder o)
    {
        if (!o.Tag.StartsWith("lab-guard:",StringComparison.Ordinal))
            return Price(a,o,base.StopMarketFill(a,o));
        var e=new OrderEvent(o,a.LocalTime.ConvertToUtc(a.Exchange.TimeZone),OrderFee.Zero);
        var bar=a.Cache.GetData<TradeBar>();
        if (bar==null || bar.Volume<=0 || bar.IsFillForward || o.Status==OrderStatus.Canceled ||
            bar.EndTime.Date!=a.LocalTime.Date || a.Holdings.Quantity<=0 ||
            bar.EndTime.ConvertToUtc(a.Exchange.TimeZone)<=o.Time) return e;
        var basis=a.Holdings.AveragePrice;
        var low=basis*(1-loss);
        var high=basis*(1+profit);
        var gapDown=loss>0 && bar.Open<=low;
        var gapUp=profit>0 && bar.Open>=high;
        var down=loss>0 && bar.Low<=low;
        var up=profit>0 && bar.High>=high;
        if (!down && !up) return e;
        var gap=gapDown || gapUp;
        var useStop=gap ? gapDown : down && (!up || !optimistic);
        e.FillPrice=gap ? bar.Open : useStop ? low : high;
        e.FillQuantity=-a.Holdings.Quantity;
        e.Status=OrderStatus.Filled;
        e.Message=(useStop ? "stop":"take") + (gap ? ":gap" : down && up ? ":ambiguous" : "");
        return Price(a,o,e);
    }
}
