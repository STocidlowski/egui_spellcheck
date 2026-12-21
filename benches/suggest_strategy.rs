//! Is spellbook's ngram fallback worth its cost?
//!
//! `Dictionary::suggest` runs edit-based suggestions first and only falls back to
//! the O(N) ngram wordlist scan when the edit pass produced no *high-quality*
//! result (`suggester.rs:205`, gated on `!hq_suggestions`). spellbook exposes
//! `Suggester::with_ngram_suggestions(false)`, so the fallback is already
//! switchable at runtime with no new dependency.
//!
//! This bench measures both sides of that switch: latency, and recall of the
//! ground-truth word. A speedup that loses recall is not a win, so both are
//! reported together.
#![expect(
    clippy::unwrap_used,
    reason = "benchmark harness: a bundled dictionary that fails to load should abort the run loudly"
)]
#![expect(
    clippy::arithmetic_side_effects,
    reason = "benchmark report: recall hit counters over a corpus of a few hundred samples cannot overflow"
)]
#![expect(
    clippy::as_conversions,
    clippy::cast_precision_loss,
    reason = "benchmark report: sample counts converted to f64 for percentages; they are far below 2^52"
)]
#![expect(
    clippy::print_stdout,
    reason = "benchmark report: the recall table is printed for the reader"
)]

use criterion::{
    Criterion,
    criterion_group,
    criterion_main,
};
use spellbook::Dictionary;
use std::{
    hint::black_box,
    sync::atomic::{
        AtomicUsize,
        Ordering,
    },
};

mod common;
use common::{
    Sample,
    assert_dictionaries_sane,
    build_corpus,
    dic_words,
};

/// Count how often each path actually fires, so the latency numbers can be read
/// against the real fallback rate instead of an assumed one.
static NGRAM_FALLBACKS: AtomicUsize = AtomicUsize::new(0);
static TOTAL_LOOKUPS: AtomicUsize = AtomicUsize::new(0);

fn suggest_edit_only(dict: &Dictionary, word: &str, out: &mut Vec<String>) {
    dict.suggester().with_ngram_suggestions(false).suggest(word, out);
}

/// Recall of `truth` within the top `k` suggestions, case-insensitively (the
/// context menu shows 8 entries, so top-8 is the number that matters).
fn hit_in(sugg: &[String], truth: &str, k: usize) -> bool {
    sugg.iter().take(k).any(|s| s.eq_ignore_ascii_case(truth))
}

fn bench_latency(c: &mut Criterion) {
    const PER_CELL: usize = 3;
    assert_dictionaries_sane();
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let medical = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
    let en_words = dic_words(common::EN_US_DIC);
    let med_words = dic_words(common::MEDICAL_DIC);

    let en_corpus = build_corpus(&en_words, PER_CELL, 0xD4);
    let med_corpus = build_corpus(&med_words, PER_CELL, 0xE5);

    let mut group = c.benchmark_group("suggest_strategy");
    group.sample_size(10);
    group.measurement_time(std::time::Duration::from_secs(5));

    for (name, dict, corpus) in [("en_US", &base, &en_corpus), ("medical", &medical, &med_corpus)] {
        let words: Vec<&str> = corpus.iter().map(|s| s.typo.as_str()).collect();
        group.bench_function(format!("{name}/ngram_on_default"), |b| {
            b.iter(|| {
                let mut out = Vec::new();
                for w in &words {
                    dict.suggest(black_box(w), &mut out);
                }
                black_box(out.len())
            });
        });
        group.bench_function(format!("{name}/ngram_off"), |b| {
            b.iter(|| {
                let mut out = Vec::new();
                for w in &words {
                    suggest_edit_only(dict, black_box(w), &mut out);
                }
                black_box(out.len())
            });
        });
    }
    group.finish();
}

/// Recall is not a timing quantity, so it is computed once and printed rather
/// than fed to criterion. Each cell reports top-1 / top-8 hit rate for both
/// strategies on the same corpus.
fn report_recall() {
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let medical = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();

    println!("\n=== recall (top-8, case-insensitive) ===");
    println!(
        "{:<10} {:<14} {:>10} {:>10} {:>10} {:>10}",
        "dict", "class", "on@1", "on@8", "off@1", "off@8"
    );

    for (name, dict, dic, seed) in [
        ("en_US", &base, common::EN_US_DIC, 0x1234),
        ("medical", &medical, common::MEDICAL_DIC, 0x5678),
    ] {
        let words = dic_words(dic);
        let corpus: Vec<Sample> = build_corpus(&words, 25, seed);
        for &class in &common::TYPO_CLASSES {
            let cell: Vec<&Sample> = corpus.iter().filter(|s| s.class == class).collect();
            if cell.is_empty() {
                continue;
            }
            let mut on1 = 0;
            let mut on8 = 0;
            let mut off1 = 0;
            let mut off8 = 0;
            let mut ngram_fired = 0;
            for s in &cell {
                let mut on = Vec::new();
                dict.suggest(&s.typo, &mut on);
                let mut off = Vec::new();
                suggest_edit_only(dict, &s.typo, &mut off);
                // "ngram fired" == the two strategies disagreed, i.e. the edit
                // pass found nothing high-quality.
                if on.len() != off.len() {
                    ngram_fired += 1;
                }
                on1 += usize::from(hit_in(&on, &s.truth, 1));
                on8 += usize::from(hit_in(&on, &s.truth, 8));
                off1 += usize::from(hit_in(&off, &s.truth, 1));
                off8 += usize::from(hit_in(&off, &s.truth, 8));
                TOTAL_LOOKUPS.fetch_add(1, Ordering::Relaxed);
            }
            NGRAM_FALLBACKS.fetch_add(ngram_fired, Ordering::Relaxed);
            let n = cell.len();
            println!(
                "{:<10} {:<14} {:>9.1}% {:>9.1}% {:>9.1}% {:>9.1}%   (ngram fired {}/{})",
                name,
                class,
                100.0 * on1 as f64 / n as f64,
                100.0 * on8 as f64 / n as f64,
                100.0 * off1 as f64 / n as f64,
                100.0 * off8 as f64 / n as f64,
                ngram_fired,
                n
            );
        }
    }
    println!(
        "ngram fallback fired on {} of {} lookups ({:.1}%)",
        NGRAM_FALLBACKS.load(Ordering::Relaxed),
        TOTAL_LOOKUPS.load(Ordering::Relaxed),
        100.0 * NGRAM_FALLBACKS.load(Ordering::Relaxed) as f64 / TOTAL_LOOKUPS.load(Ordering::Relaxed).max(1) as f64
    );
}

criterion_group!(benches, bench_latency);
criterion_main!(benches, report_recall);
