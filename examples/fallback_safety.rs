//! Safety check for the hybrid fallback: when spellbook's edit pass finds
//! nothing for an *ordinary English* typo, does a medical-only `SymSpell` index
//! answer with a drug name?
//!
//! This is the failure mode that would make a medical-only index unsafe: the
//! fallback fires precisely on the words the cheap path could not resolve, so any
//! garbage it emits is garbage the user would actually be offered.
#![expect(clippy::print_stdout, reason = "a measurement tool: its report is the stdout output")]
#![expect(
    clippy::unwrap_used,
    reason = "a one-off measurement tool should abort loudly if a bundled dictionary fails to parse"
)]
#![expect(
    clippy::arithmetic_side_effects,
    reason = "counters bounded by the corpus size, far below usize::MAX"
)]

use spellbook::Dictionary;

#[path = "../benches/common/mod.rs"]
mod common;
use common::{
    Sample,
    build_corpus,
    dic_words,
};

fn suggest_edit_only(dict: &Dictionary, word: &str, out: &mut Vec<String>) {
    dict.suggester().with_ngram_suggestions(false).suggest(word, out);
}

fn main() {
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let en_words = dic_words(common::EN_US_DIC);
    let med_words = dic_words(common::MEDICAL_DIC);

    let mut med_ss = symspell_rs::SymSpell::new(2, None, 5, 1);
    for w in &med_words {
        med_ss.create_dictionary_entry(w.clone(), 1);
    }
    let mut en_ss = symspell_rs::SymSpell::new(2, None, 5, 1);
    for w in &en_words {
        en_ss.create_dictionary_entry(w.clone(), 1);
    }

    let corpus: Vec<Sample> = build_corpus(&en_words, 60, 0x3B1);
    let mut out = Vec::new();
    let mut gaps = 0usize;
    let mut med_wrong = 0usize;
    let mut en_wrong = 0usize;
    let mut shown = 0usize;

    println!("en_US typos where the edit pass found NOTHING (the fallback's input):");
    for s in &corpus {
        suggest_edit_only(&base, &s.typo, &mut out);
        if !out.is_empty() {
            continue;
        }
        gaps += 1;
        let med: Vec<String> = med_ss
            .lookup(&s.typo, symspell_rs::Verbosity::Closest, 2, &None, Some(3), false)
            .into_iter()
            .map(|x| x.term)
            .collect();
        let en: Vec<String> = en_ss
            .lookup(&s.typo, symspell_rs::Verbosity::Closest, 2, &None, Some(3), false)
            .into_iter()
            .map(|x| x.term)
            .collect();
        if !med.iter().any(|t| t.eq_ignore_ascii_case(&s.truth)) {
            med_wrong += 1;
        }
        if !en.iter().any(|t| t.eq_ignore_ascii_case(&s.truth)) {
            en_wrong += 1;
        }
        if shown < 12 {
            shown += 1;
            println!("  {:<14} truth={:<16} medIdx={:?}", s.typo, s.truth, med);
            println!("  {:<14} {:<16} enIdx  ={:?}", "", "", en);
        }
    }
    println!(
        "\n{gaps} of {} en_US typos reached the fallback. medical-index missed truth {med_wrong}/{gaps}; en_US-index missed {en_wrong}/{gaps}",
        corpus.len()
    );
}
