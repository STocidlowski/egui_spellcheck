//! The Stage 3 design question, isolated.
//!
//! spellbook's suggester already has the right *structure*: a fast edit-distance
//! pass, and a slow O(N) ngram fallback that fires only when the edit pass found
//! nothing high-quality (`suggester.rs:205`, gated on `!hq_suggestions`). The
//! problem is only that the fallback is O(N).
//!
//! So the fix is not "replace spellbook with `SymSpell`" — it is "replace the
//! ngram fallback with a `SymSpell` lookup", keeping spellbook for `check`, for
//! affix-aware edit suggestions, and for base-English morphology. This file
//! measures that hybrid against both extremes on the same corpus.
//!
//! Reported per class: latency, and top-8 recall of the ground-truth word.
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
use std::hint::black_box;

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

fn hit_in(sugg: &[String], truth: &str, k: usize) -> bool {
    sugg.iter().take(k).any(|s| s.eq_ignore_ascii_case(truth))
}

/// The hybrid: cheap affix-aware edit pass first; `SymSpell` only when it comes
/// back empty. This mirrors spellbook's own `!hq_suggestions` gate, so the
/// expensive path is paid only for words the cheap path genuinely cannot fix.
fn hybrid(dict: &Dictionary, ss: &symspell_rs::SymSpell, word: &str, out: &mut Vec<String>) {
    suggest_edit_only(dict, word, out);
    if !out.is_empty() {
        return;
    }
    for s in ss.lookup(word, symspell_rs::Verbosity::Closest, 2, &None, Some(8), false) {
        out.push(s.term);
    }
}

fn build_symspell(words: &[String], prefix_length: usize) -> symspell_rs::SymSpell {
    let mut ss = symspell_rs::SymSpell::new(2, None, prefix_length, 1);
    for w in words {
        ss.create_dictionary_entry(w.clone(), 1);
    }
    ss
}

fn bench(c: &mut Criterion) {
    const PER_CELL: usize = 3;
    assert_dictionaries_sane();
    let medical = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let med_words = dic_words(common::MEDICAL_DIC);
    let en_words = dic_words(common::EN_US_DIC);
    let ss_med = build_symspell(&med_words, 7);
    let ss_en = build_symspell(&en_words, 7);

    let med_corpus = build_corpus(&med_words, PER_CELL, 0xE5);
    let en_corpus = build_corpus(&en_words, PER_CELL, 0xD4);

    let mut group = c.benchmark_group("hybrid");
    group.sample_size(10);
    group.measurement_time(std::time::Duration::from_secs(5));

    for (name, dict, ss, corpus) in [
        ("medical", &medical, &ss_med, &med_corpus),
        ("en_US", &base, &ss_en, &en_corpus),
    ] {
        let words: Vec<&str> = corpus.iter().map(|s| s.typo.as_str()).collect();

        group.bench_function(format!("{name}/A_ngram_on_current"), |b| {
            b.iter(|| {
                let mut out = Vec::new();
                for w in &words {
                    dict.suggest(black_box(w), &mut out);
                }
                black_box(out.len())
            });
        });
        group.bench_function(format!("{name}/B_edit_only"), |b| {
            b.iter(|| {
                let mut out = Vec::new();
                for w in &words {
                    suggest_edit_only(dict, black_box(w), &mut out);
                }
                black_box(out.len())
            });
        });
        group.bench_function(format!("{name}/C_hybrid_symspell_fallback"), |b| {
            b.iter(|| {
                let mut out = Vec::new();
                for w in &words {
                    hybrid(dict, ss, black_box(w), &mut out);
                }
                black_box(out.len())
            });
        });
    }
    group.finish();
}

fn report_recall() {
    let medical = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let med_words = dic_words(common::MEDICAL_DIC);
    let en_words = dic_words(common::EN_US_DIC);
    let ss_med = build_symspell(&med_words, 7);
    let ss_en = build_symspell(&en_words, 7);

    for (name, dict, ss, dic, seed) in [
        ("medical", &medical, &ss_med, common::MEDICAL_DIC, 0x9A7),
        ("en_US", &base, &ss_en, common::EN_US_DIC, 0x3B1),
    ] {
        let words = dic_words(dic);
        let corpus: Vec<Sample> = build_corpus(&words, 50, seed);
        println!("\n=== {name}: top-8 recall of the ground-truth word ===");
        println!("{:<14} {:>12} {:>12} {:>12}", "class", "A ngram", "B edit", "C hybrid");
        let (mut ta, mut tb, mut tc) = (0usize, 0usize, 0usize);
        let mut n_all = 0usize;
        for &class in &common::TYPO_CLASSES {
            let cell: Vec<&Sample> = corpus.iter().filter(|s| s.class == class).collect();
            let (mut a, mut b, mut c) = (0usize, 0usize, 0usize);
            for s in &cell {
                let mut va = Vec::new();
                dict.suggest(&s.typo, &mut va);
                let mut vb = Vec::new();
                suggest_edit_only(dict, &s.typo, &mut vb);
                let mut vc = Vec::new();
                hybrid(dict, ss, &s.typo, &mut vc);
                a += usize::from(hit_in(&va, &s.truth, 8));
                b += usize::from(hit_in(&vb, &s.truth, 8));
                c += usize::from(hit_in(&vc, &s.truth, 8));
            }
            let n = cell.len().max(1);
            ta += a;
            tb += b;
            tc += c;
            n_all += cell.len();
            println!(
                "{:<14} {:>11.1}% {:>11.1}% {:>11.1}%",
                class,
                100.0 * a as f64 / n as f64,
                100.0 * b as f64 / n as f64,
                100.0 * c as f64 / n as f64
            );
        }
        println!(
            "{:<14} {:>11.1}% {:>11.1}% {:>11.1}%   (n={n_all})",
            "ALL",
            100.0 * ta as f64 / n_all as f64,
            100.0 * tb as f64 / n_all as f64,
            100.0 * tc as f64 / n_all as f64
        );
    }
}

criterion_group!(benches, bench);
criterion_main!(benches, report_recall);
