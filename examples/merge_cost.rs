//! Is the O(n*m) `Vec::contains` dedup in `CheckContext::suggestions` worth
//! fixing? The brief flags it; this measures it in isolation, because the merge
//! cost is otherwise invisible inside a ~40 ms `suggest` call.
//!
//! Two things are measured separately:
//! 1. the dedup step alone, on synthetic lists of realistic and inflated sizes;
//! 2. the whole merged `suggest`, to show what fraction the dedup actually is.
#![expect(clippy::print_stdout, reason = "a measurement tool: its report is the stdout output")]
#![expect(
    clippy::unwrap_used,
    reason = "a one-off measurement tool should abort loudly if a bundled dictionary fails to parse"
)]
#![expect(
    clippy::arithmetic_side_effects,
    clippy::as_conversions,
    clippy::cast_possible_truncation,
    clippy::cast_precision_loss,
    clippy::cast_sign_loss,
    reason = "small synthetic list sizes, checksums and counts converted to and from floats for ratios and averages"
)]

use spellbook::Dictionary;
use std::{
    collections::HashSet,
    hint::black_box,
    time::Instant,
};

#[path = "../benches/common/mod.rs"]
mod common;
use common::{
    assert_dictionaries_sane,
    build_corpus,
    dic_words,
};

/// Current implementation: linear scan per candidate.
fn merge_vec_contains(base: &[String], extra: &[String]) -> Vec<String> {
    let mut out = base.to_vec();
    for s in extra {
        if !out.contains(s) {
            out.push(s.clone());
        }
    }
    out
}

/// Proposed: set-based dedup.
fn merge_hashset(base: &[String], extra: &[String]) -> Vec<String> {
    let mut out = base.to_vec();
    let mut seen: HashSet<String> = out.iter().cloned().collect();
    for s in extra {
        if seen.insert(s.clone()) {
            out.push(s.clone());
        }
    }
    out
}

fn bench_merge(len_base: usize, len_extra: usize, dup_rate: f64) {
    // `base` holds word0..word{len_base-1}. `extra` holds a mix: the first
    // `dup_rate * len_extra` entries are copies of base entries (so the linear
    // scan finds them and pays the full comparison cost), the rest are unique.
    let base: Vec<String> = (0..len_base).map(|i| format!("word{i}")).collect();
    let dups = (len_extra as f64 * dup_rate) as usize;
    let extra: Vec<String> = (0..len_extra)
        .map(|i| {
            if i < dups {
                format!("word{}", i % len_base.max(1))
            } else {
                format!("extra{i}")
            }
        })
        .collect();
    let iters = 20_000;
    let t = Instant::now();
    let mut acc = 0usize;
    for _ in 0..iters {
        acc += merge_vec_contains(black_box(&base), black_box(&extra)).len();
    }
    let v = t.elapsed().as_secs_f64() * 1e6 / f64::from(iters);

    let t = Instant::now();
    let mut acc2 = 0usize;
    for _ in 0..iters {
        acc2 += merge_hashset(black_box(&base), black_box(&extra)).len();
    }
    let h = t.elapsed().as_secs_f64() * 1e6 / f64::from(iters);

    println!(
        "  base={len_base:<5} extra={len_extra:<5} dup={:<4}  vec={:>9.3} µs  hashset={:>9.3} µs  speedup={:>5.2}x  (checksum {})",
        (dup_rate * 100.0) as usize,
        v,
        h,
        v / h,
        acc + acc2
    );
}

fn main() {
    println!("=== merge step alone (µs per merge) ===");
    // Realistic: spellbook returns a handful of suggestions per dictionary.
    bench_merge(8, 4, 0.25);
    bench_merge(20, 10, 0.25);
    // Inflated, to show the quadratic term's shape.
    bench_merge(100, 50, 0.25);
    bench_merge(500, 250, 0.25);
    bench_merge(2000, 1000, 0.25);

    // What do real suggestion lists actually look like?
    assert_dictionaries_sane();
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let med = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
    let en_words = dic_words(common::EN_US_DIC);
    let med_words = dic_words(common::MEDICAL_DIC);
    let mut base_lens = Vec::new();
    let mut med_lens = Vec::new();
    let mut merged_lens = Vec::new();
    let corpus = build_corpus(&en_words, 40, 0xD4);
    let med_corpus = build_corpus(&med_words, 40, 0xE5);
    let mut a = Vec::new();
    let mut b = Vec::new();
    for s in corpus.iter().chain(med_corpus.iter()) {
        base.suggest(&s.typo, &mut a);
        med.suggest(&s.typo, &mut b);
        base_lens.push(a.len());
        med_lens.push(b.len());
        merged_lens.push(merge_vec_contains(&a, &b).len());
    }
    let mean = |v: &[usize]| v.iter().sum::<usize>() as f64 / v.len().max(1) as f64;
    let max_of = |v: &[usize]| *v.iter().max().unwrap_or(&0);
    println!("\n=== real suggestion-list sizes (n={}) ===", base_lens.len());
    println!(
        "  base: mean={:.1} max={}   medical: mean={:.1} max={}   merged: mean={:.1} max={}",
        mean(&base_lens),
        max_of(&base_lens),
        mean(&med_lens),
        max_of(&med_lens),
        mean(&merged_lens),
        max_of(&merged_lens)
    );

    println!("\n=== whole merged suggest: current vs set-dedup ===");
    let mut cur = 0.0f64;
    let mut new = 0.0f64;
    let mut n = 0usize;
    for s in corpus.iter().take(150) {
        base.suggest(&s.typo, &mut a);
        med.suggest(&s.typo, &mut b);
        let t = Instant::now();
        black_box(merge_vec_contains(&a, &b));
        cur = t.elapsed().as_secs_f64().mul_add(1e6, cur);
        let t = Instant::now();
        black_box(merge_hashset(&a, &b));
        new = t.elapsed().as_secs_f64().mul_add(1e6, new);
        n += 1;
    }
    println!(
        "  merge-only over real lists: vec={:.1} µs avg, hashset={:.1} µs avg (n={n})",
        cur / n as f64,
        new / n as f64
    );
}
