//! `check_lower_as_title` — is it settable, what does it cost, and what is its
//! false-accept risk?
//!
//! ```text
//! cargo run --release --features medical-en --example lower_as_title -- /tmp/corpus.txt
//! ```
//!
//! Three questions, in order:
//!
//! 1. **Settable from this crate?** Yes: `Dictionary::checker()` returns a `Checker` with a builder
//!    `check_lower_as_title(bool)`. `Dictionary::check` does not expose it, so callers must go
//!    through `checker()`.
//! 2. **How many false flags does it remove?** Counted on a real corpus.
//! 3. **How many real misspellings does it wrongly ACCEPT?** This is the number that matters for a
//!    clinical tool: a missed correction is worse than an extra squiggle. Measured by taking
//!    genuine misspellings (typos derived from dictionary words) and counting how many flip from
//!    correctly-flagged to wrongly-accepted purely because of the lowercase-as-title rule.
#![expect(clippy::print_stdout, reason = "a measurement tool: its report is the stdout output")]
#![expect(
    clippy::unwrap_used,
    clippy::expect_used,
    reason = "a one-off measurement tool should abort loudly on a missing corpus or bad dictionary"
)]
#![expect(
    clippy::string_slice,
    reason = "slice bounds come from `char_indices`, so they are always char boundaries"
)]
#![expect(
    clippy::arithmetic_side_effects,
    clippy::as_conversions,
    clippy::cast_possible_wrap,
    clippy::cast_precision_loss,
    reason = "counts bounded by the corpus size, converted to signed deltas and float percentages for display"
)]
#![expect(
    clippy::too_many_lines,
    reason = "a linear measurement script; splitting `main` would not make it clearer"
)]

use spellbook::Dictionary;
use std::{
    collections::HashSet,
    io::BufRead as _,
};

#[path = "../benches/common/mod.rs"]
mod common;
use common::{
    Sample,
    build_corpus,
    dic_words,
};

