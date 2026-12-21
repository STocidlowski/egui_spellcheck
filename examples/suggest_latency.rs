//! Per-word suggestion latency as a *distribution* (p50/p95/p99/max), not a
//! criterion batch mean.
//!
//! The context menu calls `suggest` once for a single word, so the quantity that
//! decides whether the UI freezes is the per-call distribution, not the mean over
//! a batch. A batch mean also hides the p99, which is where a 1.5 s stall lives.
//!
//! Each row is one implementation over the same corpus; the corpus is printed so
//! the numbers can be reproduced exactly.
#![expect(clippy::print_stdout, reason = "a measurement tool: its report is the stdout output")]
#![expect(
    clippy::unwrap_used,
    clippy::indexing_slicing,
    reason = "a one-off measurement tool should abort loudly on a bad dictionary, a NaN timing or an empty corpus"
)]
#![expect(
    clippy::arithmetic_side_effects,
    clippy::as_conversions,
    clippy::cast_possible_truncation,
    clippy::cast_precision_loss,
    clippy::cast_sign_loss,
    reason = "counts bounded by the corpus size, converted to floats for averages and to a rank index for percentiles"
)]
#![expect(
    clippy::too_many_lines,
    reason = "a linear measurement script; splitting `main` would not make it clearer"
)]

use spellbook::Dictionary;
use std::{
    hint::black_box,
    time::Instant,
};

// Examples and benches cannot share a module implicitly, so the corpus helpers
// are pulled in by path rather than duplicated (a divergent corpus would make
// the two sets of numbers incomparable).
#[path = "../benches/common/mod.rs"]
mod common;
use common::{
    Sample,
    assert_dictionaries_sane,
    build_corpus,
    dic_words,
};

fn suggest_edit_only(dict: &Dictionary, word: &str, out: &mut Vec<String>) {
    dict.suggester().with_ngram_suggestions(false).suggest(word, out);
}

fn build_symspell(words: &[String], prefix_length: usize) -> symspell_rs::SymSpell {
    let mut ss = symspell_rs::SymSpell::new(2, None, prefix_length, 1);
    for w in words {
        ss.create_dictionary_entry(w.clone(), 1);
    }
    ss
}

/// The merged path as `CheckContext::suggestions` implements it today: base
/// dictionary, then medical, with the O(n²) `Vec::contains` dedup.
fn merged_current(base: &Dictionary, med: &Dictionary, word: &str, out: &mut Vec<String>) {
    base.suggest(word, out);
    let mut extra = Vec::new();
    med.suggest(word, &mut extra);
    for s in extra {
        if !out.contains(&s) {
            out.push(s);
        }
    }
}

/// The same merge with set-based dedup (Stage 2b).
fn merged_set_dedup(base: &Dictionary, med: &Dictionary, word: &str, out: &mut Vec<String>) {
    use std::collections::HashSet;
    base.suggest(word, out);
    let mut seen: HashSet<String> = out.iter().cloned().collect();
    let mut extra = Vec::new();
    med.suggest(word, &mut extra);
    for s in extra {
        if seen.insert(s.clone()) {
            out.push(s);
        }
    }
}

/// Percentile of a *sorted* slice, nearest-rank.
fn pct(sorted: &[f64], p: f64) -> f64 {
    if sorted.is_empty() {
        return 0.0;
    }
    let i = (((sorted.len() - 1) as f64) * p).round() as usize;
    sorted[i]
}

fn report(label: &str, mut times: Vec<f64>) {
    times.sort_by(|a, b| a.partial_cmp(b).unwrap());
    println!(
        "{:<34} n={:<4} p50={:>9.3} ms  p95={:>9.3} ms  p99={:>9.3} ms  max={:>9.3} ms",
        label,
        times.len(),
        pct(&times, 0.50),
        pct(&times, 0.95),
        pct(&times, 0.99),
        times[times.len() - 1],
    );
}

