use crate::source::{marks, Dataset, Result};
use chrono::NaiveDate;
use serde::{Deserialize, Serialize};

// Skip invalid prices before choosing one deterministic valid revision per day.
const VALID: &str = "symbol IS NOT NULL AND symbol<>'' AND trade_date IS NOT NULL
 AND isfinite(open) AND isfinite(high) AND isfinite(low) AND isfinite(close)
 AND low>0 AND high>=greatest(open,close) AND low<=least(open,close)
 AND volume>=0 AND isfinite(volume)";
const UNIQUE: &str = "QUALIFY row_number() OVER (PARTITION BY symbol,trade_date
 ORDER BY ingested_at DESC NULLS LAST,feed,open,high,low,close,volume)=1";

#[derive(Deserialize, Clone, Copy, Debug)]
#[serde(rename_all = "lowercase")]
pub enum Period {
    Day,
    Week,
    Month,
}
impl Period {
    fn unit(self) -> &'static str {
        match self {
            Self::Day => "day",
            Self::Week => "week",
            Self::Month => "month",
        }
    }
}
#[derive(Serialize, Debug)]
pub struct Bar {
    pub time: String,
    pub open: f64,
    pub high: f64,
    pub low: f64,
    pub close: f64,
    pub volume: i64,
    pub days: i64,
}
#[derive(Serialize, Debug)]
pub struct Quote {
    pub symbol: String,
    pub time: String,
    pub close: f64,
    pub previous: Option<f64>,
}
#[derive(Serialize, Debug)]
pub struct Audit {
    pub invalid: i64,
    pub duplicates: i64,
}
fn date(d: &str) -> Result<&str> {
    if NaiveDate::parse_from_str(d, "%Y-%m-%d").is_err() || d.len() != 10 {
        Err("请输入有效日期".into())
    } else {
        Ok(d)
    }
}
impl Dataset {
    pub fn bars(
        &self,
        symbol: &str,
        period: Period,
        until: &str,
        before: Option<&str>,
        limit: usize,
    ) -> Result<Vec<Bar>> {
        let unit = period.unit();
        let mut params = vec![symbol, date(until)?];
        let older = if let Some(t) = before {
            params.push(date(t)?);
            format!("AND trade_date < date_trunc('{unit}',?::DATE)")
        } else {
            String::new()
        };
        let limit = limit.clamp(1, 512);
        // Truncation precedes deduplication, aggregation and LIMIT. Never split a bucket.
        let sql = format!(
            "WITH daily AS (
      SELECT * FROM @bars WHERE symbol=? AND trade_date<=?::DATE {older} AND {VALID} {UNIQUE})
      SELECT max(trade_date)::VARCHAR,arg_min(open,trade_date)::DOUBLE,max(high)::DOUBLE,
      min(low)::DOUBLE,arg_max(close,trade_date)::DOUBLE,sum(volume)::BIGINT,count(*)
      FROM daily GROUP BY date_trunc('{unit}',trade_date)
      ORDER BY max(trade_date) DESC LIMIT {limit}"
        );
        let mut rows = self.query(&sql, &params, |r| {
            Ok(Bar {
                time: r.get(0)?,
                open: r.get(1)?,
                high: r.get(2)?,
                low: r.get(3)?,
                close: r.get(4)?,
                volume: r.get(5)?,
                days: r.get(6)?,
            })
        })?;
        rows.reverse();
        Ok(rows)
    }
    pub fn quotes(&self, symbols: &[String], until: &str) -> Result<Vec<Quote>> {
        if symbols.is_empty() {
            return Ok(vec![]);
        }
        if symbols.len() > 512 {
            return Err("自选最多 512 只".into());
        }
        let mut args = symbols.iter().map(String::as_str).collect::<Vec<_>>();
        args.push(date(until)?);
        let sql=format!("WITH daily AS (SELECT * FROM @bars WHERE symbol IN ({}) AND trade_date<=?::DATE AND {VALID} {UNIQUE})
     SELECT symbol,trade_date::VARCHAR,close::DOUBLE,lag(close::DOUBLE) OVER(PARTITION BY symbol ORDER BY trade_date)
     FROM daily QUALIFY row_number() OVER(PARTITION BY symbol ORDER BY trade_date DESC)=1",marks(symbols.len()));
        self.query(&sql, &args, |r| {
            Ok(Quote {
                symbol: r.get(0)?,
                time: r.get(1)?,
                close: r.get(2)?,
                previous: r.get(3)?,
            })
        })
    }
    pub fn step(&self, symbol: &str, period: Period, at: &str, forward: bool) -> Result<String> {
        let unit = period.unit();
        let (filter, order) = if forward {
            ("trade_date > ?::DATE".into(), "ASC")
        } else {
            (
                format!("trade_date < date_trunc('{unit}', ?::DATE)"),
                "DESC",
            )
        };
        let sql = format!(
            "SELECT max(trade_date)::VARCHAR FROM @bars WHERE symbol=? AND {filter} AND {VALID}
     GROUP BY date_trunc('{unit}',trade_date) ORDER BY max(trade_date) {order} LIMIT 1"
        );
        self.query(&sql, &[symbol, date(at)?], |r| r.get(0))?
            .pop()
            .ok_or("已到可用数据边界".into())
    }
    pub fn audit(&self) -> Result<Audit> {
        // Keep the distinct key set bounded by checking one trading year at a time.
        let years = self.query(
            "SELECT DISTINCT year(trade_date)::VARCHAR FROM @bars WHERE trade_date IS NOT NULL",
            &[],
            |r| r.get::<_, String>(0),
        )?;
        let invalid = self.query(
            &format!("SELECT count(*) FROM @bars WHERE ({VALID}) IS NOT TRUE"),
            &[],
            |r| r.get::<_, i64>(0),
        )?[0];
        let mut duplicates = 0;
        for year in years {
            let sql="SELECT count(*)-count(DISTINCT(symbol,trade_date)) FROM @bars WHERE trade_date BETWEEN ?::DATE AND ?::DATE";
            duplicates += self.query(
                sql,
                &[&format!("{year}-01-01"), &format!("{year}-12-31")],
                |r| r.get::<_, i64>(0),
            )?[0];
        }
        Ok(Audit {
            invalid,
            duplicates,
        })
    }
}
