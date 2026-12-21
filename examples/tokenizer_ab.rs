//! Isolate the two tokenizer changes so each can be judged on its own.
//!
//! ```text
//! cargo run --release --features medical-en --example tokenizer_ab -- /tmp/corpus.txt
//! ```
//!
//! Four tokenizer variants are run over the same corpus and the same
//! `is_correct` logic, so the only variable is tokenization:
//!
//! * `baseline`  — the shipped tokenizer (split on hyphen, drop digits).
//! * `digits`    — baseline + digit handling only.
//! * `hyphen`    — baseline + hyphen joining only.
//! * `both`      — both changes.
//!
//! Each variant is also run with the cross-dictionary hyphen-parts fallback
//! enabled/disabled, because that fallback only matters for the hyphen variants.
#![expect(clippy::print_stdout, reason = "a measurement tool: its report is the stdout output")]
#![expect(
    clippy::unwrap_used,
    clippy::expect_used,
    reason = "a one-off measurement tool should abort loudly on a missing corpus or bad dictionary"
)]
#![expect(
    clippy::string_slice,
    reason = "slice bounds come from `char_indices`, `len_utf8` and ASCII-digit counts, so they are always char boundaries"
)]
#![expect(
    clippy::arithmetic_side_effects,
    clippy::as_conversions,
    clippy::cast_possible_wrap,
    clippy::cast_precision_loss,
    reason = "byte offsets within a line and counts bounded by the corpus size, converted to signed deltas and float percentages for display"
)]
#![expect(
    clippy::too_many_lines,
    reason = "a linear measurement script; most of `main` is the variant table"
)]

use std::{
    collections::HashMap,
    io::{
        BufRead as _,
        BufReader,
    },
};

#[path = "../benches/common/mod.rs"]
mod common;

/// Which tokenizer rules to apply.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
struct Variant {
    digits: bool,
    hyphen: bool,
    /// Cross-dictionary "all hyphen parts known" fallback in `is_correct`.
    parts_fallback: bool,
}

const ORDINALS: [&str; 4] = ["th", "st", "nd", "rd"];

fn tokenize(text: &str, v: Variant) -> Vec<String> {
    let is_wc = |c: char| c.is_alphabetic() || c == '\'' || c == '\u{2019}' || (v.digits && c.is_ascii_digit());
    let mut out = Vec::new();
    let mut start: Option<usize> = None;
    let flush = |s: usize, e: usize, out: &mut Vec<String>| {
        let word = &text[s..e];
        let trim = |c: char| c == '\'' || c == '\u{2019}' || (v.hyphen && c == '-');
        let mut trimmed = word.trim_matches(trim);
        if trimmed.is_empty() || !trimmed.chars().any(char::is_alphabetic) {
            return;
        }
        if v.digits {
            let digits = trimmed.bytes().take_while(u8::is_ascii_digit).count();
            if digits > 0 {
                let rest = &trimmed[digits..];
                let ordinal = ORDINALS
                    .iter()
                    .any(|s| rest.len() == s.len() && rest.eq_ignore_ascii_case(s));
                if !ordinal {
                    trimmed = rest;
                }
            }
        }
        if !trimmed.is_empty() && trimmed.chars().any(char::is_alphabetic) {
            out.push(trimmed.to_owned());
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
        // Hyphen joins two letter runs into one token.
        if v.hyphen && ch == '-' && text[i + ch.len_utf8()..].starts_with(is_wc) {
            continue;
        }
        flush(s, i, &mut out);
        start = None;
    }
    if let Some(s) = start {
        flush(s, text.len(), &mut out);
    }
    out
}

fn main() {
    let path = std::env::args().nth(1).expect("usage: tokenizer_ab <corpus-file>");
    let file = std::fs::File::open(&path).expect("cannot open corpus");
    let reader = BufReader::new(file);
    let corpus: Vec<String> = reader.lines().map(|l| l.unwrap()).collect();

    let en = spellbook::Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let med = spellbook::Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();

    let known = |w: &str, parts_fallback: bool, letters_fallback: bool| -> bool {
        if en.check(w) || med.check(w) {
            return true;
        }
        if parts_fallback && w.contains('-') {
            let parts: Vec<&str> = w.split('-').filter(|p| !p.is_empty()).collect();
            if parts.len() >= 2 && parts.iter().all(|p| en.check(p) || med.check(p)) {
                return true;
            }
        }
        // A token whose digits are a qualifier (`CD3`, `L2`, `B12`) is accepted if
        // its letters-only skeleton is a known word, so keeping digits inside
        // tokens cannot manufacture a false positive for an abbreviation the
        // dictionary happens not to list.
        if letters_fallback && w.chars().any(|c| c.is_ascii_digit()) {
            let letters: String = w.chars().filter(|c| !c.is_ascii_digit()).collect();
            if !letters.is_empty()
                && letters.chars().all(char::is_alphabetic)
                && (en.check(&letters) || med.check(&letters))
            {
                return true;
            }
        }
        false
    };

    let variants = [
        (
            "baseline (shipped)",
            Variant {
                digits: false,
                hyphen: false,
                parts_fallback: false,
            },
            false,
        ),
        (
            "digits only",
            Variant {
                digits: true,
                hyphen: false,
                parts_fallback: false,
            },
            false,
        ),
        (
            "digits + letters fallback",
            Variant {
                digits: true,
                hyphen: false,
                parts_fallback: false,
            },
            true,
        ),
        (
            "hyphen only, no parts fallback",
            Variant {
                digits: false,
                hyphen: true,
                parts_fallback: false,
            },
            false,
        ),
        (
            "hyphen only + parts fallback",
            Variant {
                digits: false,
                hyphen: true,
                parts_fallback: true,
            },
            false,
        ),
        (
            "both, no fallbacks",
            Variant {
                digits: true,
                hyphen: true,
                parts_fallback: false,
            },
            false,
        ),
        (
            "both + parts fallback",
            Variant {
                digits: true,
                hyphen: true,
                parts_fallback: true,
            },
            false,
        ),
        (
            "both + parts + letters fallback",
            Variant {
                digits: true,
                hyphen: true,
                parts_fallback: true,
            },
            true,
        ),
    ];

    let mut base_count = 0usize;
    println!("{:<34} {:>10} {:>10} {:>12}", "variant", "flagged", "delta", "delta%");
    for (name, v, letters_fb) in variants {
        let mut memo: HashMap<String, bool> = HashMap::new();
        let mut flagged = 0usize;
        for line in &corpus {
            for t in tokenize(line, v) {
                let ok = if let Some(&k) = memo.get(&t) {
                    k
                } else {
                    let k = known(&t, v.parts_fallback, letters_fb);
                    memo.insert(t, k);
                    k
                };
                if !ok {
                    flagged += 1;
                }
            }
        }
        if name.starts_with("baseline") {
            base_count = flagged;
        }
        let delta = flagged as i64 - base_count as i64;
        println!(
            "{:<34} {:>10} {:>+10} {:>+11.1}%",
            name,
            flagged,
            delta,
            100.0 * delta as f64 / base_count.max(1) as f64
        );
    }
    println!("\ncorpus lines = {}", corpus.len());
}