fn main() {
    let path = std::env::args().nth(1).unwrap_or_else(|| "/tmp/corpus.txt".to_owned());
    let corpus: Vec<String> = std::io::BufReader::new(std::fs::File::open(&path).expect("cannot open corpus"))
        .lines()
        .map(|l| l.unwrap())
        .collect();

    let en = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let med = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();

    // ---- 1. settable? ------------------------------------------------------
    let probe = "eclampsia";
    let plain = en.check(probe) || med.check(probe);
    let titled =
        en.checker().check_lower_as_title(true).check(probe) || med.checker().check_lower_as_title(true).check(probe);
    println!("=== 1. settable ===");
    println!("  {probe}: plain={plain} lower_as_title={titled}");

    // ---- 2. false flags removed -------------------------------------------
    // Tokenise with the shipped (split-on-hyphen, drop-digits) tokenizer so this
    // measurement is independent of the tokenizer changes.
    let tokens: Vec<String> = {
        let mut out = Vec::new();
        for line in &corpus {
            let mut start: Option<usize> = None;
            for (i, ch) in line.char_indices() {
                let p = ch.is_alphabetic() || ch == '\'' || ch == '\u{2019}';
                match (p, start) {
                    (true, None) => start = Some(i),
                    (false, Some(s)) => {
                        let t = line[s..i].trim_matches(|c| c == '\'' || c == '\u{2019}');
                        if !t.is_empty() {
                            out.push(t.to_owned());
                        }
                        start = None;
                    }
                    _ => {}
                }
            }
            if let Some(s) = start {
                let t = line[s..].trim_matches(|c| c == '\'' || c == '\u{2019}');
                if !t.is_empty() {
                    out.push(t.to_owned());
                }
            }
        }
        out
    };
    let uniq: HashSet<String> = tokens.iter().cloned().collect();
    let mut plain_bad = 0usize;
    let mut titled_bad = 0usize;
    let mut fixed: Vec<String> = Vec::new();
    #[expect(
        clippy::iter_over_hash_type,
        reason = "the counts do not depend on order, and `fixed` is only an arbitrary sample"
    )]
    for t in &uniq {
        let p = en.check(t) || med.check(t);
        let q = en.checker().check_lower_as_title(true).check(t) || med.checker().check_lower_as_title(true).check(t);
        if !p {
            plain_bad += tokens.iter().filter(|x| *x == t).count();
        }
        if !q {
            titled_bad += tokens.iter().filter(|x| *x == t).count();
        }
        if !p && q && fixed.len() < 15 {
            fixed.push(t.clone());
        }
    }
    println!(
        "\n=== 2. false flags removed (corpus of {} lines, {} tokens) ===",
        corpus.len(),
        tokens.len()
    );
    println!("  plain flagged            = {plain_bad}");
    println!("  lower_as_title flagged   = {titled_bad}");
    println!(
        "  reduction                = {:+} ({:+.1}%)",
        titled_bad as i64 - plain_bad as i64,
        100.0 * (titled_bad as i64 - plain_bad as i64) as f64 / plain_bad.max(1) as f64
    );
    println!("  examples now accepted    = {fixed:?}");

    // ---- 3. FALSE-ACCEPT RISK ---------------------------------------------
    // The dangerous direction. Take genuine misspellings of real dictionary words
    // and ask: does lower_as_title accept a typo it should have flagged?
    //
    // A typo is wrongly accepted when it is not a known word, but titlecasing it
    // happens to hit a capitalised headword. Example shape: typo "adamts" ->
    // "Adamts" only helps if "Adamts" is genuinely the intended word; if the typo
    // of some *other* word happens to titlecase onto a real headword, we have
    // silently swallowed a real error.
    println!("\n=== 3. false-accept risk on genuine misspellings ===");
    for (name, dic, dict) in [
        ("medical", common::MEDICAL_DIC, &med),
        ("en_US", common::EN_US_DIC, &en),
    ] {
        let words = dic_words(dic);
        let corpus_typos: Vec<Sample> = build_corpus(&words, 60, 0x1234);
        let mut wrongly_accepted = 0usize;
        let mut examples: Vec<(String, String)> = Vec::new();
        let mut checked = 0usize;
        for s in &corpus_typos {
            // Only consider typos that the plain check correctly flags. If the
            // plain check already accepts it, lower_as_title is irrelevant.
            if dict.check(&s.typo) {
                continue;
            }
            checked += 1;
            if dict.checker().check_lower_as_title(true).check(&s.typo) {
                wrongly_accepted += 1;
                if examples.len() < 10 {
                    examples.push((s.typo.clone(), s.truth.clone()));
                }
            }
        }
        println!(
            "  {name}: {wrongly_accepted}/{checked} correctly-flagged typos become WRONGLY ACCEPTED ({:.2}%)",
            100.0 * wrongly_accepted as f64 / checked.max(1) as f64
        );
        for (t, truth) in &examples {
            println!("      typo={t:<18} intended={truth}");
        }
    }

    // ---- 4. cost ----------------------------------------------------------
    println!("\n=== 4. cost of going through checker() ===");
    let probe_words: Vec<String> = uniq.iter().take(3000).cloned().collect();
    let iters = 30;
    let t = std::time::Instant::now();
    let mut acc = 0usize;
    for _ in 0..iters {
        for w in &probe_words {
            acc += usize::from(en.check(w) || med.check(w));
        }
    }
    let plain_us = t.elapsed().as_secs_f64() * 1e6 / (iters * probe_words.len()) as f64;
    let t = std::time::Instant::now();
    let mut acc2 = 0usize;
    for _ in 0..iters {
        for w in &probe_words {
            acc2 += usize::from(
                en.checker().check_lower_as_title(true).check(w) || med.checker().check_lower_as_title(true).check(w),
            );
        }
    }
    let titled_us = t.elapsed().as_secs_f64() * 1e6 / (iters * probe_words.len()) as f64;
    println!("  Dictionary::check            = {plain_us:.3} µs/word (checksum {acc})");
    println!("  checker().lower_as_title(true) = {titled_us:.3} µs/word (checksum {acc2})");
    println!("  overhead = {:.1}x", titled_us / plain_us.max(0.0001));
}
