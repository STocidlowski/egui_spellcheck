//! Latency and memory baseline for the spell-checking hot paths.
//!
//! Run with:
//! ```text
//! cargo bench --bench spellcheck -- --sample-size 20
//! cargo bench --bench spellcheck --features medical-en -- --sample-size 20
//! ```
//!
//! ## Why this file exists
//!
//! `suggest` was measured at ~226 ms median / ~1.5 s p99 in a standalone
//! harness and nobody noticed, because the crate had **no `[[bench]]` targets**
//! and `suggest` is only called from the right-click context menu — a path no
//! test exercised for cost. These benchmarks pin the numbers down so a
//! regression shows up as a diff instead of as a frozen UI.
//!
//! ## Reading the output
//!
//! * `check/*` — `Dictionary::check`, the per-word lookup the debounced background pass runs over
//!   the whole buffer. Expected: microseconds.
//! * `suggest/*` — `Dictionary::suggest`, the context-menu path. Expected: *hundreds of
//!   milliseconds*, because spellbook's ngram fallback does a full O(N) wordlist scan plus affix
//!   expansion of the top 100 stems (`spellbook/src/suggester/ngram.rs:82`).
//! * `load/*` — one-time `Dictionary::new` parse cost. This is what `prewarm()` hides from the
//!   first frame; on WASM (no worker thread) it is paid inline.
//! * `memory/*` — resident-set-size deltas. Printed, not benchmarked, since a single sample is not
//!   a timing quantity.
#![expect(
    clippy::unwrap_used,
    reason = "benchmark harness: a dictionary that fails to load or an unreadable RSS should abort the run loudly"
)]
#![expect(
    clippy::arithmetic_side_effects,
    reason = "benchmark harness: hit counters and RSS deltas over small, known inputs; the timed loops are kept exactly as measured"
)]
#![expect(
    clippy::as_conversions,
    clippy::cast_precision_loss,
    reason = "benchmark report: KiB counts converted to f64 for display; precision loss is irrelevant at these magnitudes"
)]
#![expect(
    clippy::print_stdout,
    reason = "benchmark report: the RSS figures are printed for the reader"
)]

use criterion::{
    Criterion,
    criterion_group,
    criterion_main,
};
use spellbook::Dictionary;
use std::hint::black_box;

mod common;
use common::{
    BUCKETS,
    Sample,
    TYPO_CLASSES,
    assert_dictionaries_sane,
    build_corpus,
    dic_words,
};

/// The merged suggestion path used by the context menu: base dictionary first,
/// then the medical list, de-duplicated. This mirrors `CheckContext::suggestions`
/// in `src/spell_check.rs` — it is duplicated rather than called because that
/// function is private to the crate and depends on egui memory for the
/// personal/ignored word lists.
fn merged_suggest(base: &Dictionary, medical: Option<&Dictionary>, word: &str) -> Vec<String> {
    let mut out = Vec::new();
    base.suggest(word, &mut out);
    if let Some(med) = medical {
        let mut extra = Vec::new();
        med.suggest(word, &mut extra);
        for s in extra {
            if !out.contains(&s) {
                out.push(s);
            }
        }
    }
    out
}

fn bench_load(c: &mut Criterion) {
    assert_dictionaries_sane();
    let mut group = c.benchmark_group("load");
    // Parsing is slow enough (hundreds of ms) that criterion's default 100
    // samples would take minutes for no extra precision.
    group.sample_size(10);

    group.bench_function("dictionary_new/en_US", |b| {
        b.iter(|| Dictionary::new(black_box(common::EN_US_AFF), black_box(common::EN_US_DIC)).unwrap());
    });
    group.bench_function("dictionary_new/medical", |b| {
        b.iter(|| Dictionary::new(black_box(common::MEDICAL_AFF), black_box(common::MEDICAL_DIC)).unwrap());
    });

    // Resident-size delta of holding the dictionaries. Measured outside
    // criterion's timing loop: a single sample is a memory quantity, not a
    // duration, so putting it in the timing group would be meaningless.
    if common::RESIDENT_SUPPORTED {
        let before = common::resident_kib().unwrap();
        let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
        let after_base = common::resident_kib().unwrap();
        let med = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
        let after_med = common::resident_kib().unwrap();
        // Touch the dictionaries so the optimizer cannot drop them, then re-read.
        black_box(base.check("patient"));
        black_box(med.check("patient"));
        println!(
            "RSS: baseline={} KiB, +en_US={} KiB ({:.1} MiB), +medical={} KiB ({:.1} MiB)",
            before,
            after_base - before,
            (after_base - before) as f64 / 1024.0,
            after_med - after_base,
            (after_med - after_base) as f64 / 1024.0
        );
    }
    group.finish();
}

