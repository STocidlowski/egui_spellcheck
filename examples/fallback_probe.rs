//! Targeted safety probe: for inputs the edit pass cannot resolve at all, what
//! does a medical-only `SymSpell` index offer? These are words chosen to be far
//! from any dictionary entry, which is where a fuzzy index is most likely to
//! invent something.
#![expect(clippy::print_stdout, reason = "a measurement tool: its report is the stdout output")]
#![expect(
    clippy::unwrap_used,
    reason = "a one-off measurement tool should abort loudly if a bundled dictionary fails to parse"
)]

use spellbook::Dictionary;

#[path = "../benches/common/mod.rs"]
mod common;
use common::dic_words;

fn main() {
    let base = Dictionary::new(common::EN_US_AFF, common::EN_US_DIC).unwrap();
    let med_words = dic_words(common::MEDICAL_DIC);
    let mut ss = symspell_rs::SymSpell::new(2, None, 5, 1);
    for w in &med_words {
        ss.create_dictionary_entry(w.clone(), 1);
    }

    // Random-ish strings and non-words: nothing here should match a drug name.
    let probes = [
        "zzqx",
        "qwertyuiop",
        "asdfgh",
        "xxxxxxx",
        "hjkl",
        "zxcvbnm",
        "qqq",
        "jjjj",
        "patient",
        "metformin",
        "tylenol",
        "ibuprofen",
        "aspirn",
    ];
    let mut out = Vec::new();
    println!("{:<14} {:>10}  fallback(medical-index) output", "input", "editpass");
    for p in &probes {
        base.suggester().with_ngram_suggestions(false).suggest(p, &mut out);
        let edit_n = out.len();
        out.clear();
        let med: Vec<String> = if edit_n == 0 {
            ss.lookup(p, symspell_rs::Verbosity::Closest, 2, &None, Some(5), false)
                .into_iter()
                .map(|x| x.term)
                .collect()
        } else {
            Vec::new()
        };
        println!(
            "{:<14} {:>10}  {:?}",
            p,
            edit_n,
            if med.is_empty() {
                "—".to_owned()
            } else {
                format!("{med:?}")
            }
        );
    }
}
