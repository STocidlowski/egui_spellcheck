//! SymSpell-backed fallback for the suggestion path (`fast-suggest` feature).
//!
//! ## Why this exists
//!
//! `spellbook`'s suggester has a good structure and one bad step. It runs a fast
//! affix-aware edit-distance pass, and only if that finds nothing high-quality
//! does it fall back to an ngram scan of the entire word list
//! (`spellbook/src/suggester/ngram.rs:82`, gated on `!hq_suggestions` at
//! `suggester.rs:205`). That fallback is O(N) in dictionary size, which is what
//! makes `suggest` slow: measured in-repo at ~38 ms p50 / ~84 ms p99 for the
//! merged base+medical path, and up to ~1.2 s for the base dictionary alone on
//! long words. On the 48-word medical corpus the fallback now costs ~764 ms per
//! pass where the hybrid costs ~4 ms.
//!
//! spellbook exposes `Suggester::with_ngram_suggestions(false)`, so the fallback
//! can simply be switched off. Turning it off alone is a ~40x speedup but costs
//! recall, because the fallback was doing real work: on the medical list, top-8
//! recall of the correct word drops from 99.1% to 98.4%.
//!
//! This module supplies a replacement fallback with the same role but O(1)-ish
//! lookup: a SymSpell delete index built from the medical vocabulary. Keeping
//! spellbook for `check` and for the edit pass preserves affix-aware morphology
//! (which SymSpell, fed only raw `.dic` stems, cannot model), and the index is
//! consulted only for the words the cheap pass genuinely could not resolve.
//!
//! ## Measured tradeoff (see `benches/hybrid.rs`, `examples/prefix_tuning.rs`)
//!
//! Re-measured 2026-12-08 against the regenerated 27,756-entry dictionary, top-8
//! recall of the ground-truth word over 800 medical typos:
//!
//! | path | medical top-8 recall |
//! |---|---|
//! | spellbook, ngram on (the slow fallback this replaces) | 99.1% |
//! | spellbook, ngram off (edit pass alone) | 98.4% |
//! | spellbook edit pass + this index | 99.0% |
//!
//! The point is that the index recovers nearly all of the recall that switching
//! the ngram fallback off would otherwise cost, at a fraction of the cost. The
//! 0.1-point gap between the first and third rows is not distinguishable from
//! noise at n=800.
//!
//! Earlier figures here (93.6% / 82.0% / 94.8%) were measured against the
//! previous 25,703-entry dictionary and no longer reproduce: the regenerated
//! dictionary's hyphen sub-part and lowercase headwords made the edit pass alone
//! substantially stronger, which compresses the gap between all three rows.
//!
//! Cost, measured on the same build: ~14 MiB resident and ~136 ms one-time build
//! at `prefix_length = 5`. Recall was previously measured flat across
//! `prefix_length` 5/6/7 while RSS went 12 -> 20 -> 34 MiB, so 5 is the right
//! setting. (`benches/hybrid.rs` builds its index at `prefix_length = 7`, which
//! is why its recall column is comparable to but not identical to the shipped
//! configuration.)
//!
//! ## Why the index is medical-only
//!
//! Indexing `en_US` as well would cost ~63 MiB and, measured, changed en_US
//! recall by -0.3 points (95.5% -> 95.2%) — spellbook's edit pass already covers
//! ordinary English well, so the ngram fallback almost never fires there. It also
//! avoids a clinical-safety hazard: a fuzzy index over a drug-name vocabulary will
//! invent drug names for non-words. Probing inputs the edit pass cannot resolve
//! (`examples/fallback_probe.rs`) shows `ibuprofen` -> `["suprofen", "truprofen"]`
//! and `hjkl` -> `["hekla", "hcl", ...]`. Restricting the index to the medical
//! vocabulary means it can only ever be consulted for text the cheap pass already
//! failed on, and measured en_US typos reach that fallback 0/960 times.

#[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
use spellbook::Dictionary;

#[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
use symspell_rs::{SymSpell, Verbosity};

/// Prefix length for the delete index. 5 is chosen deliberately: recall was
/// measured flat at 5, 6 and 7 while resident memory was 12 / 20 / 34 MiB, so 5
/// buys the same recall for the least memory. That sweep (`examples/prefix_tuning.rs`)
/// was run against the previous 25,703-entry dictionary and has not been re-run
/// since the 2026-12-08 regeneration; the memory scaling is a property of the
/// index structure, not of the vocabulary, so the choice still holds.
#[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
const PREFIX_LENGTH: usize = 5;

