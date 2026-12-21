//! Stage 3 prototype: is a SymSpell-backed suggestion path worth adding?
//!
//! Three candidates for the medical suggestion path, measured on the *same*
//! corpus, reporting latency, recall, build cost and resident-memory cost
//! together:
//!
//! 1. `spellbook` default — edit suggestions + O(N) ngram fallback (~226 ms).
//! 2. `spellbook` with `with_ngram_suggestions(false)` — edit pass only, no new dependency at all.
//! 3. `symspell_rs` — precomputed delete-index, the "real fix" from the brief.
//!
//! The point of putting all three in one file is that the comparison is only
//! meaningful when the corpus, the recall metric, and the machine are identical.
//!
//! `symspell_rs` is a **dev-dependency only**. Nothing in the library links it.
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
    reason = "benchmark report: counts converted to f64 for percentages and MiB; they are far below 2^52"
)]
#![expect(
    clippy::print_stdout,
    reason = "benchmark report: build cost, RSS and recall tables are printed for the reader"
)]

use criterion::{
    Criterion,
    criterion_group,
    criterion_main,
};
use spellbook::Dictionary;
use std::{
    hint::black_box,
    time::Instant,
};

mod common;
use common::{
    Sample,
    assert_dictionaries_sane,
    build_corpus,
    dic_words,
    resident_kib,
};

fn suggest_edit_only(dict: &Dictionary, word: &str, out: &mut Vec<String>) {
    dict.suggester().with_ngram_suggestions(false).suggest(word, out);
}

fn hit_in(sugg: &[String], truth: &str, k: usize) -> bool {
    sugg.iter().take(k).any(|s| s.eq_ignore_ascii_case(truth))
}

/// Build a `SymSpell` index over `words`.
///
/// Frequency caveat, stated up front: `SymSpell` ranks candidates by term
/// frequency, but a Hunspell `.dic` carries no frequencies, so every term gets
/// `count = 1`. Ranking therefore degenerates to insertion order among equal
/// edit distances. That is a real quality limitation of this prototype, not an
/// artifact of the measurement.
fn build_symspell(words: &[String], prefix_length: usize) -> symspell_rs::SymSpell {
    let mut ss = symspell_rs::SymSpell::new(2, None, prefix_length, 1);
    for w in words {
        ss.create_dictionary_entry(w.clone(), 1);
    }
    ss
}

fn symspell_suggest(ss: &symspell_rs::SymSpell, word: &str, prefix_length: usize) -> Vec<String> {
    // max_edit_distance 2 matches the dictionary's precalculation distance.
    let _ = prefix_length;
    ss.lookup(word, symspell_rs::Verbosity::Closest, 2, &None, Some(20), false)
        .into_iter()
        .map(|s| s.term)
        .collect()
}

fn bench_latency(c: &mut Criterion) {
    const PER_CELL: usize = 3;
    assert_dictionaries_sane();
    let medical = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
    let med_words = dic_words(common::MEDICAL_DIC);

    let ss7 = build_symspell(&med_words, 7);
    let ss6 = build_symspell(&med_words, 6);
    let ss5 = build_symspell(&med_words, 5);

    let corpus = build_corpus(&med_words, PER_CELL, 0xE5);
    let words: Vec<&str> = corpus.iter().map(|s| s.typo.as_str()).collect();

    let mut group = c.benchmark_group("medical_suggest_impl");
    group.sample_size(10);
    group.measurement_time(std::time::Duration::from_secs(5));

    group.bench_function("spellbook_ngram_on", |b| {
        b.iter(|| {
            let mut out = Vec::new();
            for w in &words {
                medical.suggest(black_box(w), &mut out);
            }
            black_box(out.len())
        });
    });
    group.bench_function("spellbook_ngram_off", |b| {
        b.iter(|| {
            let mut out = Vec::new();
            for w in &words {
                suggest_edit_only(&medical, black_box(w), &mut out);
            }
            black_box(out.len())
        });
    });
    for (name, ss) in [("prefix7", &ss7), ("prefix6", &ss6), ("prefix5", &ss5)] {
        group.bench_function(format!("symspell_{name}"), |b| {
            b.iter(|| {
                let mut n = 0usize;
                for w in &words {
                    n += symspell_suggest(ss, black_box(w), 7).len();
                }
                black_box(n)
            });
        });
    }
    group.finish();
}