fn main() {
    // A corpus large enough for a p99 to mean something: 100 per cell.
    const PER_CELL: usize = 100;
    assert_dictionaries_sane();
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let med = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
    let en_words = dic_words(common::EN_US_DIC);
    let med_words = dic_words(common::MEDICAL_DIC);
    let ss_med = build_symspell(&med_words, 7);

    let en_corpus = build_corpus(&en_words, PER_CELL, 0xD4);
    let med_corpus = build_corpus(&med_words, PER_CELL, 0xE5);
    println!(
        "corpus: en_US typos n={}, medical typos n={}",
        en_corpus.len(),
        med_corpus.len()
    );

    // Warm the dictionaries and the caches so we measure steady-state lookups,
    // not first-touch page faults.
    let mut warm = Vec::new();
    for s in en_corpus.iter().take(20) {
        base.suggest(&s.typo, &mut warm);
        med.suggest(&s.typo, &mut warm);
    }
    black_box(&warm);

    println!("\n=== per-call latency, en_US typos ===");
    let mut t = Vec::new();
    for s in &en_corpus {
        let t0 = Instant::now();
        base.suggest(&s.typo, &mut warm);
        t.push(t0.elapsed().as_secs_f64() * 1000.0);
    }
    report("spellbook suggest (ngram on)", t.clone());
    black_box(&t);

    t.clear();
    for s in &en_corpus {
        let t0 = Instant::now();
        suggest_edit_only(&base, &s.typo, &mut warm);
        t.push(t0.elapsed().as_secs_f64() * 1000.0);
    }
    report("spellbook suggest (ngram off)", t.clone());

    println!("\n=== per-call latency, medical typos ===");
    t.clear();
    for s in &med_corpus {
        let t0 = Instant::now();
        med.suggest(&s.typo, &mut warm);
        t.push(t0.elapsed().as_secs_f64() * 1000.0);
    }
    report("spellbook suggest (ngram on)", t.clone());

    t.clear();
    for s in &med_corpus {
        let t0 = Instant::now();
        suggest_edit_only(&med, &s.typo, &mut warm);
        t.push(t0.elapsed().as_secs_f64() * 1000.0);
    }
    report("spellbook suggest (ngram off)", t.clone());

    println!("\n=== per-call latency, MERGED (what right-click pays today) ===");
    t.clear();
    for s in &en_corpus {
        let t0 = Instant::now();
        merged_current(&base, &med, &s.typo, &mut warm);
        t.push(t0.elapsed().as_secs_f64() * 1000.0);
    }
    report("merged, ngram on (current)", t.clone());

    t.clear();
    for s in &en_corpus {
        let t0 = Instant::now();
        merged_set_dedup(&base, &med, &s.typo, &mut warm);
        t.push(t0.elapsed().as_secs_f64() * 1000.0);
    }
    report("merged, ngram on, set-dedup", t.clone());

    // Hybrid: edit pass first, SymSpell only when it finds nothing.
    t.clear();
    for s in &en_corpus {
        let t0 = Instant::now();
        suggest_edit_only(&base, &s.typo, &mut warm);
        if warm.is_empty() {
            for x in ss_med.lookup(&s.typo, symspell_rs::Verbosity::Closest, 2, &None, Some(8), false) {
                warm.push(x.term);
            }
        }
        t.push(t0.elapsed().as_secs_f64() * 1000.0);
    }
    report("merged, ngram off (no symspell)", t.clone());

    println!("\n=== suggestion-count sanity (are we comparing like with like?) ===");
    let mut n_on = 0usize;
    let mut n_off = 0usize;
    let mut empty_off = 0usize;
    let mut a: Vec<String> = Vec::new();
    let mut b: Vec<String> = Vec::new();
    for s in &en_corpus {
        base.suggest(&s.typo, &mut a);
        suggest_edit_only(&base, &s.typo, &mut b);
        n_on += a.len();
        n_off += b.len();
        if b.is_empty() {
            empty_off += 1;
        }
    }
    let n = en_corpus.len();
    println!(
        "en_US: avg suggestions ngram-on={:.1}, ngram-off={:.1}; ngram-off returned ZERO for {}/{} words ({:.0}%)",
        n_on as f64 / n as f64,
        n_off as f64 / n as f64,
        empty_off,
        n,
        100.0 * empty_off as f64 / n as f64
    );

    let mut n_on = 0usize;
    let mut n_off = 0usize;
    let mut empty_off = 0usize;
    for s in &med_corpus {
        med.suggest(&s.typo, &mut a);
        suggest_edit_only(&med, &s.typo, &mut b);
        n_on += a.len();
        n_off += b.len();
        if b.is_empty() {
            empty_off += 1;
        }
    }
    let n = med_corpus.len();
    println!(
        "medical: avg suggestions ngram-on={:.1}, ngram-off={:.1}; ngram-off returned ZERO for {}/{} words ({:.0}%)",
        n_on as f64 / n as f64,
        n_off as f64 / n as f64,
        empty_off,
        n,
        100.0 * empty_off as f64 / n as f64
    );

    // Silence unused warnings for the sample type used only in the corpus build.
    let _: &Sample = &en_corpus[0];
}
