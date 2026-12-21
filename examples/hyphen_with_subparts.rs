//! Does hyphen-keeping still pay once the generator emits hyphen sub-parts?
//!
//! ```text
//! cargo run --release --features medical-en --example hyphen_with_subparts -- /tmp/corpus.txt
//! ```
//!
//! The dictionary agent is adding each hyphenated headword's sub-parts as
//! separate entries. That changes the calculus: if `Cheyne` and `Stokes` are
//! themselves known, a tokenizer that *splits* on hyphens can resolve
//! `Cheyne-Stokes` too, and keeping the hyphen may no longer be necessary.
//!
//! This simulates that dictionary state (by appending the sub-parts to an
//! in-memory copy of `medical.dic`) and re-runs the tokenizer comparison against
//! it, so the decision is made against the post-fix dictionary rather than the
//! current one.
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
    reason = "byte offsets within a line and counters bounded by the corpus size cannot overflow"
)]

use spellbook::Dictionary;
use std::{
    collections::{
        HashMap,
        HashSet,
    },
    io::BufRead as _,
};

#[path = "../benches/common/mod.rs"]
mod common;

fn tokenize(text: &str, keep_hyphen: bool, digits: bool) -> Vec<String> {
    const ORDINALS: [&str; 4] = ["th", "st", "nd", "rd"];
    let is_wc = |c: char| c.is_alphabetic() || c == '\'' || c == '\u{2019}' || (digits && c.is_ascii_digit());
    let mut out = Vec::new();
    let mut start: Option<usize> = None;
    for (i, ch) in text.char_indices() {
        if is_wc(ch) {
            if start.is_none() {
                start = Some(i);
            }
            continue;
        }
        let Some(s) = start else { continue };
        if keep_hyphen && ch == '-' && text[i + ch.len_utf8()..].starts_with(is_wc) {
            continue;
        }
        let word = &text[s..i];
        let trim = |c: char| c == '\'' || c == '\u{2019}' || (keep_hyphen && c == '-');
        let mut trimmed = word.trim_matches(trim);
        if trimmed.is_empty() || !trimmed.chars().any(char::is_alphabetic) {
            start = None;
            continue;
        }
        if digits {
            let nd = trimmed.bytes().take_while(u8::is_ascii_digit).count();
            if nd > 0 {
                let rest = &trimmed[nd..];
                let ord = ORDINALS
                    .iter()
                    .any(|s| rest.len() == s.len() && rest.eq_ignore_ascii_case(s));
                if !ord {
                    trimmed = rest;
                }
            }
        }
        if !trimmed.is_empty() && trimmed.chars().any(char::is_alphabetic) {
            out.push(trimmed.to_owned());
        }
        start = None;
    }
    if let Some(s) = start {
        let trim = |c: char| c == '\'' || c == '\u{2019}' || (keep_hyphen && c == '-');
        let t = text[s..].trim_matches(trim);
        if !t.is_empty() && t.chars().any(char::is_alphabetic) {
            out.push(t.to_owned());
        }
    }
    out
}

fn main() {
    let path = std::env::args().nth(1).unwrap_or_else(|| "/tmp/corpus.txt".into());
    let corpus: Vec<String> = std::io::BufReader::new(std::fs::File::open(&path).expect("no corpus"))
        .lines()
        .map(|l| l.unwrap())
        .collect();

    let en = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();

    // Current medical dictionary, and a simulated post-fix one with every
    // hyphenated headword's sub-parts appended as plain entries.
    let med_now = Dictionary::new(common::MEDICAL_AFF, common::MEDICAL_DIC).unwrap();
    let mut extra: HashSet<String> = HashSet::new();
    // `dic_entry_lines` skips the `#` provenance header and the count line, so
    // neither is mistaken for a headword here.
    for line in common::dic_entry_lines(common::MEDICAL_DIC) {
        let w = line.split('/').next().unwrap_or("").trim();
        if w.contains('-') {
            for p in w.split('-') {
                if p.chars().count() >= 2 && p.chars().all(char::is_alphabetic) {
                    extra.insert(p.to_owned());
                }
            }
        }
    }
    let mut lines: Vec<String> = common::dic_entry_lines(common::MEDICAL_DIC)
        .map(str::to_owned)
        .collect();
    let before = lines.len();
    #[expect(
        clippy::iter_over_hash_type,
        reason = "the order of appended dictionary entries does not affect lookups"
    )]
    for p in &extra {
        lines.push(p.clone());
    }
    let sim_dic = format!("{}\n{}\n", lines.len(), lines.join("\n"));
    let med_fixed = Dictionary::new(common::MEDICAL_AFF, &sim_dic).unwrap();
    println!(
        "simulated generator fix: +{} sub-part entries ({} -> {})",
        extra.len(),
        before,
        lines.len()
    );

    for (dict_name, med) in [("current med.dic", &med_now), ("+ sub-parts", &med_fixed)] {
        println!("\n=== medical dictionary: {dict_name} ===");
        // (keep_hyphen, digits, parts_fallback, letters_fallback)
        for &(keep, digits, parts, letters_fb) in &[
            (false, false, false, false),
            (true, false, false, false),
            (true, false, true, false),
            (true, true, true, true),
            (false, true, false, true),
        ] {
            let mut memo: HashMap<String, bool> = HashMap::new();
            let mut flagged = 0usize;
            for line in &corpus {
                for t in tokenize(line, keep, digits) {
                    let ok = if let Some(&k) = memo.get(&t) {
                        k
                    } else {
                        let mut k = en.check(&t) || med.check(&t);
                        if !k && parts && t.contains('-') {
                            let ps: Vec<&str> = t.split('-').filter(|p| !p.is_empty()).collect();
                            k = ps.len() >= 2 && ps.iter().all(|p| en.check(p) || med.check(p));
                        }
                        if !k && letters_fb && t.chars().any(|c| c.is_ascii_digit()) {
                            let l: String = t.chars().filter(|c| !c.is_ascii_digit() && *c != '-').collect();
                            k = !l.is_empty() && l.chars().all(char::is_alphabetic) && (en.check(&l) || med.check(&l));
                        }
                        memo.insert(t, k);
                        k
                    };
                    if !ok {
                        flagged += 1;
                    }
                }
            }
            println!(
                "  keep_hyphen={keep:<5} digits={digits:<5} parts={parts:<5} letters={letters_fb:<5} flagged={flagged}"
            );
        }
    }
    println!("\ncorpus lines = {}", corpus.len());
}