/// Build cost + resident memory for each `SymSpell` `prefix_length`. Printed, not
/// benchmarked: these are one-shot resource quantities, not repeatable timings.
fn report_build_and_memory() {
    let med_words = dic_words(common::MEDICAL_DIC);
    println!("\n=== symspell build cost & RSS ({} terms) ===", med_words.len());

    if common::RESIDENT_SUPPORTED {
        let base_rss = resident_kib().unwrap();
        println!("RSS before any symspell index: {base_rss} KiB");
        for pl in [7usize, 6, 5] {
            let t = Instant::now();
            let ss = build_symspell(&med_words, pl);
            let build = t.elapsed();
            let rss = resident_kib().unwrap();
            // Force the index to be live before sampling.
            black_box(ss.get_dictionary_size());
            println!(
                "  prefix_length={pl}: build={build:?}, RSS delta=+{} KiB ({:.1} MiB)",
                rss - base_rss,
                (rss - base_rss) as f64 / 1024.0
            );
            drop(ss);
        }
    }

    // spellbook dictionary RSS for comparison, measured the same way.
    if common::RESIDENT_SUPPORTED {
        let before = resident_kib().unwrap();
        let d = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
        black_box(d.check("statin"));
        let after = resident_kib().unwrap();
        println!(
            "spellbook medical Dictionary RSS delta: +{} KiB ({:.1} MiB)",
            after.saturating_sub(before),
            after.saturating_sub(before) as f64 / 1024.0
        );
    }
}

/// Recall of all three implementations on one corpus.
fn report_recall() {
    let medical = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let med_words = dic_words(common::MEDICAL_DIC);
    let en_words = dic_words(common::EN_US_DIC);
    let ss7 = build_symspell(&med_words, 7);
    let ss_en = build_symspell(&en_words, 7);

    println!("\n=== recall, medical typos (top-8, case-insensitive) ===");
    println!(
        "{:<14} {:>10} {:>10} {:>10}",
        "class", "sb_ngram", "sb_edit", "symspell"
    );
    let corpus: Vec<Sample> = build_corpus(&med_words, 40, 0x9A7);
    for &class in &common::TYPO_CLASSES {
        let cell: Vec<&Sample> = corpus.iter().filter(|s| s.class == class).collect();
        let (mut a, mut b, mut c) = (0, 0, 0);
        for s in &cell {
            let mut on = Vec::new();
            medical.suggest(&s.typo, &mut on);
            let mut off = Vec::new();
            suggest_edit_only(&medical, &s.typo, &mut off);
            let ss = symspell_suggest(&ss7, &s.typo, 7);
            a += usize::from(hit_in(&on, &s.truth, 8));
            b += usize::from(hit_in(&off, &s.truth, 8));
            c += usize::from(hit_in(&ss, &s.truth, 8));
        }
        let n = cell.len().max(1);
        println!(
            "{:<14} {:>9.1}% {:>9.1}% {:>9.1}%",
            class,
            100.0 * a as f64 / n as f64,
            100.0 * b as f64 / n as f64,
            100.0 * c as f64 / n as f64
        );
    }

    println!("\n=== recall, en_US typos (top-8, case-insensitive) ===");
    println!(
        "{:<14} {:>10} {:>10} {:>10}",
        "class", "sb_ngram", "sb_edit", "symspell"
    );
    let corpus: Vec<Sample> = build_corpus(&en_words, 40, 0x3B1);
    for &class in &common::TYPO_CLASSES {
        let cell: Vec<&Sample> = corpus.iter().filter(|s| s.class == class).collect();
        let (mut a, mut b, mut c) = (0, 0, 0);
        for s in &cell {
            let mut on = Vec::new();
            base.suggest(&s.typo, &mut on);
            let mut off = Vec::new();
            suggest_edit_only(&base, &s.typo, &mut off);
            let ss = symspell_suggest(&ss_en, &s.typo, 7);
            a += usize::from(hit_in(&on, &s.truth, 8));
            b += usize::from(hit_in(&off, &s.truth, 8));
            c += usize::from(hit_in(&ss, &s.truth, 8));
        }
        let n = cell.len().max(1);
        println!(
            "{:<14} {:>9.1}% {:>9.1}% {:>9.1}%",
            class,
            100.0 * a as f64 / n as f64,
            100.0 * b as f64 / n as f64,
            100.0 * c as f64 / n as f64
        );
    }
}

criterion_group!(benches, bench_latency);
criterion_main!(benches, report_build_and_memory, report_recall);