/// Maximum edit distance for both index construction and lookup. 2 matches
/// Damerau-Levenshtein-2, the range in which realistic typos live.
#[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
const MAX_EDIT_DISTANCE: usize = 2;

/// How many fallback candidates to request from SymSpell. The context menu shows
/// 8 suggestions total, so anything beyond this is discarded anyway.
#[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
const MAX_FALLBACK_RESULTS: usize = 8;

/// The medical vocabulary indexed for fast fallback suggestions.
///
/// Built from the raw `.dic` stems, which is the only vocabulary spellbook
/// exposes to us: `spellbook::Checker::words` is `pub(crate)`, so the affix-
/// expanded word list cannot be enumerated from outside the crate. That is the
/// honest limitation of this design — the index knows stems, not inflections —
/// and it is acceptable precisely because the index is a *fallback* behind
/// spellbook's affix-aware edit pass.
#[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
struct MedicalIndex {
    symspell: SymSpell,
}

#[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
impl MedicalIndex {
    fn build(dic: &str) -> Self {
        let mut symspell = SymSpell::new(MAX_EDIT_DISTANCE, None, PREFIX_LENGTH, 1);
        // Hunspell `.dic` format: a word-count line, then one `word[/affix flags]`
        // entry per line. Frequencies are not part of the format, so every term
        // gets count 1; SymSpell then ranks equal-distance candidates by
        // insertion order rather than by real frequency. Noted as a limitation.
        //
        // The count line is NOT necessarily the first line: the generator writes a
        // `#`-prefixed provenance header above it, and spellbook skips `#` lines
        // both before the count and between entries (`aff/parser.rs`, `Lines::new`
        // and `advance_line`). Skipping a fixed one line instead indexes the header
        // fragments as vocabulary -- measured with the 2026-12-08 build, that put
        // `27756` (the count) and four `# ...` fragments into the index, and
        // `suggest("27757")` then returned `["27756"]` as a real suggestion.
        for line in super::dic_entry_lines(dic) {
            let word = line.split('/').next().unwrap_or("").trim();
            if word.is_empty() {
                continue;
            }
            symspell.create_dictionary_entry(word.to_owned(), 1);
        }
        Self { symspell }
    }

    fn suggest(&self, word: &str) -> Vec<String> {
        self.symspell
            .lookup(
                word,
                Verbosity::Closest,
                MAX_EDIT_DISTANCE,
                &None,
                Some(MAX_FALLBACK_RESULTS),
                false,
            )
            .into_iter()
            .map(|s| s.term)
            .collect()
    }
}

/// Process-wide lazily built index. Built on first use (which happens on the
/// background suggestion thread, not the UI thread) and cached thereafter.
///
/// A build failure is impossible in practice (`create_dictionary_entry` returns
/// `false` for a duplicate rather than erroring), so there is no error path to
/// propagate; if the index ever ends up empty we simply behave as if the feature
/// were off.
#[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
fn medical_index() -> Option<&'static MedicalIndex> {
    static INDEX: std::sync::OnceLock<Option<MedicalIndex>> = std::sync::OnceLock::new();
    INDEX
        .get_or_init(|| {
            let idx = MedicalIndex::build(super::MEDICAL_DIC);
            if idx.symspell.get_dictionary_size() == 0 {
                log::error!("fast-suggest: medical index is empty, falling back to spellbook");
                None
            } else {
                Some(idx)
            }
        })
        .as_ref()
}

/// Force the medical index to be built now rather than on first use.
///
/// Called from `warm_engines()`, so the one-time build (~136 ms measured, see the
/// module docs) is paid during `prewarm()` instead of on the first right-click
/// that happens to need a fallback. Idempotent and cheap when the index already
/// exists, since [`medical_index`] caches into a `OnceLock`.
///
/// On native this runs on the warm-up thread, so the cost is invisible. On
/// `wasm32` `prewarm()` is documented to run eagerly on the calling thread, so
/// the cost lands there — still a better place than the first context menu.
#[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
pub(crate) fn warm_index() {
    let _ = medical_index();
}

