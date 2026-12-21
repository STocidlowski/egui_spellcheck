//! Name the exact tokens the digit change adds and removes from the flag set.
//!
//! ```text
//! cargo run --release --features medical-en --example digit_delta -- /tmp/corpus.txt
//! ```
//!
//! `tokenizer_ab` reports a *count* delta (+0.4% occurrences for the digit
//! change once the letters-only fallback is in place). A count alone cannot tell
//! you whether that delta is noise or a real regression, so this example prints
//! the distinct token sets instead: what the digit change newly flags, and what
//! it stops flagging.
//!
//! On the clinical corpus the newly-flagged set is almost entirely gene and
//! allele nomenclature (`brca1`, `at1a`, `an1a`, `bw54`, `arg506gln`, ...) --
//! exactly the alphanumeric entries the dictionary generator is being asked to
//! add. The letters-only fallback already absorbs the benign cases (`CD3`, `L2`,
//! `B12`), so what survives is the residue that only a dictionary fix can clear.
//!
//! Note the distinct-token delta is larger than the occurrence delta because
//! many entries are *renames*, not new flags: baseline emits `brca` (flagged)
//! where the digit tokenizer emits `brca1` (also flagged).
#![expect(clippy::print_stdout, reason = "a measurement tool: its report is the stdout output")]
#![expect(
    clippy::unwrap_used,
    clippy::expect_used,
    reason = "a one-off measurement tool should abort loudly on a missing corpus or bad dictionary"
)]
#![expect(
    clippy::string_slice,
    reason = "slice bounds come from `char_indices` and ASCII-digit counts, so they are always char boundaries"
)]

use std::{
    collections::HashSet,
    io::BufRead as _,
};

#[path = "../benches/common/mod.rs"]
mod common;

const ORDINALS: [&str; 4] = ["th", "st", "nd", "rd"];

fn tokenize(text: &str, digits: bool) -> Vec<String> {
    let is_wc = |c: char| c.is_alphabetic() || c == '\'' || c == '\u{2019}' || (digits && c.is_ascii_digit());
    let mut out = Vec::new();
    let mut start: Option<usize> = None;
    let flush = |s: usize, e: usize, out: &mut Vec<String>| {
        let mut t = text[s..e].trim_matches(|c| c == '\'' || c == '\u{2019}');
        if t.is_empty() || !t.chars().any(char::is_alphabetic) {
            return;
        }
        if digits {
            let d = t.bytes().take_while(u8::is_ascii_digit).count();
            if d > 0 {
                let rest = &t[d..];
                let ordinal = ORDINALS
                    .iter()
                    .any(|o| rest.len() == o.len() && rest.eq_ignore_ascii_case(o));
                if !ordinal {
                    t = rest;
                }
            }
        }
        if !t.is_empty() && t.chars().any(char::is_alphabetic) {
            out.push(t.to_owned());
        }
    };
    for (i, ch) in text.char_indices() {
        if is_wc(ch) {
            if start.is_none() {
                start = Some(i);
            }
            continue;
        }
        let Some(s) = start else { continue };
        flush(s, i, &mut out);
        start = None;
    }
    if let Some(s) = start {
        flush(s, text.len(), &mut out);
    }
    out
}

fn main() {
    let path = std::env::args().nth(1).expect("usage: digit_delta <corpus-file>");
    let corpus: Vec<String> = std::io::BufReader::new(std::fs::File::open(&path).unwrap())
        .lines()
        .map(|l| l.unwrap())
        .collect();

    let en = spellbook::Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let med = spellbook::Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
    let known = |w: &str| en.check(w) || med.check(w);
    // The letters-only fallback shipped in `CheckContext::is_correct`.
    let letters_ok = |w: &str| -> bool {
        if !w.chars().any(|c| c.is_ascii_digit()) {
            return false;
        }
        let l: String = w.chars().filter(|c| !c.is_ascii_digit()).collect();
        !l.is_empty() && l.chars().all(char::is_alphabetic) && known(&l)
    };

    let mut base: HashSet<String> = HashSet::new();
    let mut new: HashSet<String> = HashSet::new();
    for line in &corpus {
        for t in tokenize(line, false) {
            if !known(&t) {
                base.insert(t.to_lowercase());
            }
        }
        for t in tokenize(line, true) {
            if !known(&t) && !letters_ok(&t) {
                new.insert(t.to_lowercase());
            }
        }
    }
    let mut added: Vec<String> = new.difference(&base).cloned().collect();
    added.sort();
    let mut removed: Vec<String> = base.difference(&new).cloned().collect();
    removed.sort();
    println!("distinct flagged tokens: baseline={} digits={}", base.len(), new.len());
    println!("\nNEWLY FLAGGED by the digit change ({} distinct):", added.len());
    for w in added.iter().take(80) {
        print!("{w} ");
    }
    println!("\n\nNO LONGER FLAGGED ({} distinct):", removed.len());
    for w in removed.iter().take(80) {
        print!("{w} ");
    }
    println!();
}
