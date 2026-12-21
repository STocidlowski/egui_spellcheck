//! One-shot resident-memory probe. Run one configuration per process:
//!
//! ```text
//! cargo run --release --example mem_probe -- spellbook_medical
//! cargo run --release --example mem_probe -- symspell_medical_7
//! ```
//!
//! This exists because measuring several allocations in one process is
//! meaningless: glibc does not return freed pages to the OS, so every delta
//! after the first is polluted by the previous configuration's heap. Each
//! invocation here allocates exactly one thing and reports the delta against a
//! baseline sampled before the allocation.
//!
//! Built as an `example` rather than a bench so it can be run one-config-per-
//! process from a shell loop. It is not part of the library and pulls in
//! `symspell_rs` only through dev-dependencies.
#![expect(
    clippy::print_stdout,
    clippy::print_stderr,
    reason = "a measurement tool: it reports on stdout and prints usage errors on stderr"
)]
#![expect(
    clippy::unwrap_used,
    clippy::expect_used,
    reason = "a one-off measurement tool should abort loudly on a bad argument or missing procfs"
)]
#![expect(
    clippy::arithmetic_side_effects,
    clippy::as_conversions,
    clippy::cast_precision_loss,
    reason = "an RSS delta in KiB, converted to a float MiB figure for display"
)]

use spellbook::Dictionary;
use std::{
    hint::black_box,
    time::Instant,
};

const EN_US_AFF: &str = include_str!("../src/spell_check/dictionaries/en_US.aff");
const EN_US_DIC: &str = include_str!("../src/spell_check/dictionaries/en_US.dic");
const MEDICAL_AFF: &str = include_str!("../src/spell_check/dictionaries/medical.aff");
const MEDICAL_DIC: &str = include_str!("../src/spell_check/dictionaries/medical.dic");

/// Resident set size in KiB from `VmRSS` (already in kB, unlike `/proc/self/statm`,
/// whose page count would need a page size this kernel does not expose).
fn resident_kib() -> Option<u64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    status
        .lines()
        .find_map(|l| l.strip_prefix("VmRSS:"))
        .and_then(|r| r.trim().trim_end_matches(" kB").trim().parse().ok())
}

fn dic_words(dic: &str) -> Vec<String> {
    // Skip the `#`-comment provenance header *and* the word-count line, the way
    // spellbook's own parser does. Skipping a fixed one line would index the
    // header fragments and the count itself as words, inflating this count.
    let mut lines = dic.lines().peekable();
    while lines.peek().is_some_and(|l| l.trim_start().starts_with('#')) {
        lines.next();
    }
    lines.next(); // word-count line
    lines
        .filter(|l| !l.trim_start().starts_with('#'))
        .map(|line| line.split('/').next().unwrap_or(line).trim())
        .filter(|w| !w.is_empty())
        .map(str::to_owned)
        .collect()
}

fn main() {
    let mode = std::env::args().nth(1).unwrap_or_else(|| {
        eprintln!("usage: mem_probe <spellbook_en|spellbook_medical|symspell_medical_PL>");
        std::process::exit(2);
    });
    if !cfg!(target_os = "linux") {
        eprintln!("resident-size measurement needs procfs (linux)");
        std::process::exit(2);
    }
    let before = resident_kib().unwrap();

    #[expect(
        clippy::option_if_let_else,
        reason = "a three-way dispatch on the mode prefix; nested `map_or_else` calls would obscure it"
    )]
    let (label, build_ms, terms) = if let Some(pl) = mode.strip_prefix("symspell_medical_") {
        let pl: usize = pl.parse().expect("prefix_length must be a number");
        let words = dic_words(MEDICAL_DIC);
        let n = words.len();
        let t = Instant::now();
        let mut ss = symspell_rs::SymSpell::new(2, None, pl, 1);
        for w in &words {
            ss.create_dictionary_entry(w.clone(), 1);
        }
        black_box(ss.get_dictionary_size());
        // Keep it alive until after the RSS sample below.
        #[expect(
            clippy::mem_forget,
            reason = "deliberately leaked so the allocation is still resident when RSS is sampled"
        )]
        std::mem::forget(ss);
        (
            format!("symspell medical prefix_length={pl}"),
            t.elapsed().as_secs_f64() * 1000.0,
            n,
        )
    } else if let Some(pl) = mode.strip_prefix("symspell_en_") {
        let pl: usize = pl.parse().expect("prefix_length must be a number");
        let words = dic_words(EN_US_DIC);
        let n = words.len();
        let t = Instant::now();
        let mut ss = symspell_rs::SymSpell::new(2, None, pl, 1);
        for w in &words {
            ss.create_dictionary_entry(w.clone(), 1);
        }
        black_box(ss.get_dictionary_size());
        #[expect(
            clippy::mem_forget,
            reason = "deliberately leaked so the allocation is still resident when RSS is sampled"
        )]
        std::mem::forget(ss);
        (
            format!("symspell en_US prefix_length={pl}"),
            t.elapsed().as_secs_f64() * 1000.0,
            n,
        )
    } else {
        let (aff, dic, name) = if mode == "spellbook_en" {
            (EN_US_AFF, EN_US_DIC, "spellbook en_US")
        } else {
            (MEDICAL_AFF, MEDICAL_DIC, "spellbook medical")
        };
        let n = dic_words(dic).len();
        let t = Instant::now();
        let d = Dictionary::new(aff, dic).unwrap();
        let ms = t.elapsed().as_secs_f64() * 1000.0;
        black_box(d.check("statin"));
        #[expect(
            clippy::mem_forget,
            reason = "deliberately leaked so the allocation is still resident when RSS is sampled"
        )]
        std::mem::forget(d);
        (name.to_owned(), ms, n)
    };

    let after = resident_kib().unwrap();
    println!(
        "{label}: terms={terms} parse={build_ms:.1} ms RSS_delta=+{} KiB ({:.1} MiB)",
        after - before,
        (after - before) as f64 / 1024.0
    );
}