/// Whether the fast path is active: the feature is on *and* the index built.
///
/// Test-only: the production path relies on [`suggest`] returning `None` when the
/// index is unavailable, so there is no non-test caller, and keeping an unused
/// accessor would be dead weight.
#[cfg(all(test, feature = "fast-suggest", feature = "medical-en"))]
pub(crate) fn enabled() -> bool {
    medical_index().is_some()
}

/// Suggestions from the edit pass only, with spellbook's O(N) ngram fallback
/// switched off. This is the cheap first step of the fast path.
#[cfg(feature = "fast-suggest")]
fn edit_only_suggest(dict: &Dictionary, word: &str, out: &mut Vec<String>) {
    dict.suggester()
        .with_ngram_suggestions(false)
        .suggest(word, out);
}

/// The fast suggestion path: spellbook's affix-aware edit pass first, and the
/// SymSpell index only when that pass found nothing.
///
/// Only compiled where it is called (the `fast-suggest` + `medical-en` branch of
/// `CheckContext::suggestions`); there is deliberately no stub for the disabled
/// configuration, because the call site is gated by the same `cfg` and a stub
/// would just be dead code.
#[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
pub(crate) fn suggest(base: &Dictionary, medical: &Dictionary, word: &str) -> Option<Vec<String>> {
    let index = medical_index()?;
    let mut out = Vec::new();
    // Base dictionary first: its edit pass is affix-aware and covers ordinary
    // English, which is the bulk of clinical prose.
    edit_only_suggest(base, word, &mut out);
    // Then the medical edit pass, which knows drug/lab names.
    let mut med = Vec::new();
    edit_only_suggest(medical, word, &mut med);
    append_unique(&mut out, med);

    // The expensive index is consulted only when neither edit pass produced
    // anything -- exactly the condition spellbook uses to gate its own ngram
    // fallback, and the reason the hybrid costs ~the same as the cheap path.
    if out.is_empty() {
        append_unique(&mut out, index.suggest(word));
    }
    Some(out)
}

/// Append `extra` to `out`, skipping anything already present.
///
/// A `HashSet` is deliberately *not* used here: measured
/// (`examples/merge_cost.rs`), the linear scan is faster than a hash set at the
/// sizes these lists actually reach (mean 6.4 entries, max 78; the crossover is
/// around 500). spellbook caps suggestions at 16 per call (`aff.rs:16`), so the
/// lists stay small by construction.
///
/// Compiled wherever it is called: the `fast-suggest` path and the `medical-en`
/// merge, plus under `test` so the ordering contract stays covered in a minimal
/// feature build.
#[cfg(any(
    test,
    feature = "medical-en",
    all(feature = "fast-suggest", feature = "medical-en")
))]
pub(crate) fn append_unique(out: &mut Vec<String>, extra: Vec<String>) {
    for s in extra {
        if !out.contains(&s) {
            out.push(s);
        }
    }
}

/// Dedup helper used only by tests to pin the ordering contract that
/// [`append_unique`] must keep matching.
#[cfg(test)]
fn dedup_preserving_order(words: &[String]) -> Vec<String> {
    use std::collections::HashSet;
    let mut out: Vec<String> = Vec::with_capacity(words.len());
    let mut seen = HashSet::new();
    for w in words {
        if seen.insert(w.clone()) {
            out.push(w.clone());
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn append_unique_preserves_order_and_drops_duplicates() {
        let mut out = vec!["a".to_string(), "b".to_string()];
        append_unique(
            &mut out,
            vec![
                "b".to_string(),
                "c".to_string(),
                "a".to_string(),
                "d".to_string(),
            ],
        );
        assert_eq!(out, vec!["a", "b", "c", "d"]);
    }

    #[test]
    fn append_unique_is_a_noop_on_empty_input() {
        let mut out = vec!["a".to_string()];
        append_unique(&mut out, Vec::new());
        assert_eq!(out, vec!["a"]);
    }

    #[test]
    fn dedup_preserving_order_matches_append_unique() {
        let words = vec![
            "x".to_string(),
            "y".to_string(),
            "x".to_string(),
            "z".to_string(),
            "y".to_string(),
        ];
        let mut out = Vec::new();
        append_unique(&mut out, words.clone());
        assert_eq!(out, dedup_preserving_order(&words));
    }
}
