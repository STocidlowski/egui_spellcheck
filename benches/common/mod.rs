//! Shared helpers for the `benches/` targets.
//!
//! Lives in a subdirectory (rather than `benches/common.rs`) so cargo does not
//! try to compile it as a benchmark target of its own.
//!
//! Everything here is deliberately dependency-free and *deterministic*: a
//! benchmark whose corpus changes between runs is not a baseline.

#![allow(dead_code)]

use std::path::Path;

/// Paths to the dictionaries shipped with the crate. The benchmark loads them
/// directly rather than going through the crate's private `include_str!`
/// constants, so the bench stays honest about *which* data it measured.
pub const EN_US_AFF: &str = include_str!("../../src/spell_check/dictionaries/en_US.aff");
pub const EN_US_DIC: &str = include_str!("../../src/spell_check/dictionaries/en_US.dic");
pub const MEDICAL_AFF: &str = include_str!("../../src/spell_check/dictionaries/medical.aff");
pub const MEDICAL_DIC: &str = include_str!("../../src/spell_check/dictionaries/medical.dic");

/// Word-length buckets used to bucket the corpus. Chosen to match the shape of
/// the two dictionaries (`en_US` peaks at 5-8 chars, medical at 9-12).
pub const BUCKETS: [(&str, usize, usize); 4] = [("1-4", 1, 4), ("5-8", 5, 8), ("9-12", 9, 12), ("13+", 13, usize::MAX)];

/// The four typo classes we care about. Transposition is listed first because it
/// is the single most common real-world typing error and the class where a
/// non-Damerau edit distance fails worst.
pub const TYPO_CLASSES: [&str; 4] = ["transposition", "deletion", "substitution", "insertion"];

/// A deterministic 64-bit xorshift RNG. `rand` would work, but a seeded LCG
/// makes the corpus byte-for-byte reproducible across runs and machines, which
/// is the whole point of a baseline.
pub struct Rng(u64);

impl Rng {
    pub const fn new(seed: u64) -> Self {
        // xorshift must never be seeded with 0 (it would stay 0 forever).
        Self(if seed == 0 { 0x9E37_79B9_7F4A_7C15 } else { seed })
    }

    pub const fn next_u64(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.0 = x;
        x
    }

    /// Uniform-ish `usize` in `[0, n)`. Modulo bias is irrelevant here (n is tiny
    /// compared to 2^64) and avoiding a dependency is worth more than perfect
    /// uniformity in a benchmark corpus.
    ///
    /// # Panics
    ///
    /// Panics if `n` is 0: an empty range has no value to return.
    pub fn below(&mut self, n: usize) -> usize {
        // `usize` -> `u64` is lossless on every supported target, and the result
        // is `< n`, so it always fits back into `usize`.
        let n64 = u64::try_from(n).unwrap_or(u64::MAX);
        let r = self.next_u64().checked_rem(n64);
        assert!(r.is_some(), "Rng::below(0): empty range");
        r.and_then(|r| usize::try_from(r).ok()).unwrap_or(0)
    }

    /// A random lowercase ASCII letter (one `below(26)` draw).
    fn letter(&mut self) -> char {
        LOWERCASE
            .get(self.below(LOWERCASE.len()))
            .map_or('a', |&b| char::from(b))
    }
}

/// The alphabet `Rng::letter` draws from, in the same order as `b'a' + k`.
const LOWERCASE: &[u8; 26] = b"abcdefghijklmnopqrstuvwxyz";

/// One corpus entry: a dictionary word, a misspelling of it, and metadata.
pub struct Sample {
    /// The correct word (the dictionary entry the typo was derived from). Used
    /// to score recall.
    pub truth: String,
    /// The misspelled input.
    pub typo: String,
    pub class: &'static str,
    pub bucket: &'static str,
}

/// Iterate the entry lines of a Hunspell `.dic`, skipping the `#`-comment
/// provenance header and the word-count line.
///
/// `medical.dic` opens with a `#`-prefixed provenance header above the count
/// line, so "skip one line" is not enough: the count line has to be found after
/// the comments, exactly the way spellbook's own parser does it
/// (`aff/parser.rs`, `Lines::new` / `advance_line`). Mirrors
/// `spell_check::dic_entry_lines` in the library.
pub fn dic_entry_lines(dic: &str) -> impl Iterator<Item = &str> {
    let mut lines = dic.lines().peekable();
    while lines.peek().is_some_and(|l| l.trim_start().starts_with('#')) {
        lines.next();
    }
    lines.next(); // the word-count line
    lines.filter(|l| !l.trim_start().starts_with('#'))
}

/// Strip Hunspell affix flags (`word/NS`) and the header/count lines.
pub fn dic_words(dic: &str) -> Vec<String> {
    dic_entry_lines(dic)
        .map(|line| line.split('/').next().unwrap_or(line).trim())
        .filter(|w| !w.is_empty())
        // Keep only plain alphabetic words: apostrophes, hyphens and digits make
        // the mutation logic below ambiguous about what a "character" is.
        .filter(|w| w.chars().all(|c| c.is_ascii_alphabetic()))
        .map(str::to_owned)
        .collect()
}

fn bucket_of(len: usize) -> &'static str {
    BUCKETS
        .iter()
        .find(|(_, lo, hi)| len >= *lo && len <= *hi)
        .map(|(name, _, _)| *name)
        .unwrap_or("1-4")
}

