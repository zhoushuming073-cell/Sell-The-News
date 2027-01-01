use super::*;
use duckdb::Connection;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Instant;
static SEQ: AtomicUsize = AtomicUsize::new(0);
struct Fixture(PathBuf);
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
impl Fixture {
    fn new(sql: &str) -> Self {
        let root = std::env::temp_dir().join(format!(
            "测试 行情 {}-{}",
            std::process::id(),
            SEQ.fetch_add(1, Ordering::Relaxed)
        ));
        let part = root.join("parquet/daily_bars_raw/year=2024");
        fs::create_dir_all(&part).unwrap();
        if !sql.is_empty() {
            Connection::open_in_memory()
                .unwrap()
                .execute_batch(&format!(
                    "COPY ({sql}) TO '{}/data_0.parquet' (FORMAT PARQUET)",
                    part.display()
                ))
                .unwrap();
        }
        Self(root)
    }
    fn src(&self) -> Source {
        Source::locate(&self.0).unwrap()
    }
}
const SAMPLE:&str="SELECT 'ABC' AS symbol, t::DATE trade_date,o AS open,h AS high,l AS low,c AS close,v AS volume,'sip' feed,'raw' adjustment,rev ingested_at FROM (VALUES
 ('2024-01-26',9,10,8,10,10,1),
 ('2024-01-30',10,12,9,11,0,1),
 ('2024-01-31',11,13,10,12,20,1),
 ('2024-01-31',11,14,10,13,21,2),
 ('2024-02-01',12,10,9,13,80,1),
 ('2024-02-02',13,999,12,900,1000,1),
 ('2024-07-03',10,12,9,11,12,1),
 ('2024-07-05',11,16,10,15,15,1)) AS x(t,o,h,l,c,v,rev)";
#[test]
fn empty_and_missing_columns() {
    assert!(Source::locate(&Fixture::new("").0).is_err());
    assert!(Fixture::new("SELECT 'X' as symbol")
        .src()
        .catalog()
        .is_err());
    assert!(Fixture::new(&format!("{SAMPLE} LIMIT 0"))
        .src()
        .catalog()
        .is_err());
}
#[test]
fn switch_and_stale_guard() {
    let a = Fixture::new(SAMPLE);
    let b = Fixture::new(&SAMPLE.replace("ABC", "XYZ"));
    let sa = a.src();
    assert_eq!(sa.catalog().unwrap().symbols, ["ABC"]);
    assert_eq!(b.src().catalog().unwrap().symbols, ["XYZ"]);
    fs::create_dir(a.0.join("parquet/.tmp_daily_bars_raw")).unwrap();
    assert!(sa.check().is_err());
}
#[test]
fn catalog_rejects_mixed_or_missing_adjustments_and_preserves_feed_labels() {
    let good = Fixture::new(SAMPLE);
    let catalog = good.src().catalog().unwrap();
    assert_eq!(catalog.modes[0].rows, 8);
    assert_eq!(catalog.modes[0].feed, "SIP");
    assert_eq!(catalog.modes[0].first, "2024-01-26");
    assert_eq!(catalog.latest, "2024-07-05");
    let mixed = Fixture::new(&SAMPLE.replace(
        "'sip' feed",
        "CASE WHEN rev=2 THEN 'iex' ELSE 'sip' END feed",
    ));
    assert_eq!(mixed.src().catalog().unwrap().modes[0].feed, "混合来源");
    for bad in [
        "'split'",
        "CASE WHEN rev=2 THEN 'split' ELSE 'raw' END",
        "CASE WHEN rev=2 THEN NULL ELSE 'raw' END",
        "NULL::VARCHAR",
    ] {
        let invalid =
            Fixture::new(&SAMPLE.replace("'raw' adjustment", &format!("{bad} adjustment")));
        assert!(invalid.src().catalog().is_err(), "{bad}");
    }
    let incorrect_date = Fixture::new(&SAMPLE.replace("t::DATE trade_date", "t trade_date"));
    assert!(incorrect_date.src().catalog().is_err());
}
#[test]
fn replay_and_quotes() {
    let f = Fixture::new(SAMPLE);
    let s = f.src();
    let d = s.dataset("raw").unwrap();
    let wed = "2024-01-31";
    let w = d.bars("ABC", Period::Week, wed, None, 1).unwrap();
    assert_eq!(
        (
            w[0].open,
            w[0].high,
            w[0].low,
            w[0].close,
            w[0].volume,
            w[0].days
        ),
        (10., 14., 9., 13., 21, 2)
    );
    let q = d.quotes(&["ABC".into()], wed).unwrap();
    assert_eq!((q[0].close, q[0].previous), (13., Some(11.)));
    assert_eq!(d.step("ABC", Period::Day, wed, true).unwrap(), "2024-02-02");
    let full = d.bars("ABC", Period::Week, "2024-02-02", None, 1).unwrap();
    assert_eq!((full[0].high, full[0].volume), (999., 1021));
    assert_eq!(
        d.step("ABC", Period::Week, wed, false).unwrap(),
        "2024-01-26"
    );
}
#[test]
fn gaps_zero_invalid_duplicate_and_paging() {
    let f = Fixture::new(SAMPLE);
    let s = f.src();
    let d = s.dataset("raw").unwrap();
    let end = "2024-07-06";
    let all = d.bars("ABC", Period::Day, end, None, 50).unwrap();
    assert_eq!(all.len(), 6);
    assert_eq!(all[1].volume, 0);
    let w = d.bars("ABC", Period::Week, end, None, 50).unwrap();
    assert_eq!(w.len(), 3);
    assert_eq!(w[2].days, 2);
    assert_eq!(w[2].time, "2024-07-05");
    let m = d
        .bars("ABC", Period::Month, end, Some("2024-02-02"), 1)
        .unwrap();
    assert_eq!((m[0].open, m[0].close, m[0].volume), (9., 13., 31));
    let a = d.audit().unwrap();
    assert_eq!((a.invalid, a.duplicates), (1, 1));
    assert!(d
        .bars("' OR true --", Period::Day, end, None, 5)
        .unwrap()
        .is_empty());
}
#[test]
#[ignore]
fn local_sample() {
    let t = Instant::now();
    let s = Source::locate(&PathBuf::from(std::env::var("MARKET_ROOT").unwrap())).unwrap();
    let cat = s.catalog().unwrap();
    println!("catalog {} {:?}", cat.symbols.len(), t.elapsed());
    for mode in &cat.modes {
        let d = s.dataset(&mode.mode).unwrap();
        for name in ["AAPL", "MSFT", "NVDA"] {
            for period in [Period::Day, Period::Week, Period::Month] {
                let ts = Instant::now();
                let end = if matches!(period, Period::Month) {
                    "2026-11-30"
                } else {
                    "2026-11-27"
                };
                let b = d.bars(name, period, end, None, 200).unwrap();
                println!(
                    "CHECK {} {name} {period:?} {}",
                    mode.mode,
                    serde_json::to_string(b.last().unwrap()).unwrap()
                );
                println!(
                    "{} {name} {period:?} {:?} {:?}",
                    mode.mode,
                    b.last().unwrap(),
                    ts.elapsed()
                );
            }
        }
    }
}
