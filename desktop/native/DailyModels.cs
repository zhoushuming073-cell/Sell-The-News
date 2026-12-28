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
        return cap > 0 ? Math.Min(sum, size*price*cap) : sum;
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

    public DailyFill(SecurityPortfolioManager portfolio, decimal bps, decimal loss, decimal profit, bool optimistic)
    {
        this.portfolio = portfolio;
        this.slip=bps/10000m; this.loss=loss; this.profit=profit; this.optimistic=optimistic;
    }

    // Apply bps to the actual native fill, never to the same session's later close.
    OrderEvent Price(Security asset, Order order, OrderEvent e)
    {
        if (e.Status != OrderStatus.Filled) return e;
        var qty=e.FillQuantity;
        var px=e.FillPrice * (1 + Math.Sign(qty)*slip);
        if (order is LimitOrder l)
            px = qty>0 ? Math.Min(px,l.LimitPrice) : Math.Max(px,l.LimitPrice);
        var commission=((DailyFee)asset.FeeModel).Cost(qty,px);
        if (asset.Holdings.Quantity+qty<0 || portfolio.Cash-Reserved < qty*px+commission)
        {
            e.FillQuantity=0; e.FillPrice=0; e.Status=OrderStatus.Invalid;
            e.Message="Insufficient settled cash or position at fill";
            return e;
        }
        e.FillPrice=px;
        e.OrderFee=new OrderFee(new CashAmount(commission,"USD"));
        return e;
    }

    public override OrderEvent MarketOnOpenFill(Security a,MarketOnOpenOrder o) =>
        Price(a,o,base.MarketOnOpenFill(a,o));
    public override OrderEvent MarketOnCloseFill(Security a,MarketOnCloseOrder o) =>
        Price(a,o,base.MarketOnCloseFill(a,o));
    public override OrderEvent LimitFill(Security a,LimitOrder o) =>
        Price(a,o,base.LimitFill(a,o));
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