/// Apply `class` to `word`, returning `None` when the word is too short for that
/// mutation to be meaningful (e.g. you cannot transpose a 2-char word in a way
/// that produces a distinct string).
#[expect(
    clippy::unreachable,
    reason = "an unknown typo class is a typo in the caller's class list; failing loudly beats silently building a smaller corpus"
)]
fn mutate(word: &str, class: &str, rng: &mut Rng) -> Option<String> {
    let chars: Vec<char> = word.chars().collect();
    let n = chars.len();
    // Transposition needs >= 3 so the swapped result differs from the original
    // and the swap is not at a degenerate edge; the rest need >= 2.
    let min = if class == "transposition" { 3 } else { 2 };
    if n < min {
        return None;
    }
    let mut out = chars.clone();
    match class {
        "transposition" => {
            // Swap a random adjacent pair away from the first character, so the
            // typo does not also change the word's initial letter (which would
            // make it a different error class in practice).
            // `n >= 3` here, so `i` is in `1..n-1` and `i + 1 < n`.
            let i = rng.below(n.saturating_sub(2)).saturating_add(1);
            out.swap(i, i.saturating_add(1));
        }
        "deletion" => {
            let i = rng.below(n);
            out.remove(i);
        }
        "substitution" => {
            let i = rng.below(n);
            let orig = *chars.get(i)?;
            // Replace with a *different* letter, else the "typo" is the word.
            let mut c = loop {
                let c = rng.letter();
                if c != orig {
                    break c;
                }
            };
            // Preserve the original's case so we do not accidentally introduce a
            // case error on top of the letter error.
            if orig.is_ascii_uppercase() {
                c = c.to_ascii_uppercase();
            }
            *out.get_mut(i)? = c;
        }
        "insertion" => {
            let i = rng.below(n);
            let orig = *chars.get(i)?;
            let mut c = loop {
                let c = rng.letter();
                if c != orig {
                    break c;
                }
            };
            if orig.is_ascii_uppercase() {
                c = c.to_ascii_uppercase();
            }
            out.insert(i, c);
        }
        _ => unreachable!("unknown typo class {class}"),
    }
    let mutated: String = out.into_iter().collect();
    (mutated != word).then_some(mutated)
}

/// Build a corpus of `per_cell` samples for every (bucket, typo-class) cell.
///
/// Words are drawn from `words` by striding, so the sample covers the whole
/// alphabetically-sorted dictionary rather than clustering in one region.
pub fn build_corpus(words: &[String], per_cell: usize, seed: u64) -> Vec<Sample> {
    let mut rng = Rng::new(seed);
    let mut out = Vec::new();
    for &(bucket, lo, hi) in &BUCKETS {
        let pool: Vec<&String> = words
            .iter()
            .filter(|w| {
                let l = w.chars().count();
                l >= lo && l <= hi
            })
            .collect();
        if pool.is_empty() {
            continue;
        }
        for &class in &TYPO_CLASSES {
            let mut made = 0usize;
            // Stride across the pool; `+1` guards against a pool smaller than
            // the stride so we never divide by zero.
            let stride = pool.len().checked_div(per_cell.max(1)).unwrap_or(0).max(1);
            let mut idx = rng.below(pool.len());
            // Bound the attempts so a bucket full of too-short words cannot spin.
            for _ in 0..per_cell.saturating_mul(20).max(40) {
                if made >= per_cell {
                    break;
                }
                // `pool` is non-empty (checked above), so the index is in range.
                let Some(&word) = idx.checked_rem(pool.len()).and_then(|j| pool.get(j)) else {
                    break;
                };
                idx = idx.saturating_add(stride);
                if let Some(typo) = mutate(word, class, &mut rng) {
                    out.push(Sample {
                        truth: word.clone(),
                        typo,
                        class,
                        bucket,
                    });
                    made = made.saturating_add(1);
                }
            }
        }
    }
    out
}

/// Resident set size of this process in KiB, read from `VmRSS` in
/// `/proc/self/status`.
///
/// `VmRSS` is reported directly in kB, which avoids the `/proc/self/statm`
/// approach (resident *pages*) needing a page size — and `/proc/self/page_size`
/// does not exist on this kernel, so the statm route silently assumed 4096.
/// Returns `None` on platforms without procfs (macOS, WASM) so callers can skip
/// the measurement instead of reporting a fabricated zero.
pub fn resident_kib() -> Option<u64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    for line in status.lines() {
        if let Some(rest) = line.strip_prefix("VmRSS:") {
            return rest.trim().trim_end_matches(" kB").trim().parse().ok();
        }
    }
    None
}

/// Whether the current platform can report resident size.
pub const RESIDENT_SUPPORTED: bool = cfg!(target_os = "linux");

/// Sanity-check that the dictionary files are present and non-trivial, so a
/// mis-pointed `include_str!` fails loudly instead of benchmarking nothing.
pub fn assert_dictionaries_sane() {
    assert!(
        EN_US_DIC.lines().count() > 40_000,
        "en_US.dic looks truncated: {} lines",
        EN_US_DIC.lines().count()
    );
    assert!(
        MEDICAL_DIC.lines().count() > 10_000,
        "medical.dic looks truncated: {} lines",
        MEDICAL_DIC.lines().count()
    );
    assert!(Path::new("Cargo.toml").exists(), "benches must run from the crate root");
}
