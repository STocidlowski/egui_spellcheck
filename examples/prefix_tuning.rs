//! `prefix_length` tradeoff for the hybrid suggestion path: RSS + build time +
//! recall, per setting, each measured in a fresh process for the memory half.
//!
//! `SymSpell` precomputes all deletes of each term's first `prefix_length`
//! characters. Larger prefixes index more of the word (better recall on long
//! terms) at superlinear memory cost. The docs recommend 5..7.
//!
//! Memory is measured one-config-per-process here, because glibc does not return
//! freed pages: measuring 5, 6, 7 in one process reports the same number for all
//! three (which is exactly what an earlier version of this measurement did).
#![expect(clippy::print_stdout, reason = "a measurement tool: its report is the stdout output")]
#![expect(
    clippy::unwrap_used,
    clippy::indexing_slicing,
    reason = "a one-off measurement tool should abort loudly on a bad dictionary, a NaN timing or an empty corpus"
)]
#![expect(
    clippy::arithmetic_side_effects,
    clippy::as_conversions,
    clippy::cast_precision_loss,
    reason = "RSS deltas and hit counts converted to floats for display"
)]

use spellbook::Dictionary;
use std::{
    hint::black_box,
    time::Instant,
};

#[path = "../benches/common/mod.rs"]
mod common;
use common::{
    Sample,
    build_corpus,
    dic_words,
};

fn resident_kib() -> u64 {
    std::fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|s| {
            s.lines()
                .find_map(|l| l.strip_prefix("VmRSS:"))
                .and_then(|r| r.trim().trim_end_matches(" kB").trim().parse().ok())
        })
        .unwrap_or(0)
}

fn build(words: &[String], pl: usize) -> symspell_rs::SymSpell {
    let mut ss = symspell_rs::SymSpell::new(2, None, pl, 1);
    for w in words {
        ss.create_dictionary_entry(w.clone(), 1);
    }
    ss
}

fn suggest_edit_only(dict: &Dictionary, word: &str, out: &mut Vec<String>) {
    dict.suggester().with_ngram_suggestions(false).suggest(word, out);
}

fn hit(sugg: &[String], truth: &str, k: usize) -> bool {
    sugg.iter().take(k).any(|s| s.eq_ignore_ascii_case(truth))
}

fn main() {
    let which = std::env::args().nth(1).unwrap_or_else(|| "medical".into());
    // One prefix_length per process: glibc never returns freed pages, so a
    // second config in the same process would report the first one's RSS.
    let pl: usize = std::env::args().nth(2).and_then(|s| s.parse().ok()).unwrap_or(7);
    let (aff, dic) = if which == "en_US" {
        (common::EN_US_AFF, common::EN_US_DIC)
    } else {
        (common::MEDICAL_AFF, common::MEDICAL_DIC)
    };
    let dict = Dictionary::new(aff, dic).unwrap();
    let words = dic_words(dic);
    let corpus: Vec<Sample> = build_corpus(&words, 50, 0x9A7);

    println!("# {which}: {} terms, {} typo samples", words.len(), corpus.len());
    println!(
        "{:<5} {:>10} {:>12} {:>10} {:>10}",
        "pl", "RSS_MiB", "build_ms", "recall@8", "p50_us"
    );

    let before = resident_kib();
    let t = Instant::now();
    let ss = build(&words, pl);
    let build_ms = t.elapsed().as_secs_f64() * 1000.0;
    let rss = resident_kib();
    black_box(ss.get_dictionary_size());

    // Recall of the hybrid at this prefix_length.
    let mut hits = 0usize;
    let mut out = Vec::new();
    let mut times = Vec::new();
    for s in &corpus {
        let t0 = Instant::now();
        suggest_edit_only(&dict, &s.typo, &mut out);
        if out.is_empty() {
            for x in ss.lookup(&s.typo, symspell_rs::Verbosity::Closest, 2, &None, Some(8), false) {
                out.push(x.term);
            }
        }
        times.push(t0.elapsed().as_secs_f64() * 1e6);
        hits += usize::from(hit(&out, &s.truth, 8));
        out.clear();
    }
    times.sort_by(|a, b| a.partial_cmp(b).unwrap());
    println!(
        "{:<5} {:>10.1} {:>12.0} {:>9.1}% {:>10.1}",
        pl,
        (rss - before) as f64 / 1024.0,
        build_ms,
        100.0 * hits as f64 / corpus.len().max(1) as f64,
        times[times.len() / 2]
    );
}