fn bench_check(c: &mut Criterion) {
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let medical = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();

    // Corpus: misspellings derived from each dictionary's own vocabulary.
    let en_words = common::dic_words(common::EN_US_DIC);
    let med_words = common::dic_words(common::MEDICAL_DIC);

    let mut group = c.benchmark_group("check");
    group.sample_size(200);

    // `check` is a hash lookup: cost should be near-flat across buckets. Measuring
    // it anyway, because "near-flat" is a claim that needs a number next to it.
    for &(bucket, _, _) in &BUCKETS {
        let samples = build_corpus(&en_words, 12, 0xA1);
        let words: Vec<&str> = samples
            .iter()
            .filter(|s| s.bucket == bucket)
            .map(|s| s.typo.as_str())
            .collect();
        if words.is_empty() {
            continue;
        }
        group.bench_function(format!("en_US/{bucket}"), |b| {
            b.iter(|| {
                let mut hits = 0usize;
                for w in &words {
                    hits += usize::from(base.check(black_box(w)));
                }
                black_box(hits)
            });
        });
    }

    for &(bucket, _, _) in &BUCKETS {
        let samples = build_corpus(&med_words, 12, 0xB2);
        let words: Vec<&str> = samples
            .iter()
            .filter(|s| s.bucket == bucket)
            .map(|s| s.typo.as_str())
            .collect();
        if words.is_empty() {
            continue;
        }
        group.bench_function(format!("medical/{bucket}"), |b| {
            b.iter(|| {
                let mut hits = 0usize;
                for w in &words {
                    hits += usize::from(medical.check(black_box(w)));
                }
                black_box(hits)
            });
        });
    }

    // The realistic "both" path: en_US first (short-circuits on hit), medical
    // only consulted for words en_US rejects. This is what `is_correct` does.
    let samples = build_corpus(&en_words, 40, 0xC3);
    group.bench_function("both/typical_note", |b| {
        b.iter(|| {
            let mut hits = 0usize;
            for s in &samples {
                if base.check(&s.typo) || medical.check(&s.typo) {
                    hits += 1;
                }
            }
            black_box(hits)
        });
    });

    // A whole clinical note, end to end: tokenize + check every word. This is
    // the unit of work the background worker performs per debounce.
    let note = concat!(
        "Patient reports 3 days of nausia and vometing. Temp 38.4 C. ",
        "Past med history includes lisinopril 10mg daily and metformin. ",
        "Allergy: pcillin. Plan: CBC, CMP, and blood cxts before starting ",
        "empiric theraphy. Follow up in 2 weks if symptoms persist."
    );
    group.bench_function("both/clinical_note", |b| {
        b.iter(|| {
            let mut hits = 0usize;
            for w in note.split_whitespace() {
                let w: String = w.chars().filter(|c| c.is_alphabetic()).collect();
                if !w.is_empty() && (base.check(&w) || medical.check(&w)) {
                    hits += 1;
                }
            }
            black_box(hits)
        });
    });
    group.finish();
}

fn bench_suggest(c: &mut Criterion) {
    // One sample per (bucket, class) cell. suggest is ~10^5 times slower than
    // check, so a *tiny* sample count is not a compromise — it is arithmetic.
    const PER_CELL: usize = 3;
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let medical = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
    let en_words = dic_words(common::EN_US_DIC);
    let med_words = dic_words(common::MEDICAL_DIC);

    let en_corpus = build_corpus(&en_words, PER_CELL, 0xD4);
    let med_corpus = build_corpus(&med_words, PER_CELL, 0xE5);

    let mut group = c.benchmark_group("suggest");
    group.sample_size(10);
    // Each iteration is hundreds of ms; a 5 s measurement-time budget per point
    // keeps the whole suite to a few minutes.
    group.measurement_time(std::time::Duration::from_secs(5));

    for &(bucket, _, _) in &BUCKETS {
        let words: Vec<&str> = en_corpus
            .iter()
            .filter(|s| s.bucket == bucket)
            .map(|s| s.typo.as_str())
            .collect();
        if words.is_empty() {
            continue;
        }
        group.bench_function(format!("en_US/{bucket}"), |b| {
            b.iter(|| {
                let mut out = Vec::new();
                for w in &words {
                    out.clear();
                    base.suggest(black_box(w), &mut out);
                }
                black_box(out.len())
            });
        });
    }

    for &(bucket, _, _) in &BUCKETS {
        let words: Vec<&str> = med_corpus
            .iter()
            .filter(|s| s.bucket == bucket)
            .map(|s| s.typo.as_str())
            .collect();
        if words.is_empty() {
            continue;
        }
        group.bench_function(format!("medical/{bucket}"), |b| {
            b.iter(|| {
                let mut out = Vec::new();
                for w in &words {
                    out.clear();
                    medical.suggest(black_box(w), &mut out);
                }
                black_box(out.len())
            });
        });
    }

    // The merged path is what the context menu actually pays for on right-click.
    // Reported per-word so it is directly comparable to the single-dictionary
    // numbers above.
    let merged: Vec<&Sample> = en_corpus.iter().take(12).collect();
    group.bench_function("merged/en_plus_medical_per_word", |b| {
        b.iter(|| {
            let mut total = 0usize;
            for s in &merged {
                total += merged_suggest(&base, Some(&medical), &s.typo).len();
            }
            black_box(total / merged.len().max(1))
        });
    });

    // Per-typo-class breakdown on the base dictionary. Transposition is the
    // class a non-Damerau algorithm fails worst on, so its cost is worth
    // isolating.
    for &class in &TYPO_CLASSES {
        let words: Vec<&str> = en_corpus
            .iter()
            .filter(|s| s.class == class)
            .map(|s| s.typo.as_str())
            .collect();
        if words.is_empty() {
            continue;
        }
        group.bench_function(format!("en_US/class_{class}"), |b| {
            b.iter(|| {
                let mut out = Vec::new();
                for w in &words {
                    out.clear();
                    base.suggest(black_box(w), &mut out);
                }
                black_box(out.len())
            });
        });
    }
    group.finish();
}

criterion_group!(benches, bench_load, bench_check, bench_suggest);
criterion_main!(benches);
