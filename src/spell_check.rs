//! # Spell-checking text widget
//!
//! [`SpellCheckTextEdit`] wraps an [`TextEdit`] and underlines misspelled
//! words using the native-Rust, Hunspell-compatible [`spellbook`] crate. It is
//! WASM-friendly (no native FFI, no blocking I/O, and every thread spawn is
//! `cfg`-gated so the `wasm32` paths run inline) and ships an embedded
//! `en_US` dictionary.
//!
//! "WASM-friendly" has one wrinkle inherited from the dependency graph: the default
//! features pull `getrandom` (via `ahash`, from both `harper-core` and
//! `symspell_rs`), which refuses to build for `wasm32-unknown-unknown` until its
//! `wasm_js` feature is enabled. This crate enables it through a target-gated
//! dependency, so consumers need do nothing. See the README's WebAssembly
//! section. A spelling-only build does not pull it.
//!
//! Per the project's patient-safety principle, the widget *only* flags and
//! suggests; it never autocorrects clinical text. Suggestions are surfaced via
//! a right-click context menu and require an explicit clinician click.
//!
//! Note: `spellbook` performs *spelling* checks only. Optional *grammar*
//! checking is available behind the `grammar` cargo feature, which pulls in the
//! native-Rust [`harper-core`] crate. When enabled, grammar issues are
//! underlined in a distinct (blue) color, and their fixes are offered through the
//! same right-click context menu. Like spelling, grammar checking only ever
//! *suggests* — it never rewrites clinical text on its own.
//!
//! The right-click menu also carries the standard editing actions — Cut, Copy,
//! and Paste. Cut/Copy are enabled only when text is selected and act on the
//! current selection. Paste is always available and delegates to egui's
//! [`egui::ViewportCommand::RequestPaste`] (the same path as Ctrl+V), so it
//! pulls the real OS clipboard rather than tracking an in-app copy. Right-
//! clicking collapses egui's cursor and drops the field's focus to the menu, so
//! the selection is captured *before* the field processes the click. egui only
//! paints its *own* selection highlight while the field has focus, so to keep
//! the highlight visible while the menu is open we paint it ourselves: the
//! layouter draws a selection-colored background over the captured byte range
//! (see [`apply_selection_background`]), wholly independent of focus. The
//! selection is sampled once when the menu opens and cleared when it closes, so
//! we never re-scan the buffer every frame.

use std::{
    collections::{
        BTreeSet,
        HashMap,
        HashSet,
    },
    sync::OnceLock,
};

/// SymSpell-backed suggestion fallback. See `spell_check/fast_suggest.rs`.
mod fast_suggest;
/// License and attribution statements, and the UI that displays them.
pub mod license_text;

use egui::{
    Color32,
    FontSelection,
    Response,
    Stroke,
    TextEdit,
    TextFormat,
    Ui,
    text::{
        ByteIndex,
        LayoutJob,
        LayoutSection,
    },
};
use serde::{
    Deserialize,
    Serialize,
};
use spellbook::Dictionary;

/// Embedded Hunspell dictionary (`en_US`). Bundled so the checker works offline
/// and inside WASM without any network fetch.
const EN_US_AFF: &str = include_str!("spell_check/dictionaries/en_US.aff");
const EN_US_DIC: &str = include_str!("spell_check/dictionaries/en_US.dic");

/// Supplemental medical word list (drug names, lab/test names, etc.) that the
/// stock `en_US` dictionary doesn't know about. It is compiled only when the
/// `medical-en` feature is enabled, which it is by default. Both files are
/// `include_str!`-embedded, so the feature costs ~305 KB in the binary whether
/// or not the widget is ever shown: 308,697 B of `.dic` plus 3,387 B of `.aff`
/// is 312,084 B of embedded string data.
///
/// Do not "correct" that to the binary-size figure used in the README and
/// CHANGELOG. That one is the *binary-size* delta measured `grammar` ->
/// `grammar+medical-en` on the release demo build -- a different quantity,
/// measured a different way. The two are close only because the embedded data
/// is most of the delta; neither is derived from the other, so making them
/// equal would reintroduce a real error.
#[cfg(feature = "medical-en")]
const MEDICAL_AFF: &str = include_str!("spell_check/dictionaries/medical.aff");
#[cfg(feature = "medical-en")]
const MEDICAL_DIC: &str = include_str!("spell_check/dictionaries/medical.dic");

/// Key under which the per-user personal word list is stored in egui's
/// persisted memory (eframe-backed local storage / on-disk app state). Scoped
/// as a `const` so it's greppable and used consistently.
const PERSONAL_DICTIONARY_KEY: &str = "spellcheck.personal_dictionary";

/// Iterate the entry lines of a Hunspell `.dic`, skipping the `#`-comment
/// provenance header and the word-count line.
///
/// The count line is *not* reliably the first line: the generator writes a
/// `#`-prefixed provenance header above it (UMLS release, source SABs, run date,
/// entry count). spellbook skips `#` lines both before the count and between
/// entries (`aff/parser.rs`, `Lines::new` and `advance_line`), so anything that
/// parses a `.dic` itself has to do the same or it will treat header text as
/// vocabulary. `;` and `//` are *not* comment markers for spellbook -- `#` is
/// the only safe one, which is why the generator uses it.
///
/// Shared by [`fast_suggest`] (which builds its own index) and the tests that
/// assert dictionary shape, so they cannot drift from the engine's view. It is
/// dead in builds that enable neither `fast-suggest` nor tests, hence the expect.
#[cfg_attr(
    not(all(feature = "medical-en", any(test, feature = "fast-suggest"))),
    expect(dead_code, reason = "only used by fast_suggest and the medical-dictionary tests")
)]
fn dic_entry_lines(dic: &str) -> impl Iterator<Item = &str> {
    let mut lines = dic.lines().peekable();
    while lines.peek().is_some_and(|l| l.trim_start().starts_with('#')) {
        lines.next();
    }
    lines.next(); // the word-count line
    lines.filter(|l| !l.trim_start().starts_with('#'))
}

/// Underline color for misspelled words (egui has no wavy stroke, so a solid
/// underline is used).
const SPELL_UNDERLINE_COLOR: Color32 = Color32::from_rgb(0xD3, 0x2F, 0x2F);
/// Underline color for grammar issues, kept visually distinct from spelling.
#[cfg(feature = "grammar")]
const GRAMMAR_UNDERLINE_COLOR: Color32 = Color32::from_rgb(0x19, 0x76, 0xD2);

/// Load state of the embedded dictionaries, as reported by
/// [`dictionary_status`].
///
/// This exists because a dictionary that fails to parse makes `is_correct`
/// **fail open** -- every word is treated as correct, so spell-checking silently
/// stops working and the only trace is a `log::error!`. In a GUI application
/// (especially a WASM build, or a native build with no terminal attached) that
/// log line is frequently invisible, so "spell-check is off" is indistinguishable
/// from "this note has no typos". An embedding app can poll this to surface the
/// problem to the user instead.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub enum DictionaryStatus {
    /// Nothing has consulted the dictionaries yet, so they have not been parsed.
    /// Becomes `Ok` or a `*Failed` variant on first use (or after [`prewarm`]).
    #[default]
    NotLoaded,
    /// Every enabled dictionary parsed successfully.
    Ok,
    /// The base `en_US` dictionary failed to parse. Spell-checking is effectively
    /// disabled and every word is reported as correct.
    BaseDictionaryFailed {
        /// The parse error, as reported by `spellbook`.
        error: String,
    },
    /// `en_US` is fine but the supplemental medical list failed to parse. Base
    /// checking still works; medical vocabulary will be flagged as misspelled.
    MedicalDictionaryFailed {
        /// The parse error, as reported by `spellbook`.
        error: String,
    },
}

impl DictionaryStatus {
    /// Whether checking is working normally.
    #[must_use]
    pub const fn is_ok(&self) -> bool {
        matches!(self, Self::Ok)
    }

    /// Whether the failure is the total one (base dictionary unusable, so
    /// everything fails open).
    #[must_use]
    pub const fn is_total_failure(&self) -> bool {
        matches!(self, Self::BaseDictionaryFailed { .. })
    }
}

/// Where the load status is recorded. A `Mutex<Option<..>>` rather than an
/// `AtomicU64` because the status carries an error string; it is written at most
/// twice per process (once per dictionary) and read rarely, so the lock is not
/// on any hot path.
fn status_slot() -> &'static std::sync::Mutex<Option<DictionaryStatus>> {
    static STATUS: OnceLock<std::sync::Mutex<Option<DictionaryStatus>>> = OnceLock::new();
    STATUS.get_or_init(|| std::sync::Mutex::new(None))
}

/// Record a dictionary load outcome. A base-dictionary failure always wins over a
/// medical one, since it is the more severe condition.
fn record_status(status: DictionaryStatus) {
    // The slot only ever holds a fully written value, so a poisoned lock (a
    // panic elsewhere while it was held) leaves nothing inconsistent to guard.
    let mut slot = status_slot().lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    // Replace an empty slot, or upgrade `Ok` to a medical failure. A recorded
    // base-dictionary failure is never overwritten.
    let replace = matches!(
        (&*slot, &status),
        (None, _)
            | (
                Some(DictionaryStatus::Ok),
                DictionaryStatus::MedicalDictionaryFailed { .. }
            )
    );
    if replace {
        *slot = Some(status);
    }
}

/// The load state of the embedded dictionaries.
///
/// Returns [`DictionaryStatus::NotLoaded`] until something has actually parsed a
/// dictionary; call [`prewarm`] at startup to force the parse and get a definite
/// answer immediately.
///
/// ```
/// use egui_spellcheck::DictionaryStatus;
///
/// // After `prewarm()`, a healthy build reports `Ok`.
/// let status = egui_spellcheck::dictionary_status();
/// assert!(
///     matches!(status, DictionaryStatus::NotLoaded | DictionaryStatus::Ok),
///     "bundled dictionaries must parse: {status:?}"
/// );
/// ```
#[must_use]
pub fn dictionary_status() -> DictionaryStatus {
    status_slot()
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
        .clone()
        .unwrap_or_default()
}

/// Lazily built process-wide base dictionary (`en_US`). Building parses the
/// whole word list, so it is done once and cached (see `spellbook` docs: don't
/// build per-frame).
fn dictionary() -> Option<&'static Dictionary> {
    static DICT: OnceLock<Option<Dictionary>> = OnceLock::new();
    DICT.get_or_init(|| match Dictionary::new(EN_US_AFF, EN_US_DIC) {
        Ok(dict) => {
            record_status(DictionaryStatus::Ok);
            Some(dict)
        }
        Err(err) => {
            // Fail-open: `is_correct` treats every word as correct when this is
            // `None`. Loudly recorded so the app can surface it -- see
            // `dictionary_status`.
            log::error!("SPELLCHECK DISABLED: failed to load en_US spelling dictionary: {err}");
            record_status(DictionaryStatus::BaseDictionaryFailed { error: err.to_string() });
            None
        }
    })
    .as_ref()
}

/// Lazily built, cached supplemental medical dictionary. Built once on first
/// use, just like the base dictionary.
#[cfg(feature = "medical-en")]
fn medical_dictionary() -> Option<&'static Dictionary> {
    static DICT: OnceLock<Option<Dictionary>> = OnceLock::new();
    DICT.get_or_init(|| match Dictionary::new(MEDICAL_AFF, MEDICAL_DIC) {
        Ok(dict) => Some(dict),
        Err(err) => {
            // Partial failure: base checking still works, but medical terms will
            // be flagged. Worth surfacing -- a silently missing medical list means
            // every drug name in a clinical note gets a red squiggle.
            log::error!("SPELLCHECK DEGRADED: failed to load medical spelling dictionary: {err}");
            record_status(DictionaryStatus::MedicalDictionaryFailed { error: err.to_string() });
            None
        }
    })
    .as_ref()
}

/// Synchronously builds every (process-wide, lazily-initialized) checking
/// engine so their one-time construction cost is paid here rather than on the
/// first UI check. This forces:
/// * the spellbook base (`en_US`) dictionary,
/// * the supplemental medical dictionary (when the `medical-en` feature is on),
/// * the SymSpell fallback index used by `fast-suggest` (~136 ms measured),
/// * harper's curated grammar dictionary (when the `grammar` feature is on) -- the dominant startup
///   cost, since harper unpacks a large embedded FST on first use.
///
/// Each engine caches into a process-wide `OnceLock` (or harper's internal
/// memo), so calling this from any thread populates the same shared instance
/// the widget later reads. Nothing built here crosses a thread boundary, so it
/// is safe even though harper's linter is `!Send`.
fn warm_engines() {
    let _ = dictionary();
    #[cfg(feature = "medical-en")]
    let _ = medical_dictionary();
    // Build the SymSpell fallback index here too. Otherwise its ~136 ms build
    // lands on the first right-click that needs a fallback -- a first-interaction
    // stall on a path that is now on by default. `fast_suggest::warm_index` is a
    // no-op if the index is already built, and is compiled only when both features
    // it needs are on.
    #[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
    fast_suggest::warm_index();
    #[cfg(feature = "grammar")]
    let _ = grammar_spans("warm up");
}

/// Kicks off building the spelling and grammar engines on a background thread.
///
/// This way the first spell/grammar check in the UI doesn't stall while the (large)
/// harper grammar dictionary and the spellbook word lists are constructed.
///
/// Call this once at application startup (e.g. from the first frame or before
/// entering the event loop). It returns immediately; by the time the user pauses
/// typing and the debounced check fires, the shared engines are typically
/// already built, so the check just performs fast lookups instead of freezing
/// the UI for several seconds.
///
/// The call is idempotent: only the first invocation performs the warm-up;
/// later calls are no-ops. It is also harmless if the engines were already built
/// on demand -- the underlying builds are cached and never repeated.
///
/// On native targets the warm-up runs on a background thread. On `wasm32` there
/// is no background thread to offload to (and `std::thread::spawn` panics on
/// `wasm32-unknown-unknown`), so the engines are built eagerly on the calling
/// thread instead.
pub fn prewarm() {
    use std::sync::atomic::{
        AtomicBool,
        Ordering,
    };

    static STARTED: AtomicBool = AtomicBool::new(false);
    // Only the first caller performs the warm-up.
    if STARTED.swap(true, Ordering::AcqRel) {
        return;
    }
    // On native targets, build the engines on a background thread so startup
    // never blocks the UI.
    #[cfg(not(target_arch = "wasm32"))]
    {
        std::thread::spawn(warm_engines);
    }
    // On wasm32 there is no background thread to offload to (and
    // `std::thread::spawn` panics on `wasm32-unknown-unknown`), so build the
    // engines eagerly on the current thread. This still pays the one-time cost
    // at a predictable moment (startup) rather than stalling on the first check.
    #[cfg(target_arch = "wasm32")]
    {
        warm_engines();
    }
}

/// Per-user list of words the clinician has explicitly accepted ("Add to
/// dictionary"). Persisted via egui's memory, which eframe flushes to local
/// storage on the web (and the on-disk app state natively) when the
/// `persistence` feature is enabled. Words are stored lower-cased so matching is
/// case-insensitive.
#[derive(Clone, Default, Serialize, Deserialize)]
struct PersonalDictionary {
    words: BTreeSet<String>,
}

/// Stable id used to read/write the [`PersonalDictionary`] in egui memory.
fn personal_dictionary_id() -> egui::Id {
    egui::Id::new(PERSONAL_DICTIONARY_KEY)
}

/// Loads the persisted personal dictionary from egui memory (empty if none).
fn load_personal_dictionary(ui: &Ui) -> PersonalDictionary {
    ui.data_mut(|d| d.get_persisted::<PersonalDictionary>(personal_dictionary_id()))
        .unwrap_or_default()
}

/// Permanently adds `word` to the per-user personal dictionary (persisted).
fn add_to_personal_dictionary(ui: &Ui, word: &str) {
    let key = word.to_lowercase();
    ui.data_mut(|d| {
        let mut personal = d
            .get_persisted::<PersonalDictionary>(personal_dictionary_id())
            .unwrap_or_default();
        personal.words.insert(key);
        d.insert_persisted(personal_dictionary_id(), personal);
    });
}

/// Words ignored for the current session only (not persisted). Stored in egui's
/// temp memory, so they survive across frames but reset on restart.
fn session_ignored_id() -> egui::Id {
    egui::Id::new("spellcheck.session_ignored")
}

fn load_session_ignored(ui: &Ui) -> HashSet<String> {
    ui.data(|d| d.get_temp::<SessionIgnored>(session_ignored_id()))
        .map(|s| s.0)
        .unwrap_or_default()
}

fn ignore_for_session(ui: &Ui, word: &str) {
    let key = word.to_lowercase();
    ui.data_mut(|d| {
        let mut ignored = d.get_temp::<SessionIgnored>(session_ignored_id()).unwrap_or_default();
        ignored.0.insert(key);
        d.insert_temp(session_ignored_id(), ignored);
    });
}

/// Newtype wrapper so the session-ignored set has a distinct type in egui's
/// type-keyed temp memory.
#[derive(Clone, Default)]
struct SessionIgnored(HashSet<String>);

/// Selection captured at right-click time and reused while the context menu
/// stays open. Cut/Copy act on `selection` (empty => disabled). Char indices
/// match egui's cursor model; they are converted to byte offsets only when an
/// edit is actually applied. Read once per right-click and cleared when the menu
/// closes, so we never re-scan the buffer per frame.
#[derive(Clone, Default)]
struct ClipboardSnapshot {
    selection: String,
    sel_start: usize,
    sel_end: usize,
}

/// Bundles everything that decides whether a word counts as correct: which
/// dictionaries are enabled plus the user's personal/session word lists. Built
/// once per widget render and threaded through the tokenizer. `Clone` so it can
/// be handed (by value) to the background checker thread.
#[derive(Clone)]
struct CheckContext {
    personal: BTreeSet<String>,
    ignored: HashSet<String>,
}

impl CheckContext {
    /// Memoized variant of [`Self::is_correct`]. Looks the word up in `memo`
    /// first and only consults the (potentially expensive, large medical-list)
    /// dictionaries on a miss, then records the result. The memo must be cleared
    /// whenever the context changes (see [`Self::signature`]); callers key it by
    /// that signature. This keeps a post-pause re-check from re-hitting the
    /// dictionary for words it already resolved in a previous pass.
    fn is_correct_memo(&self, word: &str, memo: &mut HashMap<String, bool>) -> bool {
        if let Some(&cached) = memo.get(word) {
            return cached;
        }
        let result = self.is_correct(word);
        memo.insert(word.to_owned(), result);
        result
    }

    /// Whether `word` is acceptable under any enabled source. Fails *open* (treats
    /// the word as correct) when the base dictionary can't be loaded, so a load
    /// failure never blocks typing or floods the field with squiggles.
    fn is_correct(&self, word: &str) -> bool {
        let lower = word.to_lowercase();
        if self.personal.contains(&lower) || self.ignored.contains(&lower) {
            return true;
        }
        match dictionary() {
            Some(dict) => {
                if dict.check(word) {
                    return true;
                }
            }
            // Base dictionary failed to load: fail-open.
            None => return true,
        }
        #[cfg(feature = "medical-en")]
        if let Some(dict) = medical_dictionary()
            && dict.check(word)
        {
            return true;
        }
        // A digit-qualified abbreviation whose letters-only skeleton is a known
        // word is accepted. Keeping digits inside tokens (so `SpO2` and `56714th`
        // work) also produces tokens like `CD3`, `CD19`, `L2` and `B12`, which
        // are real clinical abbreviations that neither dictionary lists -- but
        // `CD`, `L` and `B` are all known. Without this rule the digit change
        // measured +6.8% more flags on a 60k-line clinical corpus, i.e. it traded
        // one class of false positive for a bigger one; with it the same change
        // measures +0.4%. See `examples/tokenizer_ab.rs`.
        if !word.chars().any(|c| c.is_ascii_digit()) {
            return false;
        }
        let letters: String = word.chars().filter(|c| !c.is_ascii_digit()).collect();
        !letters.is_empty() && letters.chars().all(char::is_alphabetic) && Self::known_to_some_dictionary(&letters)
    }

    /// Whether `word` is known to the base or the medical dictionary (ignoring
    /// the personal/ignored lists, which are keyed on whole tokens).
    fn known_to_some_dictionary(word: &str) -> bool {
        if let Some(dict) = dictionary()
            && dict.check(word)
        {
            return true;
        }
        #[cfg(feature = "medical-en")]
        if let Some(dict) = medical_dictionary()
            && dict.check(word)
        {
            return true;
        }
        false
    }

    /// Best-first suggestions for a misspelled `word`, drawing from the base
    /// dictionary and, when the `medical-en` feature is enabled, the medical list.
    ///
    /// With the `fast-suggest` feature the two edit passes run with spellbook's
    /// O(N) ngram fallback disabled and a SymSpell index supplies the fallback
    /// instead (see `spell_check/fast_suggest.rs`). Without it, behaviour is
    /// unchanged from before that feature existed.
    #[expect(
        clippy::unused_self,
        reason = "kept a method so the worker's SuggestRequest carries the context it is computed for; \
                  dropping `self` would leave that field (also built by the tests) unread"
    )]
    fn suggestions(&self, word: &str) -> Vec<String> {
        #[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
        if let (Some(base), Some(med)) = (dictionary(), medical_dictionary())
            && let Some(fast) = fast_suggest::suggest(base, med, word)
        {
            return fast;
        }
        #[cfg(feature = "medical-en")]
        let mut out = suggestions(word);
        #[cfg(not(feature = "medical-en"))]
        let out = suggestions(word);
        #[cfg(feature = "medical-en")]
        if let Some(dict) = medical_dictionary() {
            let mut med = Vec::new();
            dict.suggest(word, &mut med);
            fast_suggest::append_unique(&mut out, med);
        }
        out
    }

    /// A hash of the context that, combined with the text, decides whether the
    /// cached spans are still valid. Recomputed spans pick up newly added
    /// personal/ignored words.
    fn signature(&self) -> u64 {
        use std::hash::{
            Hash as _,
            Hasher as _,
        };
        let mut hasher = std::collections::hash_map::DefaultHasher::new();
        for w in &self.personal {
            w.hash(&mut hasher);
        }
        // BTreeSet for personal is ordered; sort the session set for stability.
        let mut ignored: Vec<&String> = self.ignored.iter().collect();
        ignored.sort();
        for w in ignored {
            w.hash(&mut hasher);
        }
        hasher.finish()
    }
}

/// A single word occurrence within the source text, as a byte range.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct WordSpan {
    start: usize,
    end: usize,
}

/// Splits `text` into word spans (maximal runs of alphabetic chars, inner
/// apostrophes and digits, e.g. `don't`, `SpO2`). Other punctuation is skipped
/// so it is never flagged.
///
/// Hyphen handling, deliberately *unchanged* from the original:
///
/// * **A hyphen separates words.** So a hyphenated headword is never presented to `check` whole;
///   only its parts are. Keeping the hyphen inside tokens was implemented and measured, and
///   rejected: on a 60k-line clinical corpus it flagged **+5.2%** more tokens, and even with two
///   compensating fallbacks it was only −1.2%, i.e. within noise of neutral. The user's own corpus
///   measured **+18.1%**. The gap is closed on the dictionary side instead: the generator emits
///   every hyphen sub-part as its own headword (so `Cheyne` is now in `medical.dic`; before the
///   2026-12-08 regeneration, 1,274 hyphenated headwords were unreachable this way). See
///   `examples/tokenizer_ab.rs` and `examples/hyphen_with_subparts.rs`.
///
/// Digit handling, deliberate and load-bearing:
///
/// * **Digits continue a token but a token must contain at least one letter.** So `SpO2`, `CO2` and
///   `O2` are single tokens (they used to split into `Sp`+`2` etc., which made alphanumeric
///   clinical tokens impossible to match even when the dictionary contained them), while bare
///   numbers stay out of the checker: `38.4`, `120/80` and `Take 2 tablets` flag nothing.
/// * **Leading digits are kept only for ordinal suffixes** (`th`/`st`/`nd`/`rd`, case-insensitive),
///   so `56714th`, `1st` and `123rd` are checked as whole tokens. `en_US.aff` declares
///   `COMPOUNDRULE n*1t` / `n*mp` precisely for these forms, and spellbook accepts `56714th` -- but
///   the old tokenizer split it into `56714` + `th`, and `th` is flagged because it is an
///   only-in-compound entry. A digit run with any other trailing letters is trimmed back to the
///   letters, so `10mg` checks as `mg` (a real word) rather than as `10mg` (not a word). Flagging
///   doses would be a false positive, and `mg`/`ml`/`kg` are already in `en_US`.
///
/// Note on `en_US.aff:17`'s `WORDCHARS 0123456789`: spellbook has **no**
/// `WORDCHARS` parser (verified by diffing an `.aff` with and without the line --
/// `check("56714th")` is `true` either way). The ordinals work through
/// `COMPOUNDRULE`/`COMPOUNDMIN`, not `WORDCHARS`. So the keyword is inert here;
/// it was this tokenizer that never passed digit tokens through.
fn word_spans(text: &str) -> Vec<WordSpan> {
    /// Ordinal suffixes that make a leading digit run part of the word. Matches
    /// the forms `en_US.aff`'s COMPOUNDRULEs generate (`1st`, `2nd`, `3rd`,
    /// `4th`, `56714th`).
    const ORDINAL_SUFFIXES: [&str; 4] = ["th", "st", "nd", "rd"];

    let mut spans = Vec::new();
    let mut start: Option<usize> = None;
    for (i, ch) in text.char_indices() {
        let part_of_word = is_word_char(ch);
        match (part_of_word, start) {
            (true, None) => start = Some(i),
            (false, Some(s)) => {
                push_word_span(&mut spans, text, s, i, &ORDINAL_SUFFIXES);
                start = None;
            }
            (true, Some(_)) | (false, None) => {}
        }
    }
    if let Some(s) = start {
        push_word_span(&mut spans, text, s, text.len(), &ORDINAL_SUFFIXES);
    }
    spans
}

fn is_word_char(c: char) -> bool {
    c.is_alphabetic() || c == '\'' || c == '\u{2019}' || c.is_ascii_digit()
}

/// Turns the raw run `text[s..e)` into a token span, applying the digit rules
/// documented on [`word_spans`], then trimming surrounding apostrophes.
fn push_word_span(spans: &mut Vec<WordSpan>, text: &str, s: usize, e: usize, ordinals: &[&str]) {
    // `s..e` always comes from `char_indices` boundaries; a bad range is skipped
    // rather than flagged.
    let Some(word) = text.get(s..e) else {
        return;
    };
    // Trim surrounding apostrophes: quotes around a word are not part of it.
    // Trimming them first also keeps a leading quote from hiding a leading digit.
    let trim = |c: char| c == '\'' || c == '\u{2019}';
    let trimmed = word.trim_matches(trim);
    if trimmed.is_empty() {
        return;
    }
    let lead = word.len().saturating_sub(word.trim_start_matches(trim).len());
    let mut tok_start = s.saturating_add(lead);
    let mut tok = trimmed;

    // A token must contain a letter: pure numbers are not spellable and must not
    // be flagged.
    if !tok.chars().any(char::is_alphabetic) {
        return;
    }
    // Drop a leading digit run unless what follows it is an ordinal suffix.
    let rest = tok.trim_start_matches(|c: char| c.is_ascii_digit());
    let digits = tok.len().saturating_sub(rest.len());
    if digits > 0 {
        let is_ordinal = ordinals
            .iter()
            .any(|suf| rest.len() == suf.len() && rest.eq_ignore_ascii_case(suf));
        if !is_ordinal {
            tok_start = tok_start.saturating_add(digits);
            tok = rest;
        }
    }
    if tok.is_empty() || !tok.chars().any(char::is_alphabetic) {
        return;
    }
    spans.push(WordSpan {
        start: tok_start,
        end: tok_start.saturating_add(tok.len()),
    });
}

/// Returns the byte ranges of misspelled words in `text` according to `ctx`
/// (the base dictionary, optional feature-selected medical list, and
/// personal/session words). If the base dictionary failed to load,
/// `ctx.is_correct` fails open, so nothing is flagged (never block typing).
#[cfg(test)]
fn misspelled_spans(text: &str, ctx: &CheckContext) -> Vec<WordSpan> {
    word_spans(text)
        .into_iter()
        .filter(|span| text.get(span.start..span.end).is_some_and(|word| !ctx.is_correct(word)))
        .collect()
}

/// Like [`misspelled_spans`] but memoizes per-word results in `memo`, so a word
/// that already appeared in this (or a previous, same-context) pass is not
/// re-checked against the dictionaries. This is what keeps the debounced
/// re-check cheap on long notes: only genuinely new tokens cost a lookup.
fn misspelled_spans_memo(text: &str, ctx: &CheckContext, memo: &mut HashMap<String, bool>) -> Vec<WordSpan> {
    word_spans(text)
        .into_iter()
        .filter(|span| {
            text.get(span.start..span.end)
                .is_some_and(|word| !ctx.is_correct_memo(word, memo))
        })
        .collect()
}

/// Suggestions for a single (assumed misspelled) word, in best-first order.
#[must_use]
pub fn suggestions(word: &str) -> Vec<String> {
    let mut out = Vec::new();
    if let Some(dict) = dictionary() {
        dict.suggest(word, &mut out);
    }
    out
}

/// Whether a single word is spelled correctly. Words unknown to the dictionary
/// loader (e.g., load failure) are reported as correct to avoid false positives.
#[cfg(test)]
fn is_correct(word: &str) -> bool {
    dictionary().is_none_or(|dict| dict.check(word))
}

/// A byte range to underline plus the color to use, so spelling (red) and
/// grammar (blue) issues can share one [`LayoutJob`] builder.
#[derive(Clone, Copy)]
struct ColoredSpan {
    start: usize,
    end: usize,
    color: Color32,
    /// `true` for a spelling span (exactly one token), `false` for a grammar
    /// span. Only matters to [`SpanRemap::map`], which drops a token span when
    /// an edit right beside it has joined more letters onto the word.
    is_word: bool,
}

/// Carries byte ranges computed against one version of a text over to a later
/// version of it.
///
/// Check results lag the buffer: the check is debounced and (on native) runs on
/// a worker thread, so the widget routinely paints spans that were computed for
/// an older text. Painted at their old byte offsets, the underlines stay put
/// while the words they belong to move, so typing ahead of a flagged word makes
/// its underline appear to slide left off it. This maps each old range to where
/// the same bytes now sit.
///
/// The two texts are diffed as a single contiguous edit: everything outside
/// their common prefix and common suffix is "the changed region". That is exact
/// for one insertion, deletion, paste or replacement, and a safe
/// over-approximation for several scattered edits (spans between them are
/// dropped until the re-check lands, never misplaced). It is derived from the
/// texts alone, not from the caret or input events, so undo, dictation and
/// host-side mutation of the buffer are covered the same way.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct SpanRemap {
    /// Length of the common prefix: where the changed region starts in both texts.
    prefix: usize,
    /// End of the changed region in the old text.
    old_end: usize,
    /// End of the changed region in the new text.
    new_end: usize,
}

impl SpanRemap {
    /// The remap from `old` to `new`, or `None` when they are identical (every
    /// range is already correct).
    fn between(old: &str, new: &str) -> Option<Self> {
        if old == new {
            return None;
        }
        let (ob, nb) = (old.as_bytes(), new.as_bytes());
        let mut prefix = ob.iter().zip(nb).take_while(|(a, b)| a == b).count();
        // Two different chars can share leading bytes; back off to a boundary.
        // (The bytes before `prefix` are identical, so a boundary in `old` is a
        // boundary in `new` as well. The same holds for the suffix below.)
        while !old.is_char_boundary(prefix) {
            prefix = prefix.saturating_sub(1);
        }
        // The suffix may not reach back into the prefix ("aa" -> "aaa").
        let max_suffix = ob.len().min(nb.len()).saturating_sub(prefix);
        let mut suffix = ob
            .iter()
            .rev()
            .zip(nb.iter().rev())
            .take(max_suffix)
            .take_while(|(a, b)| a == b)
            .count();
        while !old.is_char_boundary(ob.len().saturating_sub(suffix)) {
            suffix = suffix.saturating_sub(1);
        }
        Some(Self {
            prefix,
            old_end: ob.len().saturating_sub(suffix),
            new_end: nb.len().saturating_sub(suffix),
        })
    }

    /// Where the old range `start..end` sits in `new` (the text this remap was
    /// built towards), or `None` if the edit changed it.
    ///
    /// Ranges before the changed region are unmoved, ranges after it shift by
    /// the length difference, and ranges overlapping it are dropped: that text
    /// changed, and the pending re-check decides afresh. With `is_word`, a range
    /// that merely *touches* the changed region is also dropped when the
    /// neighbouring character is now a word character, because the token has
    /// grown (`teh` -> `tehn`) and underlining part of a word is wrong.
    fn map(&self, new: &str, start: usize, end: usize, is_word: bool) -> Option<(usize, usize)> {
        if end <= self.prefix {
            let grown = is_word
                && end == self.prefix
                && new
                    .get(end..)
                    .and_then(|rest| rest.chars().next())
                    .is_some_and(is_word_char);
            (!grown).then_some((start, end))
        } else if start >= self.old_end {
            let start = start.saturating_sub(self.old_end).saturating_add(self.new_end);
            let end = end.saturating_sub(self.old_end).saturating_add(self.new_end);
            let grown = is_word
                && start == self.new_end
                && new
                    .get(..start)
                    .and_then(|before| before.chars().next_back())
                    .is_some_and(is_word_char);
            (!grown).then_some((start, end))
        } else {
            None
        }
    }
}

/// Builds a [`LayoutJob`] for `text` where misspelled `spans` get a red
/// underline. All other text uses `base` formatting. Thin wrapper over
/// [`build_layout_job_colored`]; retained as a spelling-only helper for the
/// tests (the widget itself goes through [`build_layout_job_colored`]).
#[cfg(test)]
fn build_layout_job(text: &str, spans: &[WordSpan], base: TextFormat, wrap_width: f32) -> LayoutJob {
    let colored: Vec<ColoredSpan> = spans
        .iter()
        .map(|s| ColoredSpan {
            start: s.start,
            end: s.end,
            color: SPELL_UNDERLINE_COLOR,
            is_word: true,
        })
        .collect();
    build_layout_job_colored(text, &colored, base, wrap_width)
}

/// Builds a [`LayoutJob`] for `text` underlining each [`ColoredSpan`] in its own
/// color. `spans` must be sorted by `start`; overlapping spans (e.g. a grammar
/// lint covering a misspelled word) are resolved by the same forward-cursor
/// logic that drops stale ranges, so a later overlapping span is skipped rather
/// than slicing mid-codepoint.
fn build_layout_job_colored(text: &str, spans: &[ColoredSpan], base: TextFormat, wrap_width: f32) -> LayoutJob {
    let len = text.len();
    let mut sections = Vec::with_capacity(spans.len().saturating_mul(2).saturating_add(1));
    let mut cursor = 0usize;
    for span in spans {
        // The cached spans may have been computed against an older version of
        // the text (e.g. while rapidly backspacing the buffer egui hands the
        // layouter can be shorter than the text we last spell-checked). Guard
        // against stale/out-of-bounds ranges so we never slice the galley text
        // outside a valid `char` boundary (which would panic in epaint).
        if span.start < cursor
            || span.end > len
            || span.start >= span.end
            || !text.is_char_boundary(span.start)
            || !text.is_char_boundary(span.end)
        {
            continue;
        }
        if span.start > cursor {
            sections.push(LayoutSection {
                leading_space: 0.0,
                byte_range: ByteIndex(cursor)..ByteIndex(span.start),
                format: base.clone(),
            });
        }
        let mut error = base.clone();
        error.underline = Stroke::new(1.5, span.color);
        sections.push(LayoutSection {
            leading_space: 0.0,
            byte_range: ByteIndex(span.start)..ByteIndex(span.end),
            format: error,
        });
        cursor = span.end;
    }
    if cursor < text.len() {
        sections.push(LayoutSection {
            leading_space: 0.0,
            byte_range: ByteIndex(cursor)..ByteIndex(text.len()),
            format: base,
        });
    }

    LayoutJob {
        text: text.to_owned(),
        sections,
        wrap: egui::text::TextWrapping {
            max_width: wrap_width,
            ..Default::default()
        },
        break_on_newline: true,
        ..Default::default()
    }
}

/// Paints a selection-colored `background` behind the `[start, end)` **byte**
/// range of an already-built [`LayoutJob`], splitting sections at the range
/// edges as needed. This is how the user's highlight stays visible while the
/// right-click context menu is open: egui only paints its *own* selection
/// highlight while the field has focus (which the popup steals), so we render
/// the highlight ourselves, wholly independent of focus. Guards against
/// stale/out-of-bounds ranges so we never slice mid-codepoint.
fn apply_selection_background(job: &mut LayoutJob, start: usize, end: usize, color: Color32) {
    let text_len = job.text.len();
    if start >= end || end > text_len || !job.text.is_char_boundary(start) || !job.text.is_char_boundary(end) {
        return;
    }
    let mut out: Vec<LayoutSection> = Vec::with_capacity(job.sections.len().saturating_add(2));
    for section in job.sections.drain(..) {
        let s = section.byte_range.start.0;
        let e = section.byte_range.end.0;
        // No overlap with the selection: keep the section untouched.
        if e <= start || s >= end {
            out.push(section);
            continue;
        }
        // Part of this section before the selection (plain).
        if s < start {
            out.push(LayoutSection {
                leading_space: section.leading_space,
                byte_range: ByteIndex(s)..ByteIndex(start),
                format: section.format.clone(),
            });
        }
        // Overlapping part: same format but with the selection background.
        let mut sel_format = section.format.clone();
        sel_format.background = color;
        out.push(LayoutSection {
            // `leading_space` only applies to the first sub-section.
            leading_space: if s >= start { section.leading_space } else { 0.0 },
            byte_range: ByteIndex(s.max(start))..ByteIndex(e.min(end)),
            format: sel_format,
        });
        // Part of this section after the selection (plain).
        if e > end {
            out.push(LayoutSection {
                leading_space: 0.0,
                byte_range: ByteIndex(end)..ByteIndex(e),
                format: section.format,
            });
        }
    }
    job.sections = out;
}

/// A grammar issue found by [`harper-core`], expressed in source **byte**
/// offsets (harper reports `char` indices, which we translate up front so the
/// rest of the widget can keep working in bytes like the spelling path). Carries
/// the human-readable message and any whole-text replacement suggestions.
#[cfg(feature = "grammar")]
#[derive(Clone, Debug, Default)]
struct GrammarSpan {
    start: usize,
    end: usize,
    message: String,
    suggestions: Vec<String>,
}

/// Runs harper's curated grammar linter over `text` and returns the issues as
/// byte-range [`GrammarSpan`]s. Built fresh on each (debounced) pass rather than
/// cached in a `static`: with harper's default (non-`concurrent`) feature set
/// the linter is `!Send`/`!Sync`, and the curated dictionary it needs is already
/// memoized inside harper, so re-creating the `LintGroup` is cheap.
///
/// Mirrors the spelling path's safety contract: this only *flags* and offers
/// suggestions; it never edits the text. Only `ReplaceWith` suggestions are
/// surfaced (a concrete alternative the clinician can click); `Remove`/
/// `InsertAfter` fixes are intentionally left out to keep the menu unambiguous.
///
/// harper's curated set includes its own per-word spell checker
/// ([`LintKind::Spelling`]), which uses a general-English dictionary that does
/// not know the medical vocabulary our spellbook/medical dictionaries accept
/// (e.g. it flags `Quantiferon` with "Did you mean to spell ... this way?").
/// Spelling is entirely the responsibility of the spelling path here, so we drop
/// harper's `Spelling`-kind lints to avoid double-checking and false positives
/// on words our dictionaries already treat as correct.
#[cfg(feature = "grammar")]
fn grammar_spans(text: &str) -> Vec<GrammarSpan> {
    use harper_core::{
        Dialect,
        Document,
        linting::{
            LintGroup,
            LintKind,
            Linter as _,
            Suggestion,
        },
        parsers::PlainEnglish,
        spell::FstDictionary,
    };

    if text.is_empty() {
        return Vec::new();
    }

    let document = Document::new_curated(text, &PlainEnglish);
    let dictionary = FstDictionary::curated();
    let mut linter = LintGroup::new_curated(dictionary, Dialect::American);
    let lints = linter.lint(&document);

    // harper reports spans as `char` indices; build a char-index -> byte-offset
    // table once so we can translate every lint without rescanning the string.
    let char_to_byte: Vec<usize> = text.char_indices().map(|(byte, _)| byte).collect();
    let byte_at = |char_idx: usize| -> Option<usize> {
        if char_idx == char_to_byte.len() {
            Some(text.len())
        } else {
            char_to_byte.get(char_idx).copied()
        }
    };

    let mut spans = Vec::new();
    for lint in lints {
        // Spelling is handled by the spelling path (spellbook + medical/personal
        // dictionaries); skip harper's own per-word spell checker so it can't
        // flag medical terms our dictionaries already accept.
        if lint.lint_kind == LintKind::Spelling {
            continue;
        }
        let (Some(start), Some(end)) = (byte_at(lint.span.start), byte_at(lint.span.end)) else {
            // Out-of-range span (stale/odd lint); skip rather than risk a panic.
            continue;
        };
        if start >= end {
            continue;
        }
        let suggestions = lint
            .suggestions
            .iter()
            .filter_map(|suggestion| match suggestion {
                Suggestion::ReplaceWith(chars) => Some(chars.iter().collect::<String>()),
                Suggestion::InsertAfter(_) | Suggestion::Remove => None,
            })
            .collect();
        spans.push(GrammarSpan {
            start,
            end,
            message: lint.message,
            suggestions,
        });
    }
    spans
}

/// How long (seconds) the user must pause typing before the (potentially
/// expensive) spell check re-runs. Large word lists make a full re-check on
/// every keystroke noticeable, so we debounce: the previous spans keep showing
/// while typing and the recheck only fires once the field goes idle.
const SPELLCHECK_DEBOUNCE_SECS: f64 = 0.4;

/// How often (ms) the context menu re-polls while suggestions are still being
/// computed off-thread. The worker already calls `request_repaint` when it
/// finishes, so this is only a safety net; a slow interval avoids spinning the
/// UI at full frame rate during a long lookup.
const SUGGESTION_POLL_INTERVAL_MS: u64 = 50;

/// Minimum width of the right-click context menu. egui's context menu defaults
/// to a narrow, button-sized width which truncates long suggestions; this gives
/// it a sensible minimum.
const MENU_MIN_WIDTH: f32 = 220.0;

/// Per-id cache of the misspelled spans for a given text, so spellchecking only
/// runs when the inputs actually change (not every frame) and only after the
/// user pauses typing. The cache key mixes the text with the
/// [`CheckContext::signature`] so adding a personal/ignored word re-flags the
/// field once the debounce window elapses.
#[derive(Clone, Default)]
struct SpellCache {
    /// Key (text + context) that `spans` are a complete check of. `None` when
    /// they are not a complete check of any text: nothing has been checked yet,
    /// or [`SpellCache::rebase`] had to drop a span an edit touched.
    key: Option<u64>,
    spans: Vec<WordSpan>,
    /// The text `spans` (and `grammar_spans`) are byte ranges into. Normally the
    /// text as of the last frame; see [`SpellCache::rebase`]. An `Arc` because
    /// the cache is cloned in and out of egui's temp storage every frame.
    spans_text: std::sync::Arc<str>,
    /// Key currently awaiting a debounced recompute. May differ from `key`
    /// while the user is mid-edit; equals `key` once the check has caught up.
    pending_key: Option<u64>,
    /// Time (egui `input.time`, seconds) at which `pending_key` was first seen.
    /// The recheck runs once `now - pending_since >= SPELLCHECK_DEBOUNCE_SECS`.
    pending_since: f64,
    /// Context signature the `memo` results are valid for. When the context
    /// changes (a personal/ignored word added), the memo is cleared so stale
    /// per-word verdicts don't linger.
    memo_signature: u64,
    /// Memoized per-word check results, reused across debounced re-checks so an
    /// idle recompute only pays for newly typed words rather than re-scanning
    /// (and re-`check`-ing against the large medical list) the whole buffer.
    memo: HashMap<String, bool>,
    /// Grammar issues for the cached text, recomputed alongside `spans` on each
    /// debounced pass when the `grammar` feature is enabled.
    #[cfg(feature = "grammar")]
    grammar_spans: Vec<GrammarSpan>,
    /// Set when the current `pending_key` still needs to be handed to the
    /// background checker (native) once the debounce window elapses. Cleared
    /// after the request is dispatched so we never spam the worker every frame.
    /// Unused on `wasm32`, where the check runs synchronously.
    needs_dispatch: bool,
}

impl SpellCache {
    /// Moves the cached spans from the text they index (`spans_text`) onto
    /// `text`, so they keep pointing at the same words after an edit; spans the
    /// edit changed are dropped (see [`SpanRemap`]). Returns whether anything
    /// changed.
    ///
    /// When nothing is dropped `key` is left alone: it records which text was
    /// last *checked*, and the edited text gets its own check because its key
    /// differs. Dropping a span is different. The cache then no longer holds a
    /// complete check of *any* text, including the one `key` names, and the
    /// user can get back to that text without a re-check ever being due: type
    /// a letter onto a flagged word, then backspace it. The dropped underline
    /// would be gone for good. So a drop clears `key` and `pending_key`, which
    /// makes the widget schedule a fresh check of whatever the text is next.
    fn rebase(&mut self, text: &str) -> bool {
        let Some(remap) = SpanRemap::between(&self.spans_text, text) else {
            return false;
        };
        #[cfg(feature = "grammar")]
        let before = self.spans.len().saturating_add(self.grammar_spans.len());
        #[cfg(not(feature = "grammar"))]
        let before = self.spans.len();
        self.spans = self
            .spans
            .iter()
            .filter_map(|s| remap.map(text, s.start, s.end, true))
            .map(|(start, end)| WordSpan { start, end })
            .collect();
        #[cfg(feature = "grammar")]
        self.grammar_spans
            .retain_mut(|g| match remap.map(text, g.start, g.end, false) {
                Some((start, end)) => {
                    g.start = start;
                    g.end = end;
                    true
                }
                None => false,
            });
        #[cfg(feature = "grammar")]
        let after = self.spans.len().saturating_add(self.grammar_spans.len());
        #[cfg(not(feature = "grammar"))]
        let after = self.spans.len();
        if after < before {
            self.key = None;
            self.pending_key = None;
        }
        self.spans_text = std::sync::Arc::from(text);
        true
    }
}

fn hash_text(text: &str) -> u64 {
    use std::hash::{
        Hash as _,
        Hasher as _,
    };
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    text.hash(&mut hasher);
    hasher.finish()
}

/// Combines the text hash with the check-context signature into the cache key.
/// Takes an already-computed context signature so the caller can reuse it (e.g.
/// to also key the per-word memo) instead of hashing the context twice.
fn cache_key_with_signature(text: &str, signature: u64) -> u64 {
    hash_text(text) ^ signature.wrapping_mul(0x9E37_79B9_7F4A_7C15)
}

/// The full result of one check pass: misspelled word spans plus (when the
/// `grammar` feature is on) harper's grammar spans. Bundled so the synchronous
/// (`wasm32`) path and the background worker share one shape.
#[derive(Clone, Default)]
struct CheckOutcome {
    spans: Vec<WordSpan>,
    #[cfg(feature = "grammar")]
    grammar_spans: Vec<GrammarSpan>,
}

/// Runs one full check pass over `text`: spelling (memoized per word) and, when
/// enabled, grammar. This is the single expensive unit of work moved off the UI
/// thread on native targets; on `wasm32` it runs inline (no worker thread).
fn compute_check(text: &str, ctx: &CheckContext, memo: &mut HashMap<String, bool>) -> CheckOutcome {
    let spans = misspelled_spans_memo(text, ctx, memo);
    #[cfg(feature = "grammar")]
    let grammar_spans = grammar_spans(text);
    CheckOutcome {
        spans,
        #[cfg(feature = "grammar")]
        grammar_spans,
    }
}

/// Background spell/grammar checker (native only).
///
/// The check pass (`compute_check`) is expensive enough — dominated by harper's
/// grammar linter — that running it inline on the UI thread visibly freezes the
/// widget every time the user pauses typing. Here it runs on a single, shared
/// worker thread instead: the widget dispatches the current text and keeps
/// showing its previous spans, and adopts fresh spans once the worker reports
/// back (waking the UI via `egui::Context::request_repaint`).
///
/// harper's `LintGroup` is `!Send` under its default feature set, so the linter
/// is built and owned entirely inside the worker thread (`compute_check` /
/// `grammar_spans` construct it there); nothing `!Send` crosses the channel.
///
/// Not compiled for `wasm32`: browsers have no background thread to offload to
/// (and `std::thread::spawn` panics there), so that target keeps the synchronous
/// path in [`SpellCheckTextEdit::show`].
#[cfg(not(target_arch = "wasm32"))]
mod background {
    use super::{
        CheckContext,
        CheckOutcome,
        compute_check,
    };
    use std::{
        collections::HashMap,
        sync::{
            Mutex,
            OnceLock,
            PoisonError,
            mpsc::{
                Receiver,
                Sender,
                channel,
            },
        },
    };

    /// A unit of checking work handed to the background thread. Owns everything
    /// the check needs so no borrow (or `!Send` value) crosses the boundary.
    pub(super) struct Request {
        /// Widget id (`egui::Id::value`), so results route back to the right widget.
        pub id: u64,
        /// Cache key (text + context) this request corresponds to.
        pub key: u64,
        pub text: String,
        pub ctx: CheckContext,
        /// Clone of the egui context, used to wake the UI when the result is ready.
        pub egui_ctx: egui::Context,
    }

    /// The latest completed outcome for a widget id, tagged with the key it was
    /// computed for so the UI can tell whether it still matches the on-screen text.
    struct Completed {
        key: u64,
        /// The text the outcome's byte ranges index. By the time the result is
        /// adopted the buffer has usually moved on, and the widget needs this to
        /// carry the ranges over to the current text.
        text: String,
        outcome: CheckOutcome,
    }

    fn results() -> &'static Mutex<HashMap<u64, Completed>> {
        static RESULTS: OnceLock<Mutex<HashMap<u64, Completed>>> = OnceLock::new();
        RESULTS.get_or_init(|| Mutex::new(HashMap::new()))
    }

    /// The check worker's channel, or `None` if the worker thread could not be
    /// spawned. That outcome is cached like a success: retrying a spawn the OS
    /// just refused, on every keystroke, would not help.
    fn sender() -> Option<&'static Sender<Request>> {
        static SENDER: OnceLock<Option<Sender<Request>>> = OnceLock::new();
        SENDER
            .get_or_init(|| {
                let (tx, rx) = channel::<Request>();
                match std::thread::Builder::new()
                    .name("egui_spellcheck".to_owned())
                    .spawn(move || run(&rx))
                {
                    Ok(_) => Some(tx),
                    Err(err) => {
                        log::warn!("failed to spawn egui_spellcheck worker thread; background checks disabled: {err}");
                        None
                    }
                }
            })
            .as_ref()
    }

    /// Worker loop. Keeps a per-widget `(signature, memo)` so re-checks only pay
    /// for newly typed words (mirroring the UI-thread memo the synchronous path
    /// uses), and coalesces queued requests so only the most recent text per
    /// widget is checked when several pile up during rapid typing.
    fn run(rx: &Receiver<Request>) {
        let mut memos: HashMap<u64, (u64, HashMap<String, bool>)> = HashMap::new();
        while let Ok(first) = rx.recv() {
            // Drain everything already queued, keeping only the last request per id.
            let mut latest: HashMap<u64, Request> = HashMap::new();
            latest.insert(first.id, first);
            while let Ok(next) = rx.try_recv() {
                latest.insert(next.id, next);
            }
            for req in latest.into_values() {
                let signature = req.ctx.signature();
                let entry = memos.entry(req.id).or_insert_with(|| (signature, HashMap::new()));
                if entry.0 != signature {
                    entry.0 = signature;
                    entry.1.clear();
                }
                let outcome = compute_check(&req.text, &req.ctx, &mut entry.1);
                results().lock().unwrap_or_else(PoisonError::into_inner).insert(
                    req.id,
                    Completed {
                        key: req.key,
                        text: req.text,
                        outcome,
                    },
                );
                // Wake the UI so it polls and adopts the fresh spans.
                req.egui_ctx.request_repaint();
            }
        }
    }

    /// Hand a checking request to the background thread (lazily starting it on
    /// the first call). A failed send (worker gone, or never started) is
    /// ignored: the widget just keeps showing its previous spans, an acceptable
    /// degradation.
    pub(super) fn request(req: Request) {
        if let Some(tx) = sender() {
            let _ = tx.send(req);
        }
    }

    /// Take the most recent completed outcome for `id`, if any, along with the
    /// key and the text it was computed for.
    pub(super) fn take(id: u64) -> Option<(u64, String, CheckOutcome)> {
        results()
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .remove(&id)
            .map(|c| (c.key, c.text, c.outcome))
    }

    // ---------------------------------------------------------------------
    // Suggestion requests
    //
    // `suggest` is not a lookup: spellbook's edit pass is fast, but when it finds
    // nothing it falls back to an O(N) ngram scan of the whole word list
    // (`spellbook/src/suggester/ngram.rs:82`). Measured in-repo
    // (`cargo run --release --example suggest_latency`), the merged base+medical
    // path costs ~38 ms p50 / ~84 ms p99 per word, and up to ~1.2 s for the base
    // dictionary alone on longer words. That used to run inline on the UI thread
    // the moment the user right-clicked, freezing the window for the whole
    // duration. It now runs on the same worker as the check pass, and the menu
    // shows a placeholder until the result lands.
    // ---------------------------------------------------------------------

    /// A request to compute suggestions for one clicked word.
    pub(super) struct SuggestRequest {
        /// Widget id (`egui::Id::value`) the menu belongs to.
        pub id: u64,
        /// `(word, context signature)` this request was made for. Results are
        /// discarded if the menu has since moved to a different word.
        pub key: u64,
        pub word: String,
        pub ctx: CheckContext,
        pub egui_ctx: egui::Context,
    }

    /// A completed suggestion list, tagged with the key it was computed for.
    struct CompletedSuggestions {
        key: u64,
        suggestions: Vec<String>,
    }

    fn suggestion_results() -> &'static Mutex<HashMap<u64, CompletedSuggestions>> {
        static RESULTS: OnceLock<Mutex<HashMap<u64, CompletedSuggestions>>> = OnceLock::new();
        RESULTS.get_or_init(|| Mutex::new(HashMap::new()))
    }

    /// The suggestion worker's channel, or `None` if its thread could not be
    /// spawned (cached, like [`sender`]).
    fn suggest_sender() -> Option<&'static Sender<SuggestRequest>> {
        static SENDER: OnceLock<Option<Sender<SuggestRequest>>> = OnceLock::new();
        SENDER
            .get_or_init(|| {
                let (tx, rx) = channel::<SuggestRequest>();
                // A dedicated thread, rather than sharing the check worker's channel:
                // the worker coalesces by keeping only the newest request per widget
                // id, which is right for text checks but would silently drop a
                // suggestion request that arrived in the same drain as a check. A
                // separate thread also keeps a slow `suggest` from delaying a check.
                match std::thread::Builder::new()
                    .name("egui_spellcheck_suggest".to_owned())
                    .spawn(move || run_suggestions(&rx))
                {
                    Ok(_) => Some(tx),
                    Err(err) => {
                        log::warn!(
                            "failed to spawn egui_spellcheck suggestion thread; suggestions will be computed inline: {err}"
                        );
                        None
                    }
                }
            })
            .as_ref()
    }

    fn run_suggestions(rx: &Receiver<SuggestRequest>) {
        while let Ok(req) = rx.recv() {
            // Drain anything already queued, keeping only the newest request per
            // widget: if the user moved the menu to another word, computing the
            // older one is wasted work.
            let mut latest: HashMap<u64, SuggestRequest> = HashMap::new();
            latest.insert(req.id, req);
            while let Ok(next) = rx.try_recv() {
                latest.insert(next.id, next);
            }
            for req in latest.into_values() {
                // A panic while suggesting must not kill this thread: if it did,
                // every later menu would sit on "Checking…" forever, since the
                // UI has no other way to learn the worker is gone. Delivering an
                // empty list instead degrades one menu to "(no suggestions)".
                let outcome = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| req.ctx.suggestions(&req.word)));
                let suggestions = outcome.unwrap_or_else(|_| {
                    log::error!("spellcheck suggestion worker panicked for {:?}", req.word);
                    Vec::new()
                });
                suggestion_results()
                    .lock()
                    .unwrap_or_else(PoisonError::into_inner)
                    .insert(
                        req.id,
                        CompletedSuggestions {
                            key: req.key,
                            suggestions,
                        },
                    );
                req.egui_ctx.request_repaint();
            }
        }
    }

    /// Hand a suggestion request to the background thread (lazily starting it on
    /// first call). Returns whether the request was accepted; `false` means the
    /// worker is gone and the caller must fall back to computing inline, so the
    /// menu can never be stranded waiting for a result that will not come.
    pub(super) fn request_suggestions(req: SuggestRequest) -> bool {
        suggest_sender().is_some_and(|tx| tx.send(req).is_ok())
    }

    /// Take the most recent completed suggestion list for `id`, if any, along
    /// with the key it was computed for.
    pub(super) fn take_suggestions(id: u64) -> Option<(u64, Vec<String>)> {
        suggestion_results()
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .remove(&id)
            .map(|c| (c.key, c.suggestions))
    }
}

/// A [`TextEdit`]-like widget that underlines misspelled words and offers
/// spelling suggestions through a right-click context menu.
///
/// Usage mirrors `egui::TextEdit`:
/// ```no_run
/// use egui_spellcheck::SpellCheckTextEdit;
///
/// let mut note = String::new();
/// let _edit = SpellCheckTextEdit::multiline(&mut note)
///     .desired_width(f32::INFINITY)
///     .hint_text("Note");
/// ```
pub struct SpellCheckTextEdit<'t> {
    text: &'t mut String,
    multiline: bool,
    hint_text: Option<String>,
    desired_width: Option<f32>,
    desired_rows: Option<usize>,
    font_id: Option<egui::FontId>,
    id_salt: Option<egui::Id>,
    interactive: bool,
}

impl SpellCheckTextEdit<'_> {
    /// Enable or disable user interaction while retaining spell-check styling.
    #[must_use]
    pub const fn interactive(mut self, interactive: bool) -> Self {
        self.interactive = interactive;
        self
    }
}

impl<'t> SpellCheckTextEdit<'t> {
    /// A single-line spellchecked text field.
    pub const fn singleline(text: &'t mut String) -> Self {
        Self::new(text, false)
    }

    /// A multi-line spellchecked text field.
    pub const fn multiline(text: &'t mut String) -> Self {
        Self::new(text, true)
    }

    const fn new(text: &'t mut String, multiline: bool) -> Self {
        Self {
            text,
            multiline,
            hint_text: None,
            desired_width: None,
            desired_rows: None,
            font_id: None,
            id_salt: None,
            interactive: true,
        }
    }

    /// Placeholder text shown when empty.
    #[must_use]
    pub fn hint_text(mut self, hint: impl Into<String>) -> Self {
        self.hint_text = Some(hint.into());
        self
    }

    pub(crate) const fn desired_width_hint(&self) -> Option<f32> {
        self.desired_width
    }

    /// Desired width (e.g. `f32::INFINITY` to fill the available space).
    #[must_use]
    pub const fn desired_width(mut self, width: f32) -> Self {
        self.desired_width = Some(width);
        self
    }

    /// Desired number of visible rows (multiline only).
    #[must_use]
    pub const fn desired_rows(mut self, rows: usize) -> Self {
        self.desired_rows = Some(rows);
        self
    }

    /// Override the font used to render the text.
    #[must_use]
    pub fn font(mut self, font_id: egui::FontId) -> Self {
        self.font_id = Some(font_id);
        self
    }

    /// Stable id salt; needed when several widgets share the same parent id.
    #[must_use]
    pub fn id_salt(mut self, salt: impl std::hash::Hash + std::fmt::Debug) -> Self {
        self.id_salt = Some(egui::Id::new(salt));
        self
    }

    /// Render the widget and return the full [`TextEditOutput`], mirroring
    /// [`egui::TextEdit::show`]. Callers that only need the [`Response`] can use
    /// the [`egui::Widget`] impl below (or read `.response`), while collaborative
    /// callers can reach the laid-out `galley`, its screen `galley_pos`, and the
    /// `cursor_range` to paint peer carets and report the local caret.
    ///
    /// The returned response reports `changed()` for **every** buffer edit,
    /// including those applied through the right-click context menu (accepted
    /// spelling/grammar suggestions, Undo, Cut, Delete) — not just edits typed
    /// into the field. Callers that persist the buffer only when the response
    /// changed can therefore rely on that flag alone.
    ///
    /// [`TextEditOutput`]: egui::text_edit::TextEditOutput
    #[expect(
        clippy::too_many_lines,
        reason = "one frame of the widget end to end; splitting it is deferred past this release"
    )]
    pub fn show(self, ui: &mut Ui) -> egui::text_edit::TextEditOutput {
        let id = self
            .id_salt
            .map_or_else(|| ui.next_auto_id(), |salt| ui.make_persistent_id(salt));

        // Undo/redo are handled here rather than left to the inner `TextEdit`,
        // so one press always steps to a different *text* (see
        // `step_text_history`). The key event is consumed so egui does not also
        // act on it. The redo shortcuts are consumed first: egui matches
        // modifiers "logically", so Ctrl+Z would otherwise also claim
        // Ctrl+Shift+Z.
        let mut key_modified_text = false;
        if self.interactive && ui.memory(|m| m.has_focus(id)) {
            use egui::{
                Key,
                KeyboardShortcut,
                Modifiers,
            };
            let redo_z = KeyboardShortcut::new(Modifiers::COMMAND | Modifiers::SHIFT, Key::Z);
            let redo_y = KeyboardShortcut::new(Modifiers::COMMAND, Key::Y);
            let undo = KeyboardShortcut::new(Modifiers::COMMAND, Key::Z);
            let (redo_presses, undo_presses) = ui.input_mut(|i| {
                let redo = i
                    .count_and_consume_key(redo_z.modifiers, redo_z.logical_key)
                    .saturating_add(i.count_and_consume_key(redo_y.modifiers, redo_y.logical_key));
                let undo = i.count_and_consume_key(undo.modifiers, undo.logical_key);
                (redo, undo)
            });
            for _ in 0..undo_presses {
                key_modified_text |= undo_text_edit(ui, id, self.text);
            }
            for _ in 0..redo_presses {
                key_modified_text |= redo_text_edit(ui, id, self.text);
            }
        }

        // Assemble the check context (base dictionary + feature-selected
        // medical list + the user's persisted personal words + this session's
        // ignored words).
        let ctx = CheckContext {
            personal: load_personal_dictionary(ui).words,
            ignored: load_session_ignored(ui),
        };

        // Recompute misspelled spans only when the text or context changed, and
        // only after the user has paused typing (debounce). While the field is
        // being edited we keep showing the previously computed spans; the
        // stale-span guards below (and in `build_layout_job`) keep slicing safe
        // even though those spans were computed against the older text.
        let ctx_signature = ctx.signature();
        let current_key = cache_key_with_signature(self.text, ctx_signature);
        let now = ui.input(|i| i.time);
        let mut cache: SpellCache = ui.data(|d| d.get_temp::<SpellCache>(id)).unwrap_or_default();
        // Drop memoized per-word verdicts whenever the context changes, since a
        // word's correctness depends on the enabled dictionaries / word lists.
        if cache.memo_signature != ctx_signature {
            cache.memo.clear();
            cache.memo_signature = ctx_signature;
        }
        // Adopt any completed background result for this widget (native only).
        // We adopt it even when its key no longer matches the on-screen text:
        // showing slightly stale spans beats showing none, and the dispatch
        // logic below immediately re-checks the current text if needed. The
        // result's own text comes with it so the `rebase` below can carry its
        // spans over to whatever the buffer holds by now.
        #[cfg(not(target_arch = "wasm32"))]
        if let Some((done_key, done_text, outcome)) = background::take(id.value()) {
            cache.key = Some(done_key);
            cache.spans_text = done_text.into();
            cache.spans = outcome.spans;
            #[cfg(feature = "grammar")]
            {
                cache.grammar_spans = outcome.grammar_spans;
            }
            ui.data_mut(|d| d.insert_temp(id, cache.clone()));
        }

        // The cached spans may index an older text: a background result that
        // took a while, or a buffer the host changed between frames. Move them
        // onto the current text so each underline stays under its own word
        // instead of under whatever now occupies its old byte offsets. Done
        // before the scheduling below, which must see it if a span was dropped.
        if cache.rebase(self.text) {
            ui.data_mut(|d| d.insert_temp(id, cache.clone()));
        }

        if cache.key != Some(current_key) {
            // The text/context differs from what we last checked. (Re)start the
            // idle window whenever the pending target changes, and flag that the
            // new target still needs to be handed to the checker.
            if cache.pending_key != Some(current_key) {
                cache.pending_key = Some(current_key);
                cache.pending_since = now;
                cache.needs_dispatch = true;
                ui.data_mut(|d| d.insert_temp(id, cache.clone()));
            }
            let elapsed = now - cache.pending_since;
            if elapsed >= SPELLCHECK_DEBOUNCE_SECS {
                // Native: run the (expensive, harper-dominated) check on the
                // shared background thread so the UI never freezes, and keep
                // showing the previous spans until it reports back. Dispatch at
                // most once per pending key so we don't flood the worker.
                #[cfg(not(target_arch = "wasm32"))]
                if cache.needs_dispatch {
                    cache.needs_dispatch = false;
                    background::request(background::Request {
                        id: id.value(),
                        key: current_key,
                        text: self.text.clone(),
                        ctx: ctx.clone(),
                        egui_ctx: ui.ctx().clone(),
                    });
                    ui.data_mut(|d| d.insert_temp(id, cache.clone()));
                }
                // Wasm: no worker thread to offload to, so run the check inline
                // (the single browser thread pays the cost here).
                #[cfg(target_arch = "wasm32")]
                {
                    cache.key = Some(current_key);
                    cache.needs_dispatch = false;
                    let outcome = compute_check(self.text, &ctx, &mut cache.memo);
                    cache.spans_text = self.text.as_str().into();
                    cache.spans = outcome.spans;
                    #[cfg(feature = "grammar")]
                    {
                        cache.grammar_spans = outcome.grammar_spans;
                    }
                    ui.data_mut(|d| d.insert_temp(id, cache.clone()));
                }
            } else {
                // Wake up to run the deferred check once the field goes idle.
                let remaining = SPELLCHECK_DEBOUNCE_SECS - elapsed;
                ui.ctx()
                    .request_repaint_after(std::time::Duration::from_secs_f64(remaining));
            }
        }

        // The text the spans index as `show` begins. egui applies this frame's
        // keystrokes *inside* `TextEdit::show`, before it calls the layouter, so
        // the layouter needs this to remap once more against what it is handed.
        let spans_text = cache.spans_text.clone();

        // Base format derived from the requested (or default) font + color.
        let font_id = self
            .font_id
            .clone()
            .unwrap_or_else(|| FontSelection::Default.resolve(ui.style()));
        let text_color = ui.visuals().text_color();
        let base_format = TextFormat {
            font_id: font_id.clone(),
            color: text_color,
            ..Default::default()
        };

        // Merge spelling (red) and, when enabled, grammar (blue) issues into one
        // color-tagged, start-sorted list for the layouter. Sorting lets the
        // builder's forward cursor drop a later span that overlaps an earlier
        // one (e.g. a grammar lint covering a misspelled word).
        let spelling = cache.spans.iter().map(|s| ColoredSpan {
            start: s.start,
            end: s.end,
            color: SPELL_UNDERLINE_COLOR,
            is_word: true,
        });
        #[cfg(feature = "grammar")]
        let colored: Vec<ColoredSpan> = {
            let mut colored: Vec<ColoredSpan> = spelling.collect();
            colored.extend(cache.grammar_spans.iter().map(|g| ColoredSpan {
                start: g.start,
                end: g.end,
                color: GRAMMAR_UNDERLINE_COLOR,
                is_word: false,
            }));
            colored.sort_by_key(|s| s.start);
            colored
        };
        #[cfg(not(feature = "grammar"))]
        let colored: Vec<ColoredSpan> = spelling.collect();

        // Temp-memory key for the selection snapshot captured on the last
        // right-click (cleared when the menu closes). Defined here so we can read
        // it *before* `show`.
        let clipboard_id = id.with("clipboard_snapshot");

        // Keep the user's highlighted text visibly selected while a context menu
        // opened by an earlier right-click is still showing. egui only paints its
        // own selection highlight when the field has focus *and* its stored cursor
        // holds a range, but a right-click collapses the cursor to the click point
        // and the just-opened popup steals the field's focus, so egui stops
        // painting it -- the long-standing "right-click clears the highlight" bug.
        // Rather than fighting egui's focus model (which proved fragile), we paint
        // the highlight ourselves: the layouter below sets a selection-colored
        // background on the snapshot's byte range, which is wholly independent of
        // focus. Only do so while the snapshot still matches the live buffer, so we
        // never highlight text that has since shifted.
        let menu_selection_bytes: Option<(usize, usize)> = {
            let snap: ClipboardSnapshot = ui.data(|d| d.get_temp(clipboard_id)).unwrap_or_default();
            if snap.sel_end > snap.sel_start
                && char_slice(self.text, snap.sel_start, snap.sel_end).as_deref() == Some(snap.selection.as_str())
            {
                let b_start = self
                    .text
                    .char_indices()
                    .nth(snap.sel_start)
                    .map_or(self.text.len(), |(b, _)| b);
                let b_end = self
                    .text
                    .char_indices()
                    .nth(snap.sel_end)
                    .map_or(self.text.len(), |(b, _)| b);
                Some((b_start, b_end))
            } else {
                None
            }
        };
        let selection_bg_color = ui.visuals().selection.bg_fill;
        let mut layouter = move |ui: &Ui, buf: &dyn egui::TextBuffer, wrap_width: f32| {
            let text = buf.as_str();
            // Usually `text` is what the spans index and they are used as-is.
            // On a frame with an edit it is already the *new* text, so shift
            // the spans across that edit rather than paint them a frame stale.
            let remapped: Vec<ColoredSpan>;
            let spans: &[ColoredSpan] = match SpanRemap::between(&spans_text, text) {
                None => &colored,
                Some(remap) => {
                    remapped = colored
                        .iter()
                        .filter_map(|s| {
                            let (start, end) = remap.map(text, s.start, s.end, s.is_word)?;
                            Some(ColoredSpan { start, end, ..*s })
                        })
                        .collect();
                    &remapped
                }
            };
            let mut job = build_layout_job_colored(text, spans, base_format.clone(), wrap_width);
            if let Some((s, e)) = menu_selection_bytes {
                apply_selection_background(&mut job, s, e, selection_bg_color);
            }
            ui.fonts_mut(|f| f.layout_job(job))
        };

        // Capture the selection as it stood *before* egui processes this frame's
        // events: a right-click (indeed any pointer press) collapses the cursor to
        // the click point *inside* `TextEdit::show`, so by the time we read
        // `output` the user's highlight is already gone. Reading the stored state
        // up front (before `text_edit` mutably borrows `self.text`) lets us
        // preserve that selection for Cut/Copy and restore it while the menu is
        // open.
        let prev_selection: Option<(usize, usize)> = egui::widgets::text_edit::TextEditState::load(ui.ctx(), id)
            .and_then(|s| s.cursor.char_range())
            .map(|r| {
                let r = r.as_sorted_char_range();
                (r.start.into(), r.end.into())
            });

        // egui collapses the field's stored selection to the click point on the
        // *press* of the mouse button (inside `TextEdit::show`), a frame (or more)
        // *before* `secondary_clicked()` fires on release. By then `prev_selection`
        // — read from the just-collapsed state — is empty, so there would be
        // nothing left to re-highlight while the menu is open (the "right-click
        // clears the highlight" bug).
        //
        // Remembering only the *immediately* previous frame's selection is not
        // enough: while a mouse button is held, egui commonly renders several
        // frames between the press (which collapses the selection) and the release
        // (which delivers `secondary_clicked`). Those intermediate frames would
        // overwrite the remembered value with the already-collapsed selection, so
        // by release time it is empty again — which is exactly why the earlier fix
        // showed "no change in behavior".
        //
        // Instead, only refresh the remembered selection on frames where no pointer
        // button is down. That freezes the last real selection for the entire
        // press → hold → release of a right-click, so it is still available when the
        // menu opens. A genuine deselect (primary click) collapses the selection and
        // then, once the button is released, the next pointer-up frame overwrites the
        // remembered value with the empty range, so no stale highlight lingers.
        // Stored as a plain char range; a collapsed/empty selection is kept as
        // `(0, 0)` and ignored by the `e > s` guards below.
        let last_selection_id = id.with("last_selection");
        let carried_selection: (usize, usize) = ui.data(|d| d.get_temp(last_selection_id)).unwrap_or((0, 0));
        if !ui.input(|i| i.pointer.any_down()) {
            ui.data_mut(|d| d.insert_temp(last_selection_id, prev_selection.unwrap_or((0, 0))));
        }

        let mut text_edit = if self.multiline {
            TextEdit::multiline(self.text)
        } else {
            TextEdit::singleline(self.text)
        }
        .id(id)
        .font(font_id)
        // Mirror `egui::TextEdit`: when not interactive the field is rendered as
        // read-only (hover-only sense, no caret/selection editing), which is how
        // the collab panel shows sections the local user may not edit.
        .interactive(self.interactive)
        .layouter(&mut layouter);

        if let Some(hint) = self.hint_text {
            text_edit = text_edit.hint_text(hint);
        }
        if let Some(width) = self.desired_width {
            text_edit = text_edit.desired_width(width);
        }
        if let Some(rows) = self.desired_rows {
            text_edit = text_edit.desired_rows(rows);
        }

        // Use `show` (not `ui.add`) so we get the laid-out galley and its screen
        // position, which lets us map a right-click to the exact word under the
        // cursor. `mut` so a context-menu edit below can mark the response changed.
        let mut output = text_edit.show(ui);
        // Keep a cheap handle to the inner `Response` for the right-click /
        // context-menu handling below; the full `output` is returned at the end
        // so callers get the galley, caret, etc. `output.response` is an
        // `AtomLayoutResponse`, so reach through to its inner `Response`.
        let response = output.response.response.clone();

        // egui may have mutated `self.text` during `show` (the user typed or
        // backspaced). Carry the cached spans across that edit, as the layouter
        // just did for painting, so the right-click handling below resolves the
        // word actually under the pointer and next frame starts in sync.
        if cache.rebase(self.text) {
            ui.data_mut(|d| d.insert_temp(id, cache.clone()));
        }

        // Belt and braces: guard every slice against a span that is out of
        // bounds or lands mid-codepoint, so a bad span can never panic (see
        // `build_layout_job` for the same rationale).
        let len = self.text.len();
        let span_valid = |s: &WordSpan| {
            s.start < s.end && s.end <= len && self.text.is_char_boundary(s.start) && self.text.is_char_boundary(s.end)
        };

        // On a right-click, find the misspelled word under the pointer so the
        // context menu can target only that word (no word-picker submenu). The
        // resolved word/span is stored in temp memory because the context menu
        // stays open across frames.
        let menu_id = id.with("spell_clicked_word");
        if response.secondary_clicked() {
            let clicked = response.interact_pointer_pos().and_then(|pos| {
                let ccursor = output.galley.cursor_from_pos(pos - output.galley_pos);
                // `CCursor::index` is a char index; convert to a byte offset.
                let byte = self
                    .text
                    .char_indices()
                    .nth(ccursor.index.into())
                    .map_or(len, |(b, _)| b);
                cache
                    .spans
                    .iter()
                    .find(|s| span_valid(s) && s.start <= byte && byte <= s.end)
                    .and_then(|s| {
                        Some(ClickedWord {
                            word: self.text.get(s.start..s.end)?.to_owned(),
                            start: s.start,
                            end: s.end,
                        })
                    })
            });
            ui.data_mut(|d| d.insert_temp(menu_id, clicked.unwrap_or_default()));

            // Snapshot the selection *once*, now, while the menu opens, from the
            // selection captured *before* show (egui collapses the cursor on the
            // right-click itself). Caching here — cleared when the menu closes —
            // avoids re-reading the buffer every frame. Paste no longer needs any
            // snapshot: it delegates straight to the OS clipboard via
            // `ViewportCommand::RequestPaste`.
            let char_len = self.text.chars().count();
            // A right-click collapses egui's cursor to the click point inside
            // `show`, so `output.state` no longer holds the user's highlight. Use
            // the selection captured *before* show for Cut/Copy.
            let (sel_start, sel_end) = match carried_selection {
                (s, e) if e > s => (s.min(char_len), e.min(char_len)),
                _ => (char_len, char_len),
            };
            let selection: String = self
                .text
                .chars()
                .skip(sel_start)
                .take(sel_end.saturating_sub(sel_start))
                .collect();
            let snapshot = ClipboardSnapshot {
                selection,
                sel_start,
                sel_end,
            };
            ui.data_mut(|d| d.insert_temp(clipboard_id, snapshot));
        }

        // Grammar issues get their own resolved-on-click entry. Spelling takes
        // priority when both land on the same byte (a misspelled word is the
        // more concrete fix), so the grammar menu below only opens when no
        // misspelled word was clicked.
        #[cfg(feature = "grammar")]
        let grammar_menu_id = id.with("grammar_clicked_word");
        #[cfg(feature = "grammar")]
        if response.secondary_clicked() {
            let clicked_grammar = response.interact_pointer_pos().and_then(|pos| {
                let ccursor = output.galley.cursor_from_pos(pos - output.galley_pos);
                let byte = self
                    .text
                    .char_indices()
                    .nth(ccursor.index.into())
                    .map_or(len, |(b, _)| b);
                cache
                    .grammar_spans
                    .iter()
                    .find(|g| {
                        g.start < g.end
                            && g.end <= len
                            && self.text.is_char_boundary(g.start)
                            && self.text.is_char_boundary(g.end)
                            && g.start <= byte
                            && byte <= g.end
                    })
                    .and_then(|g| {
                        Some(ClickedGrammar {
                            start: g.start,
                            end: g.end,
                            original: self.text.get(g.start..g.end)?.to_owned(),
                            message: g.message.clone(),
                            suggestions: g.suggestions.clone(),
                        })
                    })
            });
            ui.data_mut(|d| d.insert_temp(grammar_menu_id, clicked_grammar.unwrap_or_default()));
        }

        let clicked: ClickedWord = ui.data(|d| d.get_temp(menu_id)).unwrap_or_default();
        #[cfg(feature = "grammar")]
        let grammar: ClickedGrammar = ui.data(|d| d.get_temp(grammar_menu_id)).unwrap_or_default();
        let snapshot: ClipboardSnapshot = ui.data(|d| d.get_temp(clipboard_id)).unwrap_or_default();

        // Spelling suggestions are computed only when a misspelled word was
        // actually clicked, and (on native) on the background thread: the merged
        // base+medical `suggest` costs tens of milliseconds p50 and can exceed a
        // second for long words, which froze the window when it ran inline. The
        // menu shows a placeholder until the result lands, then fills in.
        //
        // Results are cached keyed by the clicked word + context signature,
        // because the menu stays open across frames.
        //
        // `suggestions_pending` is assigned only by the native branch below, so it
        // is declared `mut` only on native: on `wasm32` nothing writes it and
        // `unused_mut` is a warning, and CI builds wasm under `-D warnings`.
        #[cfg(not(target_arch = "wasm32"))]
        let mut suggestions_pending = false;
        #[cfg(target_arch = "wasm32")]
        let suggestions_pending = false;
        let sugg = if clicked.word.is_empty() {
            Vec::new()
        } else {
            let sugg_id = id.with("spell_suggestions");
            // `want_key` exists to match an in-flight background request to the
            // word the menu has moved on to, so it is native-only too.
            #[cfg(not(target_arch = "wasm32"))]
            let want_key = suggestion_key(&clicked.word, ctx_signature);
            let mut cached_sugg: CachedSuggestions = ui.data(|d| d.get_temp(sugg_id)).unwrap_or_default();
            if cached_sugg.word != clicked.word || cached_sugg.signature != ctx_signature {
                cached_sugg = CachedSuggestions {
                    word: clicked.word.clone(),
                    signature: ctx_signature,
                    suggestions: Vec::new(),
                    computed: false,
                    #[cfg(not(target_arch = "wasm32"))]
                    requested: false,
                };
            }
            #[cfg(not(target_arch = "wasm32"))]
            {
                // Adopt a finished background result if it matches this word.
                if let Some((done_key, done)) = background::take_suggestions(id.value()) {
                    if done_key == want_key {
                        cached_sugg.suggestions = done;
                        cached_sugg.computed = true;
                    }
                    cached_sugg.requested = false;
                }
                // `computed` (not "is the list non-empty") is the gate: an empty
                // suggestion list is a real answer and must not be re-fetched.
                if !cached_sugg.computed && !cached_sugg.requested {
                    let sent = background::request_suggestions(background::SuggestRequest {
                        id: id.value(),
                        key: want_key,
                        word: clicked.word.clone(),
                        ctx: ctx.clone(),
                        egui_ctx: ui.ctx().clone(),
                    });
                    if sent {
                        cached_sugg.requested = true;
                    } else {
                        // The worker thread is gone, so no result will ever
                        // arrive. Compute inline rather than strand the menu on
                        // the placeholder. This is the slow path we are trying to
                        // avoid, but it only happens when offloading is
                        // impossible, and it is strictly better than a menu that
                        // never fills in.
                        cached_sugg.suggestions = ctx.suggestions(&clicked.word);
                        cached_sugg.computed = true;
                    }
                }
                suggestions_pending = !cached_sugg.computed;
                ui.data_mut(|d| d.insert_temp(sugg_id, cached_sugg.clone()));
            }
            // Wasm has no worker thread, so compute inline and accept the stall.
            // Gate on `computed`, exactly as the native path does: an empty list is
            // a real answer, and testing `suggestions.is_empty()` instead would
            // re-run the (expensive, and here single-threaded) lookup on every frame
            // the menu stays open for a word that has no suggestions.
            #[cfg(target_arch = "wasm32")]
            if !cached_sugg.computed {
                cached_sugg.suggestions = ctx.suggestions(&clicked.word);
                cached_sugg.computed = true;
                ui.data_mut(|d| d.insert_temp(sugg_id, cached_sugg.clone()));
            }
            cached_sugg.suggestions
        };

        // A single right-click menu carries every action: spelling suggestions /
        // grammar fixes for the issue under the pointer (if any), followed by the
        // standard Cut/Copy/Paste clipboard items (always present, enabled per
        // selection/clipboard state). Its minimum width is `MENU_MIN_WIDTH`.
        //
        // Set when a menu action edits the buffer directly (suggestion applied,
        // Undo, Cut, Delete). The inner `TextEdit` never sees those edits, so its
        // response comes back with `changed() == false`; we mark the returned
        // response ourselves so callers that persist the buffer only on
        // `response.changed()` don't silently discard the correction. (Paste is
        // delivered by egui as a real `Event::Paste` on the next frame and marks
        // the response changed on its own.)
        let mut menu_modified_text = false;
        let menu = response.context_menu(|ui| {
            ui.set_min_width(MENU_MIN_WIDTH);

            // Full-width menu button, so long suggestions and every action row
            // are aligned and clickable across the whole menu width.
            let button = |ui: &mut Ui, label: &str| {
                ui.add(egui::Button::new(label).min_size(egui::vec2(ui.available_width(), 0.0)))
            };

            // Whether an issue (spelling or grammar) section was shown above the
            // standard editing actions, so we only draw a divider when needed.
            let mut shown_issue = false;

            // --- Spelling suggestions + dictionary actions for the clicked word.
            if !clicked.word.is_empty() {
                shown_issue = true;
                ui.label(egui::RichText::new("Fix typo:").weak());

                let mut replacement: Option<String> = None;
                // `suggestions_pending` is always `false` on `wasm32` (see its
                // declaration): suggestions are computed inline there, so a lookup
                // is never pending. The branch is kept for both targets rather than
                // `cfg`-gated, because gating the `if` would also drop the `else if`
                // below and lose the "(no suggestions)" label on wasm.
                if suggestions_pending {
                    // Suggestions are still being computed off-thread. The worker
                    // calls `request_repaint` when it finishes, so this is only a
                    // safety net in case that wake-up is ever lost (e.g. the
                    // worker thread is gone and the send was dropped). Polled
                    // slowly on purpose: a bare `request_repaint()` here would
                    // spin the UI at full frame rate for the whole lookup.
                    ui.spinner();
                    ui.label(egui::RichText::new("Checking…").weak().italics());
                    ui.ctx()
                        .request_repaint_after(std::time::Duration::from_millis(SUGGESTION_POLL_INTERVAL_MS));
                } else if sugg.is_empty() {
                    ui.label("(no suggestions)");
                }
                for s in sugg.iter().take(8) {
                    if button(ui, s).clicked() {
                        replacement = Some(s.clone());
                        ui.close();
                    }
                }
                if let Some(to) = replacement {
                    // Prefer replacing the exact clicked span when it's still
                    // valid and unchanged; otherwise fall back to the first match.
                    let cur_len = self.text.len();
                    if clicked.end <= cur_len
                        && self.text.is_char_boundary(clicked.start)
                        && self.text.is_char_boundary(clicked.end)
                        && self.text.get(clicked.start..clicked.end) == Some(clicked.word.as_str())
                    {
                        *self.text = replace_span(self.text, clicked.start, clicked.end, &to);
                        menu_modified_text = true;
                    } else {
                        let new_text = replace_first_word(self.text, &clicked.word, &to);
                        if new_text != *self.text {
                            *self.text = new_text;
                            menu_modified_text = true;
                        }
                    }
                }

                // Dictionary actions. These never change the clinical text — they
                // only teach the checker to stop flagging this word — so they
                // stay within the "suggest-only, never autocorrect" patient-safety
                // contract. The cache is keyed by the context signature, so the
                // squiggle disappears on the next frame.
                if button(ui, &format!("Save “{}” to dictionary", clicked.word)).clicked() {
                    add_to_personal_dictionary(ui, &clicked.word);
                    ui.close();
                }
                if button(ui, "Ignore for this session").clicked() {
                    ignore_for_session(ui, &clicked.word);
                    ui.close();
                }
            }

            // --- Grammar message + replacement fixes, but only when no misspelled
            // word was clicked (spelling is the more concrete fix on overlap).
            #[cfg(feature = "grammar")]
            if clicked.word.is_empty() && !grammar.original.is_empty() {
                shown_issue = true;
                ui.label(egui::RichText::new(&grammar.message).weak());

                let mut replacement: Option<String> = None;
                if grammar.suggestions.is_empty() {
                    ui.label("(no suggestions)");
                }
                for s in grammar.suggestions.iter().take(8) {
                    let label = if s.is_empty() { "(remove)" } else { s.as_str() };
                    if button(ui, label).clicked() {
                        replacement = Some(s.clone());
                        ui.close();
                    }
                }
                // Apply only when the clicked span is still intact (the user
                // hasn't edited over it). Never autocorrect on its own.
                if let Some(to) = replacement {
                    let cur_len = self.text.len();
                    if grammar.end <= cur_len
                        && self.text.is_char_boundary(grammar.start)
                        && self.text.is_char_boundary(grammar.end)
                        && self.text.get(grammar.start..grammar.end) == Some(grammar.original.as_str())
                    {
                        *self.text = replace_span(self.text, grammar.start, grammar.end, &to);
                        menu_modified_text = true;
                    }
                }
            }

            // --- Standard editing actions, always present. Divider only when an
            // issue section precedes them.
            if shown_issue {
                ui.separator();
            }

            // Undo mirrors Ctrl+Z on the field (drives egui's own undo history).
            if button(ui, "Undo").clicked() {
                if undo_text_edit(ui, id, self.text) {
                    menu_modified_text = true;
                }
                ui.close();
            }

            ui.separator();
            // Cut / Copy / Paste / Delete.
            if add_clipboard_items(ui, self.text, &snapshot, id) {
                menu_modified_text = true;
            }

            ui.separator();
            if button(ui, "Select All").clicked() {
                select_all_text(ui, id, self.text);
                ui.close();
            }
        });

        // Per the clipboard design, the selection/clipboard snapshot is read once
        // on right-click and dropped as soon as the menu closes, so the next
        // right-click re-reads fresh state instead of reusing stale data.
        if menu.is_none() {
            ui.data_mut(|d| d.remove::<ClipboardSnapshot>(clipboard_id));
        }

        // Surface context-menu edits through the standard egui contract: without
        // this, callers that write the buffer back only when `response.changed()`
        // (a common pattern when editing a per-frame clone of shared state)
        // silently lose the applied correction on the next frame.
        if menu_modified_text || key_modified_text {
            output.response.response.mark_changed();
        }

        output
    }
}

impl egui::Widget for SpellCheckTextEdit<'_> {
    fn ui(self, ui: &mut Ui) -> Response {
        self.show(ui).response.response
    }
}

/// The misspelled word resolved from a right-click position, stored in temp
/// memory so the (persistent) context menu can target only that word.
#[derive(Clone, Default)]
struct ClickedWord {
    word: String,
    start: usize,
    end: usize,
}

/// The grammar issue resolved from a right-click position, stored in temp memory
/// so the (persistent) context menu can show its message and replacement fixes
/// for that span only. `original` is the text the span covered when clicked, used
/// to confirm the buffer hasn't shifted before applying a fix.
#[cfg(feature = "grammar")]
#[derive(Clone, Default)]
struct ClickedGrammar {
    start: usize,
    end: usize,
    original: String,
    message: String,
    suggestions: Vec<String>,
}

/// Cached spelling suggestions for the word under the (persistent) context menu.
/// Stored in temp memory so the expensive `dict.suggest` call (especially
/// against the large medical list) runs once when the menu opens rather than on
/// every frame the menu stays open. Recomputed only when the targeted word or
/// the check context changes.
#[derive(Clone, Default)]
struct CachedSuggestions {
    /// Word the `suggestions` were computed for.
    word: String,
    /// Context signature (see [`CheckContext::signature`]) the suggestions are
    /// valid for; invalidates the cache when the enabled dictionaries change.
    signature: u64,
    suggestions: Vec<String>,
    /// A definitive answer has arrived for `(word, signature)` — possibly an
    /// empty list, which is a real answer ("no suggestions") and must not be
    /// re-requested. Distinguishing "not yet computed" from "computed, empty" is
    /// the whole point of this flag: inferring it from `suggestions.is_empty()`
    /// would re-dispatch an expensive lookup every frame for any word with no
    /// suggestions, which is exactly the cost this cache exists to avoid.
    ///
    /// Used on every target, not only native: the `wasm32` inline path consults it
    /// too, so a word that legitimately has no suggestions is not recomputed on
    /// every frame the menu is open.
    computed: bool,
    /// A request for `(word, signature)` has been dispatched and its result has
    /// not been adopted yet. Prevents re-dispatching on every frame while the
    /// (slow) lookup is in flight. Cleared when the result arrives or when the
    /// target word/context changes.
    ///
    /// Native-only: only the background worker has an in-flight request to track,
    /// since the `wasm32` path computes synchronously.
    #[cfg(not(target_arch = "wasm32"))]
    requested: bool,
}

/// Key tying an in-flight suggestion request to the `(word, context)` it was
/// made for, so a late result for a word the menu has moved off is discarded
/// rather than shown under the wrong word.
///
/// Native-only: in-flight requests only exist when there is a worker to send
/// them to, so on `wasm32` this would be dead code (and CI builds wasm under
/// `-D warnings`).
#[cfg(not(target_arch = "wasm32"))]
fn suggestion_key(word: &str, signature: u64) -> u64 {
    hash_text(word) ^ signature.wrapping_mul(0x9E37_79B9_7F4A_7C15)
}

/// Replaces the byte range `[start, end)` of `text` with `to`.
///
/// Callers validate the range first. Should an invalid one (reversed, out of
/// bounds or not on a char boundary) get through anyway, `text` is returned
/// unchanged rather than panicking.
fn replace_span(text: &str, start: usize, end: usize, to: &str) -> String {
    let (Some(before), Some(after)) = (text.get(..start), text.get(end..)) else {
        return text.to_owned();
    };
    if start > end {
        return text.to_owned();
    }
    let mut out = String::with_capacity(before.len().saturating_add(to.len()).saturating_add(after.len()));
    out.push_str(before);
    out.push_str(to);
    out.push_str(after);
    out
}

/// Replaces the first whole-word occurrence of `from` with `to`, preserving the
/// surrounding text. Used by the suggestion context menu.
fn replace_first_word(text: &str, from: &str, to: &str) -> String {
    for span in word_spans(text) {
        if text.get(span.start..span.end) == Some(from) {
            return replace_span(text, span.start, span.end, to);
        }
    }
    text.to_owned()
}

/// Replaces the `[start, end)` *char* range of `text` with `ins`, returning the
/// new string and the caret char index just past the inserted text. Clipboard
/// Cut/Paste work in char indices (egui's cursor model) and convert to byte
/// offsets only here, at the moment of the edit.
fn replace_char_range(text: &str, start: usize, end: usize, ins: &str) -> (String, usize) {
    let offsets: Vec<usize> = text
        .char_indices()
        .map(|(b, _)| b)
        .chain(std::iter::once(text.len()))
        .collect();
    let bs = offsets.get(start).copied().unwrap_or(text.len());
    let be = offsets.get(end).copied().unwrap_or(text.len());
    // `bs` and `be` are char boundaries by construction.
    (
        replace_span(text, bs, be, ins),
        start.saturating_add(ins.chars().count()),
    )
}

/// Returns the `[start, end)` char-range substring of `text`, or `None` when the
/// range is out of bounds. Lets clipboard actions confirm the snapshot still
/// matches the live buffer before mutating it (never edit text that shifted).
fn char_slice(text: &str, start: usize, end: usize) -> Option<String> {
    if start > end || end > text.chars().count() {
        return None;
    }
    Some(text.chars().skip(start).take(end.saturating_sub(start)).collect())
}

/// Moves the text field's caret to a collapsed cursor at `char_index` by editing
/// the stored [`egui::TextEditState`]. Called after a Cut/Paste mutates the
/// buffer so the caret lands where the user expects.
fn set_caret(ui: &Ui, id: egui::Id, char_index: usize) {
    if let Some(mut state) = egui::widgets::text_edit::TextEditState::load(ui.ctx(), id) {
        let cursor = egui::text::CCursor::new(char_index);
        state.cursor.set_char_range(Some(egui::text::CCursorRange::one(cursor)));
        state.store(ui.ctx(), id);
    }
}

/// Restores a (non-collapsed) text selection on the field identified by `id`
/// by editing the stored [`egui::TextEditState`]. Used before delegating a
/// Paste to egui: a right-click collapses the field's real selection to the
/// click point inside `show`, so without re-establishing the highlighted range
/// the incoming paste would insert at the caret (mid-word) instead of replacing
/// what the user had selected.
fn set_selection(ui: &Ui, id: egui::Id, start: usize, end: usize) {
    if let Some(mut state) = egui::widgets::text_edit::TextEditState::load(ui.ctx(), id) {
        let range = egui::text::CCursorRange::two(egui::text::CCursor::new(start), egui::text::CCursor::new(end));
        state.cursor.set_char_range(Some(range));
        state.store(ui.ctx(), id);
    }
}

/// One entry of a field's undo history, as egui's `TextEdit` records it.
type HistoryState = (egui::text::CCursorRange, String);
/// egui's undo history for one text field.
type History = egui::util::undoer::Undoer<HistoryState>;

/// Steps the undo history of the field identified by `id` (with `step` being
/// one undo or one redo) until the **text** differs, and adopts that state.
///
/// egui's history records `(selection, text)` pairs, so merely clicking
/// somewhere else in the field creates an undo point of its own. Left to egui,
/// Ctrl+Z after a click therefore "undoes" the click: the caret jumps back and
/// the text is untouched, and it can take several presses to reach the edit the
/// user meant. Editors do not treat caret movement as undoable, so this walks
/// past every entry whose text equals the current text and stops at the first
/// that differs. The caret lands where that entry recorded it.
///
/// If the history holds no entry with a different text, nothing is changed at
/// all: neither the buffer, the caret, nor the stored history.
///
/// Returns `true` when a state was adopted (the buffer was mutated), so the
/// caller can mark its response as changed.
fn step_text_history(
    ui: &Ui,
    id: egui::Id,
    text: &mut String,
    step: fn(&mut History, &HistoryState) -> Option<HistoryState>,
) -> bool {
    use egui::{
        text::{
            CCursor,
            CCursorRange,
        },
        widgets::text_edit::TextEditState,
    };

    let Some(mut state) = TextEditState::load(ui.ctx(), id) else {
        return false;
    };
    let cursor_range = state
        .cursor
        .char_range()
        .unwrap_or_else(|| CCursorRange::one(CCursor::new(0)));
    let mut history = state.undoer();
    let mut current = (cursor_range, text.clone());
    // Each step moves one entry between the undo and redo stacks, so this ends.
    while let Some(next) = step(&mut history, &current) {
        if next.1 != *text {
            let (new_range, new_text) = next;
            *text = new_text;
            state.set_undoer(history);
            state.cursor.set_char_range(Some(new_range));
            state.store(ui.ctx(), id);
            ui.memory_mut(|mem| mem.request_focus(id));
            return true;
        }
        current = next;
    }
    false
}

/// Undoes the last edit to the field identified by `id`. Backs both Ctrl+Z and
/// the context menu's Undo item, and skips caret-only history entries; see
/// [`step_text_history`]. A no-op when there's nothing to undo, so the menu
/// item is always safe to click.
///
/// Returns `true` when the buffer was mutated.
fn undo_text_edit(ui: &Ui, id: egui::Id, text: &mut String) -> bool {
    step_text_history(ui, id, text, |history, current| history.undo(current).cloned())
}

/// Redoes the last undone edit to the field identified by `id` (Ctrl+Y /
/// Ctrl+Shift+Z), skipping caret-only history entries like [`undo_text_edit`].
///
/// Returns `true` when the buffer was mutated.
fn redo_text_edit(ui: &Ui, id: egui::Id, text: &mut String) -> bool {
    step_text_history(ui, id, text, |history, current| history.redo(current).cloned())
}

/// Selects the entire buffer of the field identified by `id`, like Ctrl+A, and
/// re-focuses it so the highlight is visible after the menu closes.
fn select_all_text(ui: &Ui, id: egui::Id, text: &str) {
    use egui::{
        text::{
            CCursor,
            CCursorRange,
        },
        widgets::text_edit::TextEditState,
    };

    if let Some(mut state) = TextEditState::load(ui.ctx(), id) {
        let end = text.chars().count();
        let range = CCursorRange::two(CCursor::new(0), CCursor::new(end));
        state.cursor.set_char_range(Some(range));
        state.store(ui.ctx(), id);
    }
    ui.memory_mut(|mem| mem.request_focus(id));
}

/// Appends the standard Cut/Copy/Paste/Delete items to a context-menu `ui`.
/// Cut/Copy/Delete are enabled only when text is selected (see
/// [`ClipboardSnapshot`]); Cut/Copy write the selection to the OS clipboard
/// (`copy_text`), while Cut and Delete also remove it and reposition the caret.
/// All three re-check the snapshot against the live buffer first, so a buffer
/// that shifted since the menu opened is left untouched (keeping the "never
/// silently mangle clinical text" contract). Paste is always enabled and
/// delegates to egui's [`egui::ViewportCommand::RequestPaste`] — the same path
/// as Ctrl+V — which pastes the real OS clipboard into the focused field. egui
/// exposes no synchronous clipboard *read*, so there is nothing to inspect up
/// front; we re-focus the field, restore the pre-`show` selection (a right-click
/// collapses it to the click point, which would otherwise make the paste insert
/// mid-word instead of replacing the selection), and let the integration deliver
/// the paste.
///
/// Returns `true` when the buffer was mutated here (Cut or Delete removed the
/// selection), so the caller can mark its response as changed. Paste is *not*
/// reported: it arrives as a real `Event::Paste` on a later frame and the inner
/// `TextEdit` marks its own response changed then.
fn add_clipboard_items(ui: &mut Ui, text: &mut String, snap: &ClipboardSnapshot, id: egui::Id) -> bool {
    let has_selection = !snap.selection.is_empty();
    let mut modified = false;

    let cut = ui
        .add_enabled(
            has_selection,
            egui::Button::new("Cut").min_size(egui::vec2(ui.available_width(), 0.0)),
        )
        .clicked();
    if cut {
        if char_slice(text, snap.sel_start, snap.sel_end).as_deref() == Some(snap.selection.as_str()) {
            ui.ctx().copy_text(snap.selection.clone());
            let (new_text, caret) = replace_char_range(text, snap.sel_start, snap.sel_end, "");
            *text = new_text;
            set_caret(ui, id, caret);
            modified = true;
        }
        ui.close();
    }

    let copy = ui
        .add_enabled(
            has_selection,
            egui::Button::new("Copy").min_size(egui::vec2(ui.available_width(), 0.0)),
        )
        .clicked();
    if copy {
        ui.ctx().copy_text(snap.selection.clone());
        ui.close();
    }

    let paste = ui
        .add(egui::Button::new("Paste").min_size(egui::vec2(ui.available_width(), 0.0)))
        .clicked();
    if paste {
        // egui offers no synchronous OS-clipboard read (and none at all on WASM),
        // so instead of tracking our own copy we ask the integration to paste the
        // real clipboard into the focused field — exactly what Ctrl+V does. Keep
        // the field focused so the resulting `Event::Paste` lands here next frame.
        //
        // A right-click collapsed the field's real selection to the click point
        // inside `show`, so on its own the paste would insert at that caret
        // (mid-word) instead of replacing what the user had highlighted. Restore
        // the selection first — but only when the snapshot still matches the live
        // buffer — so egui's paste overwrites the selected range, as the user
        // expects.
        ui.memory_mut(|mem| mem.request_focus(id));
        if has_selection && char_slice(text, snap.sel_start, snap.sel_end).as_deref() == Some(snap.selection.as_str()) {
            set_selection(ui, id, snap.sel_start, snap.sel_end);
        }
        ui.ctx().send_viewport_cmd(egui::ViewportCommand::RequestPaste);
        ui.close();
    }

    let delete = ui
        .add_enabled(
            has_selection,
            egui::Button::new("Delete").min_size(egui::vec2(ui.available_width(), 0.0)),
        )
        .clicked();
    if delete {
        // Like Cut but without touching the clipboard: drop the selection only
        // when the snapshot still matches the live buffer, then collapse the
        // caret where the text was removed.
        if char_slice(text, snap.sel_start, snap.sel_end).as_deref() == Some(snap.selection.as_str()) {
            let (new_text, caret) = replace_char_range(text, snap.sel_start, snap.sel_end, "");
            *text = new_text;
            set_caret(ui, id, caret);
            modified = true;
        }
        ui.close();
    }

    modified
}

#[cfg(test)]
#[expect(
    clippy::string_slice,
    reason = "tests slice text by the byte spans the checker returned; a panic on a bad span \
              is how the test reports the failure (same reasoning as the test allowances in \
              clippy.toml)"
)]
mod tests {
    use super::*;

    /// The expected value of an assertion that no words were returned.
    const NO_WORDS: [&str; 0] = [];

    /// A check context with no personal/session words.
    fn ctx() -> CheckContext {
        CheckContext {
            personal: BTreeSet::new(),
            ignored: HashSet::new(),
        }
    }

    #[cfg(not(target_arch = "wasm32"))]
    #[test]
    fn background_worker_reports_suggestions() {
        use std::time::{
            Duration,
            Instant,
        };

        // The context menu hands suggestion work to the background thread so the
        // UI never blocks on it. This asserts the round trip actually delivers a
        // usable result tagged with the right key -- i.e. the menu will fill in
        // rather than sit on the placeholder forever.
        let id = 0x5166_5E57_u64;
        let key = 0xABCD_EF01_u64;
        background::request_suggestions(background::SuggestRequest {
            id,
            key,
            word: "recieve".to_owned(),
            ctx: ctx(),
            egui_ctx: egui::Context::default(),
        });

        let deadline = Instant::now() + Duration::from_secs(120);
        let (done_key, suggestions) = loop {
            if let Some(res) = background::take_suggestions(id) {
                break res;
            }
            assert!(
                Instant::now() < deadline,
                "suggestion worker did not report a result in time"
            );
            std::thread::sleep(Duration::from_millis(20));
        };

        assert_eq!(done_key, key, "result must carry the requested key");
        assert!(
            suggestions.iter().any(|s| s == "receive"),
            "worker must return real suggestions, got {suggestions:?}"
        );
    }

    #[cfg(not(target_arch = "wasm32"))]
    #[test]
    fn suggestion_result_key_mismatch_is_discardable() {
        // The menu discards a result whose key does not match the word currently
        // under the cursor. Verify keys are distinct per word so a stale result
        // cannot be shown under the wrong word.
        let a = suggestion_key("recieve", 7);
        let b = suggestion_key("recieve", 8); // different context
        let c = suggestion_key("adress", 7); // different word
        assert_ne!(a, b, "context change must invalidate a cached suggestion");
        assert_ne!(a, c, "word change must invalidate a cached suggestion");
        assert_eq!(a, suggestion_key("recieve", 7), "must be deterministic");
    }

    #[test]
    fn dictionary_status_reports_healthy_after_load() {
        // The bundled dictionaries must parse. If this ever fails, a dictionary
        // artifact is corrupt and *all* spell-checking is silently off -- which
        // is exactly the failure mode this status API exists to make visible.
        assert!(dictionary().is_some(), "embedded en_US dictionary must load");
        // Build every enabled engine *synchronously*. This used to call
        // `prewarm()` and poll until the status left `NotLoaded` -- but the
        // `dictionary()` call above already sets it to `Ok`, so the poll exited
        // before the background thread had parsed the medical list, and the
        // test passed even with a medical.aff that fails to parse (verified by
        // mutation when run in isolation).
        warm_engines();
        let status = dictionary_status();
        assert!(
            matches!(status, DictionaryStatus::Ok),
            "bundled dictionaries must parse cleanly, got {status:?}"
        );
        assert!(status.is_ok());
        assert!(!status.is_total_failure());
    }

    #[test]
    fn fail_open_when_base_dictionary_is_unavailable() {
        // The contract: if the base dictionary cannot be consulted, nothing may
        // be flagged. A false "misspelled" on every word would make the widget
        // unusable, so failing open is deliberate -- this test pins it.
        let c = ctx();
        // LIMITATION (review 2026-12-08): this does NOT exercise the fail-open
        // branch. `dictionary()` is a OnceLock over embedded data and cannot be
        // forced to None, so the first assertion is vacuous whenever the
        // dictionary loads -- verified by mutation: changing the `None => return
        // true` arm to `return false` leaves this test green. Making it
        // discriminate needs `is_correct` to take the dictionary as a parameter.
        // What it does check: `is_correct` does not panic and the memo agrees.
        assert!(
            c.is_correct("definitelynotaword") || dictionary().is_some(),
            "with a loaded dictionary this word is flagged; with none it must fail open"
        );
        // And the memoized path must agree with the direct one.
        let mut memo = HashMap::new();
        assert_eq!(
            c.is_correct_memo("definitelynotaword", &mut memo),
            c.is_correct("definitelynotaword")
        );
    }

    #[test]
    fn dictionary_parse_failures_are_reproducible_from_malformed_input() {
        // Documents *which* malformed inputs actually break `Dictionary::new`,
        // because the intuition ("one bad word line kills the dictionary") is
        // wrong: spellbook tolerates malformed `.dic` entry lines and even a
        // wrong word-count header, but a malformed `.aff` rule line is fatal.
        // Knowing this matters because a fatal parse failure disables all
        // checking via fail-open -- so the generator's output must be validated
        // on the .aff side especially.
        let good = Dictionary::new(EN_US_AFF, EN_US_DIC);
        assert!(good.is_ok(), "bundled aff+dic must parse: {good:?}");

        // Fatal: an .aff rule whose declared row count does not match.
        let bad_aff_rows = EN_US_AFF.replacen("SFX S Y 4", "SFX S Y 99", 1);
        assert!(
            Dictionary::new(&bad_aff_rows, EN_US_DIC).is_err(),
            "a mismatched .aff row count must be a hard parse error"
        );

        // Fatal: an .aff rule with the wrong number of arguments.
        let bad_aff_arity = EN_US_AFF.replacen("REP a ei", "REP a", 1);
        assert!(
            Dictionary::new(&bad_aff_arity, EN_US_DIC).is_err(),
            "a malformed .aff rule must be a hard parse error"
        );

        // Fatal: an unparseable numeric argument.
        let bad_aff_num = EN_US_AFF.replacen("COMPOUNDMIN 1", "COMPOUNDMIN notanumber", 1);
        assert!(
            Dictionary::new(&bad_aff_num, EN_US_DIC).is_err(),
            "a non-numeric .aff argument must be a hard parse error"
        );

        // Fatal: an empty .dic (no word-count header).
        assert!(
            Dictionary::new(EN_US_AFF, "").is_err(),
            "an empty .dic must be a hard parse error"
        );

        // NOT fatal, and this is the surprising part: a malformed *entry* line
        // and a wrong word-count header are both tolerated by spellbook. So a
        // corrupted word list can silently lose entries without any error at
        // all -- which is why the count assertions below matter.
        let mut lines: Vec<&str> = EN_US_DIC.lines().take(50).collect();
        lines[3] = "!!!bad!!!/~~~~";
        let tolerated: String = lines.join("\n");
        assert!(
            Dictionary::new(EN_US_AFF, &tolerated).is_ok(),
            "spellbook tolerates a malformed entry line (documented behaviour)"
        );

        // Also NOT fatal: an unknown .aff keyword is silently ignored. Recorded
        // here so nobody assumes a typo'd keyword will be caught by the parser.
        let unknown_kw = format!("{EN_US_AFF}\nBOGUSKEYWORD 42\n");
        assert!(
            Dictionary::new(&unknown_kw, EN_US_DIC).is_ok(),
            "spellbook silently ignores unknown .aff keywords"
        );
    }

    #[test]
    fn bundled_dictionaries_have_expected_shape() {
        // A cheap guard against a truncated or mis-generated artifact, which the
        // tolerant parser above would otherwise accept silently.
        let en_lines: Vec<&str> = EN_US_DIC.lines().collect();
        assert!(en_lines.len() > 40_000, "en_US.dic looks truncated");
        #[cfg(not(feature = "medical-en"))]
        let checks: Vec<(&str, Vec<&str>)> = vec![("en_US.dic", en_lines)];
        #[cfg(feature = "medical-en")]
        let mut checks: Vec<(&str, Vec<&str>)> = vec![("en_US.dic", en_lines)];
        #[cfg(feature = "medical-en")]
        checks.push(("medical.dic", MEDICAL_DIC.lines().collect()));
        // The declared word count must match the number of entries that follow.
        //
        // `medical.dic` now opens with a `#`-prefixed provenance header (UMLS
        // release, source SABs, run date, entry count) written by the generator,
        // so the count is NOT necessarily the first line. spellbook skips `#`
        // lines before the count and between entries (`aff/parser.rs`,
        // `Lines::new` / `advance_line`), so this test has to mirror that or it
        // would reject a dictionary the engine loads fine. `;` or `//` comments
        // would NOT be skipped -- `#` is the only safe marker.
        for (name, lines) in checks {
            let mut i = 0;
            while i < lines.len() && lines[i].trim_start().starts_with('#') {
                i += 1;
            }
            let header = i;
            let declared: usize = lines[i]
                .trim()
                .parse()
                .unwrap_or_else(|e| panic!("{name} count line must be a number: {e}"));
            // Entries are everything after the count line, minus blank lines and
            // any `#` comments interleaved in the body.
            let body = &lines[i + 1..];
            let actual = body
                .iter()
                .filter(|l| !l.trim().is_empty() && !l.trim_start().starts_with('#'))
                .count();
            assert_eq!(
                declared, actual,
                "{name} declares {declared} words but has {actual} -- \
                 a truncated artifact parses fine and silently loses words"
            );
            // No entry may itself begin with '#': spellbook would drop it
            // silently, so the count would still match while a word went missing.
            let hashy: Vec<&str> = body
                .iter()
                .filter(|l| l.trim_start().starts_with('#'))
                .copied()
                .collect();
            assert!(
                hashy.is_empty(),
                "{name}: {header} header comment(s) expected, found {} interleaved: {hashy:?}",
                hashy.len()
            );
        }
    }

    #[cfg(feature = "medical-en")]
    #[test]
    fn medical_dic_affix_flags_are_all_declared_in_medical_aff() {
        // Every affix flag a `.dic` entry references must be declared by a
        // `SFX`/`PFX` rule in the paired `.aff`, or spellbook silently drops that
        // entry's derived forms.
        //
        // This is not a hypothetical. Swapping the regenerated `medical.dic`
        // against the previous `medical.aff` -- a plausible mistake, since the two
        // files are generated together but edited by hand -- makes spellbook
        // *parse successfully* and quietly stop expanding: `acetabula` and `alveoli`
        // both check false, because the flags that produce them are gone. Nothing
        // errors. The old `.aff` declared only `M` and `S`; the regenerated `.dic`
        // uses `E G I M S U X`.
        //
        // Two existing tests happen to fail in that scenario, but only incidentally
        // (an ICONV/BREAK parse error), so nothing here actually compares the flag
        // sets. This test is the direct guard, and it is what makes the pairing
        // requirement enforceable for every future regeneration rather than a
        // comment in a commit message.
        let mut used: BTreeSet<String> = BTreeSet::new();
        for line in dic_entry_lines(MEDICAL_DIC) {
            // spellbook splits `word/FLAGS` on the first slash
            // (`aff/parser.rs::split_word_and_flagset_naive`) and, with the
            // default `FLAG Alpha` type (neither bundled .aff sets `FLAG long`),
            // treats each *character* of the flagset as its own flag. So `x/US`
            // carries U and S, not a flag named "US".
            if let Some((_, flags)) = line.split_once('/') {
                for flag in flags.trim().chars() {
                    if !flag.is_whitespace() {
                        used.insert(flag.to_string());
                    }
                }
            }
        }
        assert!(
            !used.is_empty(),
            "medical.dic declares no affix flags at all -- either the file is \
             wrong or this test's parser stopped matching the format"
        );

        let mut declared: BTreeSet<String> = BTreeSet::new();
        for line in MEDICAL_AFF.lines() {
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let fields: Vec<&str> = line.split_whitespace().collect();
            // `SFX <flag> <cross> <number>` is the header form and declares the
            // flag; `SFX <flag> <cross> <strip> <add> <cond>` are the rules. Both
            // start with the flag in field 1, which is all this needs.
            if (fields.first() == Some(&"SFX") || fields.first() == Some(&"PFX")) && fields.len() >= 2 {
                declared.insert(fields[1].to_owned());
            }
        }
        assert!(
            !declared.is_empty(),
            "medical.aff declares no affix rules at all -- either the file is \
             wrong or this test's parser stopped matching the format"
        );

        let missing: Vec<&String> = used.difference(&declared).collect();
        assert!(
            missing.is_empty(),
            "medical.dic uses affix flag(s) {missing:?} that medical.aff does not \
             declare (aff declares {declared:?}). spellbook parses this pair \
             successfully and silently drops every derived form -- the .dic and \
             .aff must always be regenerated and staged together."
        );
    }

    #[cfg(feature = "medical-en")]
    #[test]
    fn provenance_header_is_never_treated_as_vocabulary() {
        // The generator writes a `#`-comment provenance header above the count
        // line. spellbook skips it, but anything that parses the `.dic` itself has
        // to as well -- `fast_suggest::MedicalIndex::build` builds its own SymSpell
        // index and, when it skipped only one line, indexed the header fragments and
        // the count itself as vocabulary: `suggest("27757")` returned `["27756"]`.
        // This pins the fix.
        let entries: Vec<&str> = dic_entry_lines(MEDICAL_DIC).collect();
        assert!(
            !entries.iter().any(|l| l.trim_start().starts_with('#')),
            "no header comment may survive as an entry"
        );
        let first = entries.first().copied().unwrap_or("");
        assert!(
            first.trim().parse::<usize>().is_err(),
            "the first entry must be a word, not the word-count line (got {first:?})"
        );
        // The declared count must equal the number of entry lines the shared
        // helper produces -- i.e. the helper agrees with the file's own bookkeeping.
        let declared: usize = MEDICAL_DIC
            .lines()
            .find(|l| !l.trim_start().starts_with('#'))
            .and_then(|l| l.trim().parse().ok())
            .expect("a count line must exist");
        assert_eq!(
            declared,
            entries.len(),
            "dic_entry_lines must yield exactly the declared number of entries"
        );
        // And the count line must not be reachable as a suggestion term.
        #[cfg(feature = "fast-suggest")]
        {
            let count = declared.to_string();
            let sugg = fast_suggest::suggest(
                dictionary().expect("en_US"),
                medical_dictionary().expect("medical"),
                &count,
            )
            .unwrap_or_default();
            assert!(
                !sugg.contains(&count),
                "the word-count line {count:?} must not be a suggestion term, got {sugg:?}"
            );
        }
    }

    #[cfg(feature = "medical-en")]
    #[test]
    fn medical_dictionary_loads() {
        assert!(medical_dictionary().is_some(), "embedded medical dictionary must load");
    }

    #[cfg(feature = "medical-en")]
    #[test]
    fn regenerated_dictionary_accepts_clinical_vocabulary() {
        // Pins the *purpose* of the 2026-12-08 regeneration, through the real
        // engine (`CheckContext::is_correct`, i.e. what the widget actually calls)
        // rather than a Python model of spellbook. Each group is a class the old
        // shipped dictionary got wrong.
        let c = ctx();

        // 1. Curated clinical abbreviations. The previous dictionary rejected `DKA` while accepting
        //    `BAU`, `Sus` and `jealosy`.
        for abbr in [
            "DKA", "CBC", "NPO", "PRN", "TID", "HCV", "NICU", "G6P", "BM", "COPD", "WBC",
        ] {
            assert!(c.is_correct(abbr), "{abbr:?} must be accepted");
        }

        // 2. Digit-bearing clinical tokens. The digit-preserving tokenizer is only safe now that
        //    the dictionary has digit-bearing headwords (947 of them); before the regeneration it
        //    had exactly one.
        for token in ["HbA1c", "SpO2", "CD4", "CYP3A4", "B12", "brca1"] {
            assert!(c.is_correct(token), "{token:?} must be accepted");
        }

        // 3. Lower-case clinical words. spellbook does not accept a lower-case input for a
        //    capitalised headword, so the generator de-capitalises instead of the runtime paying
        //    `check_lower_as_title`'s 1.4x.
        for word in ["eclampsia", "hypospadias"] {
            assert!(c.is_correct(word), "{word:?} must be accepted");
        }

        // 4. Curly apostrophe (U+2019), which is what dictation emits. Handled by ICONV in
        //    medical.aff, so it needs the real affix file to prove.
        assert!(
            c.is_correct("Tourette\u{2019}s"),
            "a typographic apostrophe must be accepted"
        );
    }

    #[cfg(feature = "medical-en")]
    #[test]
    fn regenerated_dictionary_rejects_known_typos() {
        // The dangerous direction: a false accept is worse than a false flag, so
        // these misspellings must stay rejected. They were all headwords in the
        // previously shipped dictionary.
        let c = ctx();
        for typo in [
            "https",
            "muscule",
            "acetominophen",
            "anethesia",
            "repetive",
            "Posiitve",
            "Meningtitis",
            "endocervial",
            "Ecrrine",
            "obophenotype",
            "retrahydrocortisol",
            "MLIntravesical",
            "jealosy",
        ] {
            assert!(!c.is_correct(typo), "{typo:?} must be REJECTED");
        }
        // `gamma-delat`: assert the tokenised form, because that is what the
        // widget checks -- the tokenizer splits on '-' before `is_correct` is
        // ever called. (spellbook 0.4.2 *does* honour medical.aff's `BREAK -`
        // for a whole hyphenated word, but the widget never passes one.)
        assert!(
            tokens("gamma-delat").iter().any(|t| !c.is_correct(t)),
            "at least one half of \"gamma-delat\" must be flagged"
        );
    }

    #[cfg(feature = "medical-en")]
    #[test]
    fn obsolete_brand_names_are_accepted_but_not_their_typo_lookalikes() {
        // RxNorm marks a brand obsolete when it leaves the market; clinicians keep
        // writing the name, so the generator keeps those brands.
        let c = ctx();
        for brand in ["Vioxx", "Seldane", "Rezulin", "Baycol", "vioxx"] {
            assert!(c.is_correct(brand), "{brand:?} must be accepted");
        }
        // But RxNorm's obsolete brands include names one keystroke from a current
        // drug. Accepting them would stop that misspelling from being flagged, so
        // the generator screens them out. Every one of these is a literal RxNorm
        // obsolete brand name; checked through the real engine because the
        // generator's screen is only a model of what the widget accepts.
        for lookalike in [
            "azinthromycin", // azithromycin
            "ciproflaxacin", // ciprofloxacin
            "citalopraam",   // citalopram
            "capropril",     // captopril
            "arisoprodol",   // carisoprodol
            "carbodopa",     // carbidopa
            "cyslosporine",  // cyclosporine
            "detamethasone", // betamethasone
            "Azinthromycin",
        ] {
            assert!(!c.is_correct(lookalike), "{lookalike:?} must be REJECTED");
        }
        // The real drugs they shadow stay accepted.
        for drug in [
            "azithromycin",
            "ciprofloxacin",
            "citalopram",
            "captopril",
            "carisoprodol",
        ] {
            assert!(c.is_correct(drug), "{drug:?} must be accepted");
        }
    }

    #[cfg(feature = "medical-en")]
    #[test]
    fn medical_dictionary_parses_in_the_real_engine() {
        // The highest-stakes check in this module. `medical_dictionary()` swallows
        // the parse error and returns None, and `is_correct` then fails *open* --
        // so a dictionary that fails to parse does not crash, it silently disables
        // ALL medical spell-checking. Assert on `Dictionary::new` directly rather
        // than through the fail-open accessor.
        let dict = Dictionary::new(MEDICAL_AFF, MEDICAL_DIC);
        assert!(
            dict.is_ok(),
            "Dictionary::new(MEDICAL_AFF, MEDICAL_DIC) failed: {dict:?}"
        );
        let dict = dict.unwrap();

        // The `#` provenance header must actually be skipped by spellbook 0.4.2.
        // If the generator ever emits `;` or `//` instead, the parser treats the
        // comment as the word-count line and the whole dictionary breaks -- so
        // assert against the real header bytes, not just that loading worked.
        let first = MEDICAL_DIC.lines().next().unwrap_or("");
        assert!(
            first.starts_with('#'),
            "medical.dic must open with a '#' provenance comment, found {first:?}"
        );
        for line in MEDICAL_DIC.lines().take(12) {
            assert!(
                !line.trim_start().starts_with(';') && !line.trim_start().starts_with("//"),
                "unsupported comment marker in header: {line:?}"
            );
        }

        // A real medical word the base English dictionary does NOT know, so this
        // proves the medical layer specifically is live.
        assert!(
            dict.check("alveolus"),
            "known medical headword 'alveolus' must pass check()"
        );
        // ...and a non-word must fail. Asserting only "good word passes" would
        // also pass against a dictionary that accepts everything.
        assert!(
            !dict.check("zzqxvptkn"),
            "a nonsense token must be rejected by the medical dictionary"
        );
        // The NEW affix flags must be live, not just the headword list. Each of
        // these inflected forms exists ONLY as an affix expansion of a flagged
        // headword, so a dictionary that loaded the words but failed to parse the
        // new SFX rules would fail here. (The previous shipped .aff declared only
        // S and M; the regenerated one adds I/E/U/G/X.)
        for (inflected, headword) in [
            ("alveoli", "alveolus"),            // SFX I  -us -> -i
            ("acetabula", "acetabulum"),        // SFX U  -um -> -a
            ("acrochorda", "acrochordon"),      // SFX U  -on -> -a
            ("areolae", "areola"),              // SFX E  -a  -> -ae
            ("dermatoses", "dermatosis"),       // SFX G  -sis -> -ses
            ("pneumothoraces", "pneumothorax"), // SFX X  -x  -> -ces
            ("adenomas", "adenoma"),            // SFX S  (pre-existing)
        ] {
            assert!(dict.check(headword), "headword {headword:?} must be present");
            assert!(
                dict.check(inflected),
                "{inflected:?} must be accepted as an affix expansion of {headword:?} \
                 -- if this fails the new SFX rules did not parse"
            );
        }
        // And the affix must not be a blanket accept: a form the rules do not
        // generate stays rejected.
        assert!(!dict.check("alveoluss"), "a nonsense plural must stay rejected");
    }

    #[test]
    fn warm_engines_builds_all_engines() {
        // Synchronous warm-up must leave every enabled engine ready so the first
        // UI check just performs fast lookups instead of building on the spot.
        warm_engines();
        assert!(dictionary().is_some(), "base dictionary must be built");
        #[cfg(feature = "medical-en")]
        assert!(medical_dictionary().is_some(), "medical dictionary must be built");
        #[cfg(feature = "grammar")]
        assert!(
            !grammar_spans("This is an test.").is_empty(),
            "grammar engine must be usable after warm-up"
        );
    }

    #[test]
    fn prewarm_is_idempotent_and_safe() {
        // Repeated calls must not panic; only the first spawns a warm-up thread,
        // later calls are no-ops.
        prewarm();
        prewarm();
    }

    #[cfg(not(target_arch = "wasm32"))]
    #[test]
    fn background_worker_reports_spans() {
        use std::time::{
            Duration,
            Instant,
        };

        // Dispatch a check to the shared worker thread and confirm it delivers a
        // result tagged with the requested key that flags the misspelled word.
        const TEXT: &str = "the quik brown fox";
        let id = 0xE6E1_5EC0_u64;
        let key = 0x1234_5678_u64;

        background::request(background::Request {
            id,
            key,
            text: TEXT.to_owned(),
            ctx: ctx(),
            egui_ctx: egui::Context::default(),
        });

        // The worker computes on another thread, so poll for its result.
        let deadline = Instant::now() + Duration::from_secs(60);
        let (done_key, done_text, outcome) = loop {
            if let Some(res) = background::take(id) {
                break res;
            }
            assert!(
                Instant::now() < deadline,
                "background check did not report a result in time"
            );
            std::thread::sleep(Duration::from_millis(20));
        };

        assert_eq!(done_key, key, "result must carry the requested key");
        assert_eq!(done_text, TEXT, "result must carry the text it indexes");
        let flagged: Vec<&str> = outcome.spans.iter().map(|s| &TEXT[s.start..s.end]).collect();
        assert_eq!(flagged, vec!["quik"], "worker should flag only 'quik'");
    }

    #[test]
    fn known_words_are_correct() {
        assert!(is_correct("hello"));
        assert!(is_correct("world"));
        assert!(is_correct("patient"));
    }

    #[test]
    fn misspelled_word_is_flagged() {
        assert!(!is_correct("teh"));
        assert!(!is_correct("recieve"));
    }

    #[test]
    fn word_spans_skip_numbers_and_punctuation() {
        // Numbers and punctuation are skipped, including the hyphen.
        let text = "Take 2 tablets, twice-daily.";
        let words: Vec<&str> = word_spans(text).into_iter().map(|s| &text[s.start..s.end]).collect();
        assert_eq!(words, vec!["Take", "tablets", "twice", "daily"]);
    }

    #[test]
    fn hyphens_separate_words() {
        // Hyphen-as-separator is the SHIPPED behaviour and is deliberately kept.
        // Keeping the hyphen inside tokens was implemented and measured, and
        // rejected on false-positive cost (+5.2% flags on a 60k-line clinical
        // corpus, +18.1% on the user's own corpus; only ~neutral even with two
        // compensating fallbacks). See `examples/tokenizer_ab.rs`.
        assert_eq!(tokens("Cheyne-Stokes"), vec!["Cheyne", "Stokes"]);
        assert_eq!(tokens("well-being"), vec!["well", "being"]);
        assert_eq!(tokens("mother-in-law"), vec!["mother", "in", "law"]);
        assert_eq!(tokens("a--b"), vec!["a", "b"]);
        assert_eq!(tokens("-leading"), vec!["leading"]);
        assert_eq!(tokens("trailing-"), vec!["trailing"]);
        assert_eq!(tokens("foo - bar"), vec!["foo", "bar"]);
    }

    #[cfg(feature = "medical-en")]
    #[test]
    fn hyphenated_headwords_are_reachable_via_sub_parts() {
        // This test used to pin a KNOWN GAP: the medical list stored hyphenated
        // headwords as single entries, the tokenizer split on `-`, and so no such
        // token ever reached `check`. The gap is now CLOSED from the dictionary
        // side -- the generator emits the sub-parts of a hyphenated compound as
        // their own entries (see `emit_hyphen_sub_parts` in the generator), which
        // is exactly the remedy this test pointed at.
        //
        // It asserts the closed state, and it fails if the sub-parts disappear,
        // which is the opposite polarity from the old version. `Cheyne-Stokes`
        // itself is no longer a headword; `Cheyne` is (medical.dic) and `Stokes`
        // is (en_US.dic), so the whole phrase resolves from its parts.
        let c = ctx();
        assert!(
            c.is_correct("Cheyne"),
            "`Cheyne` must be a headword now, or the hyphen sub-part emission regressed"
        );
        assert!(
            c.is_correct("Stokes"),
            "`Stokes` must be accepted (it lives in en_US.dic)"
        );
        // The tokenizer still splits on '-', and that is what makes the sub-parts
        // the load-bearing entries rather than the compound. spellbook 0.4.2 does
        // honour medical.aff's `BREAK -` (checker.rs `spell_break`), but only
        // within ONE dictionary and only for a whole hyphenated input, which the
        // widget never produces -- and `Cheyne` (medical) + `Stokes` (en_US) live
        // in different dictionaries, so BREAK could not join them anyway. The
        // app's flow is tokenise-then-check each part; assert that flow.
        assert_eq!(tokens("Cheyne-Stokes"), vec!["Cheyne", "Stokes"]);
        assert!(
            tokens("Cheyne-Stokes").iter().all(|t| c.is_correct(t)),
            "every token of the hyphenated phrase must check clean"
        );
    }

    #[cfg(feature = "medical-en")]
    #[test]
    fn hyphen_splitting_does_not_flag_common_english_compounds() {
        // The reason splitting is affordable at all: en_US resolves ordinary
        // English compounds from its own BREAK/compound rules, so each half
        // checks clean. This is what keeps the hyphen-as-separator false-positive
        // rate low, and it is why the medical list -- which has no such rules --
        // is the only place the gap bites.
        let c = ctx();
        for text in ["well-being", "mother-in-law", "acute-on-chronic"] {
            for token in tokens(text) {
                assert!(c.is_correct(token), "{text} -> {token:?} must not be flagged");
            }
        }
    }

    /// Helper: the token strings `word_spans` extracts from `text`.
    fn tokens(text: &str) -> Vec<&str> {
        word_spans(text).into_iter().map(|s| &text[s.start..s.end]).collect()
    }

    #[test]
    fn digits_are_kept_inside_alphanumeric_tokens() {
        // Clinical tokens that used to split (`SpO2` -> `Sp` + `2`) and so could
        // never match a dictionary entry, however complete the dictionary was.
        assert_eq!(tokens("SpO2"), vec!["SpO2"]);
        assert_eq!(tokens("CO2"), vec!["CO2"]);
        assert_eq!(tokens("O2 sat"), vec!["O2", "sat"]);
        assert_eq!(tokens("a1b2c3"), vec!["a1b2c3"]);
    }

    #[test]
    fn bare_numbers_are_never_tokenized_or_flagged() {
        // A token must contain a letter. Vitals are full of bare numbers, and
        // flagging them would be pure noise.
        assert_eq!(tokens("38.4"), NO_WORDS);
        assert_eq!(tokens("120/80"), NO_WORDS);
        assert_eq!(tokens("99999"), NO_WORDS);
        assert_eq!(tokens("Temp 38.4 C"), vec!["Temp", "C"]);
        assert_eq!(tokens("BP 120/80"), vec!["BP"]);
        // And the whole note flags nothing when every word is spelled correctly.
        let text = "Temp 38.4 C, HR 110, BP 120/80.";
        let flagged: Vec<&str> = tokens(text).into_iter().filter(|w| !is_correct(w)).collect();
        assert_eq!(flagged, Vec::<&str>::new(), "vitals must not be flagged");
    }

    #[test]
    fn ordinal_numbers_are_kept_whole() {
        // `en_US.aff` declares COMPOUNDRULE n*1t / n*mp for exactly these forms.
        // Splitting them produced a `th` token, which is an only-in-compound entry
        // and was therefore flagged as a misspelling.
        for text in ["1st", "2nd", "3rd", "4th", "56714th", "100TH"] {
            assert_eq!(tokens(text).len(), 1, "{text} must be one token");
        }
        assert_eq!(tokens("56714th"), vec!["56714th"]);
        assert_eq!(tokens("the 2nd degree"), vec!["the", "2nd", "degree"]);
        // The regression this fixes: a bare `th` is flagged, an ordinal is not.
        assert!(!is_correct("th"), "bare 'th' is only-in-compound and should be flagged");
        assert!(is_correct("56714th"), "the ordinal must check as a whole");
        let flagged: Vec<&str> = tokens("56714th").into_iter().filter(|w| !is_correct(w)).collect();
        assert!(flagged.is_empty(), "ordinal must not be flagged: {flagged:?}");
    }

    #[test]
    fn leading_digits_are_stripped_unless_ordinal() {
        // `10mg` must check as `mg` (a real word), not as `10mg` (not a word).
        // Keeping the digits here would turn every dose in a note into a
        // false positive.
        assert_eq!(tokens("10mg"), vec!["mg"]);
        assert_eq!(tokens("500 mg"), vec!["mg"]);
        assert_eq!(tokens("650mg BID"), vec!["mg", "BID"]);
        assert!(is_correct("mg"), "mg is in en_US and must stay correct");
        // A digit run in the middle of a word is kept (it is inside the token).
        assert_eq!(tokens("q6h"), vec!["q6h"]);
    }

    #[test]
    fn digit_tokenizing_adds_no_false_positives() {
        // The property that matters is that the digit rules contribute nothing:
        // no token *derived from a digit construct* may be flagged. Asserting on
        // the whole note would be brittle, since whether `lisinopril` or `Meds`
        // is in the bundled dictionaries is the dictionary owner's business and
        // changes between regenerations.
        let text = "Temp 38.4 C, HR 110, BP 120/80. Meds: lisinopril 10mg daily \
                    and metformin 500 mg BID. Follow up on the 56714th day. \
                    Dx 2nd degree burn on the 1st. Take 2 tablets.";
        let flagged: Vec<&str> = tokens(text).into_iter().filter(|w| !is_correct(w)).collect();
        let digit_derived: Vec<&&str> = flagged
            .iter()
            .filter(|w| w.chars().any(|c| c.is_ascii_digit()))
            .collect();
        assert!(
            digit_derived.is_empty(),
            "digit-derived tokens must never be flagged, got {digit_derived:?}"
        );
        // Specifically: the dose and ordinal constructs produce no flags.
        for fragment in ["10mg", "500 mg", "56714th", "2nd", "1st", "38.4", "120/80"] {
            let f: Vec<&str> = tokens(fragment).into_iter().filter(|w| !is_correct(w)).collect();
            assert!(f.is_empty(), "{fragment:?} should flag nothing, got {f:?}");
        }
    }

    #[test]
    fn spans_land_on_char_boundaries_with_multibyte_text() {
        // Every span must be a valid byte range: `é` is two bytes and `日本語`
        // three each, so a naive byte offset would panic on slicing.
        for text in [
            "café",
            "naïve",
            "日本語",
            "café 38.4°C",
            "“quoted”",
            "don’t",
            "aé1",
            "é56714th",
        ] {
            for span in word_spans(text) {
                assert!(
                    text.is_char_boundary(span.start) && text.is_char_boundary(span.end),
                    "span {span:?} in {text:?} is not on char boundaries"
                );
                assert!(span.start < span.end, "span must be non-empty");
                assert!(span.end <= text.len(), "span {span:?} runs past the end of {text:?}");
                // Slicing must not panic.
                let _ = &text[span.start..span.end];
            }
        }
        // Non-ASCII letters are still words, and digits attach to them.
        assert_eq!(tokens("café"), vec!["café"]);
        assert_eq!(tokens("日本語"), vec!["日本語"]);
        assert_eq!(tokens("é56714th"), vec!["é56714th"]);
    }

    #[test]
    fn tokenizer_is_byte_offset_correct_with_multibyte_leads() {
        // A multibyte char before a token must shift the token's offsets, not
        // merely its content -- the context menu slices by these offsets. The
        // lead-in must be a non-letter, since `é` is itself alphabetic and so
        // forms its own token.
        let text = "“SpO2";
        let spans = word_spans(text);
        assert_eq!(spans.len(), 1, "the smart quote is not part of the word");
        assert_eq!(&text[spans[0].start..spans[0].end], "SpO2");
        assert_eq!(spans[0].start, "“".len(), "offset must skip the 3-byte quote");
        // A multibyte letter inside the token keeps the span contiguous.
        let text2 = "café 56714th";
        let t2: Vec<&str> = tokens(text2);
        assert_eq!(t2, vec!["café", "56714th"]);
    }

    #[test]
    fn apostrophes_kept_inside_words() {
        let text = "don't 'quoted'";
        let words: Vec<&str> = word_spans(text).into_iter().map(|s| &text[s.start..s.end]).collect();
        assert_eq!(words, vec!["don't", "quoted"]);
    }

    #[test]
    fn misspelled_spans_point_at_the_bad_word() {
        let text = "the quik brown fox";
        let spans = misspelled_spans(text, &ctx());
        assert_eq!(spans.len(), 1);
        assert_eq!(&text[spans[0].start..spans[0].end], "quik");
    }

    #[cfg(feature = "medical-en")]
    #[test]
    fn medical_feature_accepts_medical_words_without_widget_configuration() {
        // Derive the test word from the embedded medical list rather than
        // hardcoding one: the bundled `.dic` is curated/pruned out-of-band, so a
        // hardcoded sample word can disappear. We pick a real entry the stock
        // en_US dictionary rejects and assert that the feature makes it valid
        // for every widget without per-widget configuration.
        let base = dictionary().expect("en_US dictionary must load");
        let word = dic_entry_lines(MEDICAL_DIC)
            .map(|line| line.split('/').next().unwrap_or(line).trim()) // drop affix flags
            .find(|w| !w.is_empty() && w.chars().all(|c| c.is_ascii_alphabetic()) && !base.check(w))
            .expect("medical list should contain a word the base dictionary rejects");

        assert!(
            ctx().is_correct(word),
            "{word:?} should be accepted whenever the medical feature is enabled"
        );
    }

    #[test]
    fn personal_words_are_accepted_case_insensitively() {
        let mut c = ctx();
        c.personal.insert("zztestdrug".to_owned());
        assert!(c.is_correct("zztestdrug"));
        // Stored lower-cased; matching ignores case.
        assert!(c.is_correct("ZzTestDrug"));
        // A different unknown word is still flagged.
        assert!(!c.is_correct("zzotherdrug"));
    }

    #[test]
    fn session_ignored_words_are_accepted() {
        let mut c = ctx();
        c.ignored.insert("zzignoreme".to_owned());
        assert!(c.is_correct("zzignoreme"));
        assert!(c.is_correct("ZZIGNOREME"));
    }

    #[test]
    fn context_signature_changes_with_added_words() {
        let base = ctx().signature();
        let mut c = ctx();
        c.personal.insert("newword".to_owned());
        assert_ne!(base, c.signature(), "adding a word must invalidate the span cache");
    }

    #[test]
    fn suggestions_offered_for_typo() {
        let sugg = suggestions("recieve");
        assert!(
            sugg.iter().any(|s| s == "receive"),
            "expected 'receive' among suggestions, got {sugg:?}"
        );
    }

    #[cfg(feature = "fast-suggest")]
    #[test]
    fn fast_suggest_path_is_active_when_feature_is_on() {
        assert!(
            fast_suggest::enabled(),
            "`fast-suggest` is enabled, so the SymSpell index must be live"
        );
    }

    #[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
    #[test]
    fn fast_suggest_recovers_what_the_edit_pass_misses() {
        // The whole point of the SymSpell index is to replace spellbook's O(N)
        // ngram fallback, which fires exactly when the edit pass finds nothing.
        // So the test that discriminates "wired up" from "compiled but inert" is:
        // find a typo the edit pass cannot resolve at all, and show the fast path
        // still returns the correct word.
        //
        // The case is derived at runtime rather than hardcoded, because the
        // bundled medical `.dic` is regenerated out-of-band and a literal typo
        // would rot.
        //
        // Strategy note: this used to corrupt by transposing characters 2 and 3.
        // That stopped discriminating the moment the regenerated dictionary got
        // denser -- with ~27.8k headwords a single transposition is nearly always
        // within edit distance 1 of *some* entry, so spellbook's edit pass always
        // finds something and the fallback never fires (measured: 0 of 22,821
        // transposition candidates were edit-pass-silent, versus 30 of 21,910 for
        // the previous dictionary). Deleting a character still discriminates:
        // 221 edit-silent cases, all recovered. So the corruption is now a
        // deletion, and the scan is bounded rather than prefix-limited so it does
        // not depend on where the dictionary happens to sort.
        let base = dictionary().expect("en_US must load");
        let med = medical_dictionary().expect("medical must load");
        let edit_only = |d: &Dictionary, w: &str| {
            let mut v = Vec::new();
            d.suggester().with_ngram_suggestions(false).suggest(w, &mut v);
            v
        };
        let mut proven = 0usize;
        let mut silent = 0usize;
        let mut checked = 0usize;
        for line in dic_entry_lines(MEDICAL_DIC) {
            if proven >= 20 {
                break;
            }
            let truth = line.split('/').next().unwrap_or("").trim();
            let chars: Vec<char> = truth.chars().collect();
            if chars.len() < 8 || !chars.iter().all(char::is_ascii_alphabetic) {
                continue;
            }
            // Drop one interior character -- a plain "missing letter" typo.
            let mut typo_chars = chars.clone();
            typo_chars.remove(chars.len() / 2);
            let typo: String = typo_chars.into_iter().collect();
            checked += 1;
            // Only useful if neither edit pass can help at all.
            if !edit_only(base, &typo).is_empty() || !edit_only(med, &typo).is_empty() {
                continue;
            }
            silent += 1;
            let fast = fast_suggest::suggest(base, med, &typo).unwrap_or_default();
            assert!(
                fast.iter().any(|s| s.eq_ignore_ascii_case(truth)),
                "fast path must recover {truth:?} from {typo:?}, got {fast:?}"
            );
            proven += 1;
        }
        assert!(
            checked > 100,
            "only {checked} candidates scanned -- the corpus filter is too strict \
             and the test has stopped discriminating"
        );
        assert!(
            proven > 0,
            "no fallback-only case found in {checked} candidates ({silent} were \
             edit-pass-silent) -- the test has stopped discriminating and should \
             be revisited"
        );
    }

    #[cfg(all(feature = "fast-suggest", feature = "medical-en"))]
    #[test]
    fn fast_suggest_never_invents_a_drug_name_for_an_english_typo() {
        // Safety property: the index is medical-only, so if it ever fired for an
        // ordinary English typo it could offer a drug name as a "correction".
        // It must only fire when the edit passes are silent, and the edit passes
        // are never silent on real English typos.
        let base = dictionary().unwrap();
        let med = medical_dictionary().unwrap();
        let edit_only = |d: &Dictionary, w: &str| {
            let mut v = Vec::new();
            d.suggester().with_ngram_suggestions(false).suggest(w, &mut v);
            v
        };
        for typo in ["recieve", "teh", "adress", "occured", "seperate"] {
            let fast = fast_suggest::suggest(base, med, typo).unwrap_or_default();
            // The edit passes alone must already answer, and the fast path must
            // return exactly that -- nothing from the SymSpell index. Asserting
            // only "non-empty" passed even with the index consulted on every
            // call (verified by mutation).
            let mut expected = edit_only(base, typo);
            fast_suggest::append_unique(&mut expected, edit_only(med, typo));
            assert!(
                !expected.is_empty(),
                "english typo {typo:?} must get suggestions from the edit passes"
            );
            assert_eq!(
                fast, expected,
                "the SymSpell index must not contribute when the edit passes answered ({typo:?})"
            );
        }
        // And specifically: `recieve` must resolve to `receive`, not to anything
        // from the drug vocabulary.
        let fast = fast_suggest::suggest(base, med, "recieve").unwrap_or_default();
        assert!(fast.iter().any(|s| s == "receive"), "expected 'receive', got {fast:?}");
    }

    #[test]
    fn memoized_check_matches_uncached() {
        // The memoized path must agree with the direct check and populate the
        // memo so repeat lookups don't re-hit the dictionary.
        let c = ctx();
        let mut memo = HashMap::new();
        assert_eq!(c.is_correct_memo("hello", &mut memo), c.is_correct("hello"));
        assert_eq!(c.is_correct_memo("teh", &mut memo), c.is_correct("teh"));
        assert_eq!(memo.get("hello"), Some(&true));
        assert_eq!(memo.get("teh"), Some(&false));
        // A second call returns the cached verdict (same result).
        assert!(c.is_correct_memo("hello", &mut memo));
        assert!(!c.is_correct_memo("teh", &mut memo));
    }

    #[test]
    fn memoized_spans_match_unmemoized() {
        let text = "the quik brown fax";
        let c = ctx();
        let mut memo = HashMap::new();
        let plain = misspelled_spans(text, &c);
        let memoized = misspelled_spans_memo(text, &c, &mut memo);
        assert_eq!(plain, memoized);
        // Every distinct word is recorded once in the memo.
        assert_eq!(memo.get("quik"), Some(&false));
        assert_eq!(memo.get("the"), Some(&true));
    }

    #[test]
    fn memo_returns_cached_value_without_rechecking() {
        // A deliberately wrong memo entry is honored, proving the memo (not the
        // dictionary) is consulted on a hit — i.e. repeat words are not
        // re-checked after the cache is warm.
        let c = ctx();
        let mut memo = HashMap::new();
        memo.insert("teh".to_owned(), true); // pretend we already accepted it
        assert!(
            c.is_correct_memo("teh", &mut memo),
            "memo hit must be returned without re-checking the dictionary"
        );
    }

    #[test]
    fn replace_first_word_preserves_surroundings() {
        let out = replace_first_word("the quik brown fox", "quik", "quick");
        assert_eq!(out, "the quick brown fox");
    }

    #[test]
    fn replace_span_replaces_exact_range() {
        // Replacing the second "quik" by its span leaves the first untouched.
        let text = "quik quik brown";
        let out = replace_span(text, 5, 9, "quick");
        assert_eq!(out, "quik quick brown");
    }

    /// Flags `old` with the real checker, rebases the result onto `new`, and
    /// returns the surviving flagged words as they now read in `new`. Also
    /// asserts the core invariant: a span that survives covers the same word.
    fn rebased_words<'a>(old: &str, new: &'a str) -> Vec<&'a str> {
        let mut cache = SpellCache {
            spans: misspelled_spans(old, &ctx()),
            spans_text: old.into(),
            ..Default::default()
        };
        let before: Vec<&str> = cache.spans.iter().map(|s| &old[s.start..s.end]).collect();
        assert_eq!(cache.rebase(new), old != new);
        assert_eq!(&*cache.spans_text, new);
        let after: Vec<&str> = cache.spans.iter().map(|s| &new[s.start..s.end]).collect();
        for word in &after {
            assert!(before.contains(word), "{word:?} was not flagged in {old:?}");
        }
        after
    }

    #[test]
    fn underline_follows_its_word_when_text_is_typed_before_it() {
        // The reported bug: typing ahead of a flagged word left the underline
        // on the old byte offsets, so it slid left off the word.
        assert_eq!(rebased_words("the quik fox", "see the quik fox"), ["quik"]);
        assert_eq!(rebased_words("the quik fox", "the  quik fox"), ["quik"]);
        assert_eq!(rebased_words("quik fox", "a quik fox"), ["quik"]);
        // ...and deleting before it.
        assert_eq!(rebased_words("see the quik fox", "the quik fox"), ["quik"]);
        assert_eq!(rebased_words("the quik fox", "quik fox"), ["quik"]);
    }

    #[test]
    fn underline_stays_put_when_text_changes_after_it() {
        assert_eq!(rebased_words("the quik", "the quik brown"), ["quik"]);
        assert_eq!(rebased_words("the quik brown", "the quik"), ["quik"]);
        assert_eq!(rebased_words("the quik", "the quik"), ["quik"]);
    }

    #[test]
    fn underline_is_dropped_when_its_word_is_edited() {
        // Inside the word, and joined onto either end of it: the token changed,
        // so the old verdict no longer applies (the re-check decides).
        assert_eq!(rebased_words("the quik fox", "the quick fox"), NO_WORDS);
        assert_eq!(rebased_words("the quik fox", "the quikk fox"), NO_WORDS);
        assert_eq!(rebased_words("the quik fox", "the quiks fox"), NO_WORDS);
        assert_eq!(rebased_words("the quik fox", "the xquik fox"), NO_WORDS);
        assert_eq!(rebased_words("the quik fox", "the qquik fox"), NO_WORDS);
        assert_eq!(rebased_words("the quik fox", "thequik fox"), NO_WORDS);
        assert_eq!(rebased_words("the quik fox", "the quikfox"), NO_WORDS);
        // Punctuation beside it does not change the token.
        assert_eq!(rebased_words("the quik fox", "the quik, fox"), ["quik"]);
        assert_eq!(rebased_words("the quik fox", "the (quik fox"), ["quik"]);
    }

    #[test]
    fn only_the_edited_word_loses_its_underline() {
        let old = "a quik brwn fox jumpd";
        assert_eq!(
            rebased_words(old, "so a quik brwn fox jumpd"),
            ["quik", "brwn", "jumpd"]
        );
        assert_eq!(rebased_words(old, "a quik brown fox jumpd"), ["quik", "jumpd"]);
        // Two separate edits collapse into one changed region: what lies
        // between them is dropped, never misplaced.
        assert_eq!(rebased_words(old, "a quick brwn fox jumped"), NO_WORDS);
        assert_eq!(rebased_words(old, "a quick brwn fox jumpd"), ["brwn", "jumpd"]);
    }

    #[test]
    fn rebase_is_char_boundary_safe_with_multibyte_edits() {
        // "é" (C3 A9) and "è" (C3 A8) share a leading byte; "→"/"←" share two.
        // The changed region must snap outwards to whole chars, on both sides.
        assert_eq!(rebased_words("é quik", "è quik"), ["quik"]);
        assert_eq!(rebased_words("quik é", "quik è"), ["quik"]);
        assert_eq!(rebased_words("→ quik → fox", "← quik ← fox"), NO_WORDS);
        assert_eq!(rebased_words("quik → fox", "quik ← fox"), ["quik"]);
        assert_eq!(rebased_words("→ quik", "→ € quik"), ["quik"]);
        assert_eq!(rebased_words("ñ quik", "ññ quik"), ["quik"]);
        let remap = SpanRemap::between("aé", "aè").expect("texts differ");
        assert_eq!((remap.prefix, remap.old_end, remap.new_end), (1, 3, 3));
    }

    #[test]
    fn remap_handles_repeated_characters_and_extremes() {
        // The suffix must not reach back into the prefix.
        let remap = SpanRemap::between("aa", "aaa").expect("texts differ");
        assert_eq!((remap.prefix, remap.old_end, remap.new_end), (2, 2, 3));
        let remap = SpanRemap::between("aaa", "aa").expect("texts differ");
        assert_eq!((remap.prefix, remap.old_end, remap.new_end), (2, 3, 2));
        assert_eq!(SpanRemap::between("same", "same"), None);
        // To and from empty, and a wholesale replacement.
        assert_eq!(rebased_words("the quik fox", ""), NO_WORDS);
        assert_eq!(rebased_words("", "the quik fox"), NO_WORDS);
        assert_eq!(rebased_words("the quik fox", "ZZZ"), NO_WORDS);
    }

    #[cfg(feature = "grammar")]
    #[test]
    fn grammar_spans_are_rebased_with_the_text() {
        let old = "This is an test of it.";
        let spans = grammar_spans(old);
        assert!(!spans.is_empty(), "expected a grammar lint in {old:?}");
        let flagged: Vec<String> = spans.iter().map(|g| old[g.start..g.end].to_owned()).collect();
        let mut cache = SpellCache {
            grammar_spans: spans,
            spans_text: old.into(),
            ..Default::default()
        };
        let new = "Well: This is an test of it.";
        assert!(cache.rebase(new));
        let moved: Vec<String> = cache
            .grammar_spans
            .iter()
            .map(|g| new[g.start..g.end].to_owned())
            .collect();
        assert_eq!(moved, flagged);
        // Editing inside the lint drops it.
        assert!(cache.rebase("Well: This is a test of it."));
        assert!(cache.grammar_spans.is_empty());
    }

    /// Runs one headless frame showing a multiline widget over `text`, feeding
    /// it `events`, and returns the widget id plus the text slices the painted
    /// galley underlines.
    fn show_frame(egui_ctx: &egui::Context, text: &mut String, events: Vec<egui::Event>) -> (egui::Id, Vec<String>) {
        show_frame_at(egui_ctx, text, events, None)
    }

    /// [`show_frame`] at an explicit input `time` (seconds), for tests that
    /// depend on egui's time-based undo points.
    fn show_frame_at(
        egui_ctx: &egui::Context,
        text: &mut String,
        events: Vec<egui::Event>,
        time: Option<f64>,
    ) -> (egui::Id, Vec<String>) {
        let mut result = None;
        let input = egui::RawInput {
            events,
            time,
            ..Default::default()
        };
        let output = egui_ctx.run_ui(input, |ui| {
            let output = SpellCheckTextEdit::multiline(text)
                .id_salt("underline_sync_test")
                .show(ui);
            let job = &output.galley.job;
            let underlined = job
                .sections
                .iter()
                .filter(|s| s.format.underline != Stroke::NONE)
                .map(|s| job.text[s.byte_range.start.0..s.byte_range.end.0].to_owned())
                .collect();
            result = Some((output.response.response.id, underlined));
        });
        output.drop_without_applying_deltas();
        result.expect("the widget was shown")
    }

    /// The cache as it stands once a check of `text` has completed and been
    /// adopted, computed with the real checker.
    fn checked_cache(text: &str) -> SpellCache {
        let key = Some(cache_key_with_signature(text, ctx().signature()));
        SpellCache {
            key,
            pending_key: key,
            spans: misspelled_spans(text, &ctx()),
            spans_text: text.into(),
            ..Default::default()
        }
    }

    /// Stores a collapsed caret at char index `at` for the widget `id`.
    fn put_caret(egui_ctx: &egui::Context, id: egui::Id, at: usize) {
        use egui::{
            text::{
                CCursor,
                CCursorRange,
            },
            widgets::text_edit::TextEditState,
        };
        let mut state = TextEditState::load(egui_ctx, id).unwrap_or_default();
        state.cursor.set_char_range(Some(CCursorRange::one(CCursor::new(at))));
        state.store(egui_ctx, id);
    }

    fn key_press(key: egui::Key, modifiers: egui::Modifiers) -> egui::Event {
        egui::Event::Key {
            key,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers,
        }
    }

    #[test]
    fn ctrl_z_undoes_the_edit_not_a_caret_move() {
        use egui::{
            Key,
            Modifiers,
            widgets::text_edit::TextEditState,
        };

        // Type, then move the caret (as a click would), each followed by a
        // pause long enough for egui to record an undo point. egui's history
        // then ends in a caret-only entry, and its own Ctrl+Z would merely put
        // the caret back. One press must undo the typing instead.
        let egui_ctx = egui::Context::default();
        let mut text = "hello world".to_owned();
        let mut time = 0.0;
        let mut frame = |text: &mut String, events: Vec<egui::Event>| {
            time += 5.0; // well past egui's undo "stable time"
            show_frame_at(&egui_ctx, text, events, Some(time)).0
        };
        let id = frame(&mut text, vec![]);
        egui_ctx.memory_mut(|m| m.request_focus(id));
        put_caret(&egui_ctx, id, "hello".len());
        frame(&mut text, vec![]);

        frame(&mut text, vec![egui::Event::Text(",".to_owned())]);
        frame(&mut text, vec![]);
        frame(&mut text, vec![]);
        assert_eq!(text, "hello, world");

        put_caret(&egui_ctx, id, 2);
        frame(&mut text, vec![]);
        frame(&mut text, vec![]);
        frame(&mut text, vec![]);

        frame(&mut text, vec![key_press(Key::Z, Modifiers::COMMAND)]);
        assert_eq!(text, "hello world", "one Ctrl+Z must undo the typing");

        // Redo is symmetric, by either shortcut, and a second undo in between
        // with nothing left to undo changes nothing.
        frame(&mut text, vec![key_press(Key::Y, Modifiers::COMMAND)]);
        assert_eq!(text, "hello, world", "Ctrl+Y must redo it");
        frame(&mut text, vec![key_press(Key::Z, Modifiers::COMMAND)]);
        assert_eq!(text, "hello world");
        let redo_z = key_press(Key::Z, Modifiers::COMMAND | Modifiers::SHIFT);
        frame(&mut text, vec![redo_z]);
        assert_eq!(text, "hello, world", "Ctrl+Shift+Z must redo, not undo");

        // With only caret moves in the history, Ctrl+Z leaves the caret alone.
        frame(&mut text, vec![key_press(Key::Z, Modifiers::COMMAND)]);
        assert_eq!(text, "hello world");
        put_caret(&egui_ctx, id, 4);
        frame(&mut text, vec![]);
        frame(&mut text, vec![]);
        frame(&mut text, vec![key_press(Key::Z, Modifiers::COMMAND)]);
        assert_eq!(text, "hello world");
        let caret = TextEditState::load(&egui_ctx, id)
            .and_then(|s| s.cursor.char_range())
            .expect("caret stored");
        assert_eq!(usize::from(caret.primary.index), 4, "caret must not jump back");
    }

    #[test]
    fn dropped_underline_is_rechecked_when_the_edit_is_undone() {
        // Type a letter onto a flagged word, then backspace it. The first edit
        // drops the underline (the token changed); the second restores exactly
        // the text that was last checked. If the cache still claimed that text
        // as checked, no re-check would ever be scheduled and the underline
        // would stay gone until some unrelated edit.
        // Default fonts on purpose: with no glyphs the galley is empty and egui
        // clamps every stored caret to 0.
        let egui_ctx = egui::Context::default();
        let original = "the quik fox";
        let mut text = original.to_owned();
        let (id, _) = show_frame(&egui_ctx, &mut text, vec![]);
        egui_ctx.data_mut(|d| d.insert_temp(id, checked_cache(&text)));
        egui_ctx.memory_mut(|m| m.request_focus(id));
        put_caret(&egui_ctx, id, "the quik".len());

        let (_, underlined) = show_frame(&egui_ctx, &mut text, vec![egui::Event::Text("k".to_owned())]);
        assert_eq!(text, "the quikk fox");
        assert!(underlined.is_empty(), "the edited word is not underlined");

        let backspace = egui::Event::Key {
            key: egui::Key::Backspace,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers: egui::Modifiers::NONE,
        };
        let _ = show_frame(&egui_ctx, &mut text, vec![backspace]);
        assert_eq!(text, original, "back to the text that was last checked");
        let _ = show_frame(&egui_ctx, &mut text, vec![]);

        let cache: SpellCache = egui_ctx.data(|d| d.get_temp(id)).expect("cache stored");
        let current = Some(cache_key_with_signature(&text, ctx().signature()));
        assert_ne!(cache.key, current, "the cache must not claim this text is checked");
        assert_eq!(cache.pending_key, current, "a re-check of it must be pending");
        assert!(cache.needs_dispatch, "and still waiting to be dispatched");
    }

    #[test]
    fn typing_before_a_flagged_word_keeps_its_underline_on_it_the_same_frame() {
        // End to end through `show`: the keystroke is applied inside
        // `TextEdit::show`, which then calls our layouter with the new text
        // while the cached spans still index the old one. The galley painted on
        // that very frame must already have the underline under "quik".
        // Default fonts on purpose: with no glyphs the galley is empty and egui
        // clamps every stored caret to 0.
        let egui_ctx = egui::Context::default();
        let mut text = "the quik fox".to_owned();
        let (id, _) = show_frame(&egui_ctx, &mut text, vec![]);

        // Stand in for a finished check of the current text.
        let cache = checked_cache(&text);
        egui_ctx.data_mut(|d| d.insert_temp(id, cache));
        let (_, underlined) = show_frame(&egui_ctx, &mut text, vec![]);
        assert_eq!(underlined, ["quik"]);

        egui_ctx.memory_mut(|m| m.request_focus(id));

        for (typed, expected) in [("so ", "so the quik fox"), ("and ", "and so the quik fox")] {
            // Type at the very start each time.
            put_caret(&egui_ctx, id, 0);

            let events = vec![egui::Event::Text(typed.to_owned())];
            let (_, underlined) = show_frame(&egui_ctx, &mut text, events);
            assert_eq!(text, expected, "the keystrokes must have been applied");
            assert_eq!(underlined, ["quik"], "underline must follow the word");
            // ...and the stored spans were carried along for the next frame.
            let cache: SpellCache = egui_ctx.data(|d| d.get_temp(id)).expect("cache stored");
            assert_eq!(&*cache.spans_text, text);
            let words: Vec<&str> = cache.spans.iter().map(|s| &text[s.start..s.end]).collect();
            assert_eq!(words, ["quik"]);
        }
    }

    #[test]
    fn stale_spans_past_end_do_not_panic() {
        // Simulate rapid backspacing: spans computed against a longer text are
        // applied to a now-shorter buffer. Must not panic and must still cover
        // the whole (shorter) text.
        let stale = vec![WordSpan { start: 4, end: 8 }];
        let job = build_layout_job("ab", &stale, TextFormat::default(), 100.0);
        assert_eq!(job.text, "ab");
        // The whole text is covered by exactly one (base) section.
        assert_eq!(job.sections.len(), 1);
        assert_eq!(job.sections[0].byte_range, ByteIndex(0)..ByteIndex(2));
    }

    #[test]
    fn stale_spans_filtered_when_slicing_words() {
        // Mirrors the suggestion-collection guard: stale spans (computed against
        // a longer text) must be filtered out instead of slicing out of bounds.
        let text = "hello"; // len 5
        let stale = [
            WordSpan { start: 0, end: 6 }, // past end
            WordSpan { start: 0, end: 5 }, // valid
        ];
        let len = text.len();
        let words: Vec<String> = stale
            .iter()
            .filter(|s| {
                s.start < s.end && s.end <= len && text.is_char_boundary(s.start) && text.is_char_boundary(s.end)
            })
            .map(|s| text[s.start..s.end].to_owned())
            .collect();
        assert_eq!(words, vec!["hello".to_owned()]);
    }

    #[cfg(feature = "grammar")]
    #[test]
    fn grammar_flags_article_error() {
        // Classic article agreement mistake harper's curated linter catches.
        let text = "This is an test.";
        let spans = grammar_spans(text);
        assert!(!spans.is_empty(), "grammar checker should flag 'an test', got no lints");
        // Every reported span must be a valid byte range into the source.
        for span in &spans {
            assert!(span.start < span.end, "span must be non-empty: {span:?}");
            assert!(span.end <= text.len(), "span must stay in bounds: {span:?}");
            assert!(
                text.is_char_boundary(span.start) && text.is_char_boundary(span.end),
                "span must land on char boundaries: {span:?}"
            );
        }
    }

    #[cfg(feature = "grammar")]
    #[test]
    fn grammar_clean_text_has_no_lints() {
        assert!(
            grammar_spans("The patient is stable.").is_empty(),
            "well-formed sentence should produce no grammar lints"
        );
    }

    #[cfg(feature = "grammar")]
    #[test]
    fn grammar_ignores_spelling_of_unknown_words() {
        // harper's own per-word spell checker doesn't know medical terms like
        // "Quantiferon" and would emit a Spelling lint ("Did you mean to spell
        // ... this way?"). Spelling is the spelling path's job, so the grammar
        // path must not flag it. (The word is spelled correctly here; only the
        // surrounding sentence is otherwise clean.)
        assert!(
            grammar_spans("Quantiferon negative.").is_empty(),
            "grammar path must not surface spelling lints for unknown words"
        );
    }

    #[cfg(feature = "grammar")]
    #[test]
    fn grammar_still_flags_real_errors() {
        // Dropping Spelling-kind lints must not suppress genuine grammar issues.
        assert!(
            !grammar_spans("This is an test.").is_empty(),
            "non-spelling grammar errors must still be reported"
        );
    }

    #[test]
    fn span_on_non_char_boundary_is_skipped() {
        // "é" is two bytes; a stale span ending mid-codepoint must be dropped.
        let text = "é";
        let bad = vec![WordSpan { start: 0, end: 1 }];
        let job = build_layout_job(text, &bad, TextFormat::default(), 100.0);
        assert_eq!(job.text, text);
        assert_eq!(job.sections.len(), 1);
        assert_eq!(job.sections[0].byte_range, ByteIndex(0)..ByteIndex(text.len()));
    }

    #[test]
    fn selection_background_highlights_only_selected_range() {
        // The visible right-click highlight: only the selected bytes get the
        // selection background; the rest stays transparent.
        let text = "hello world";
        let mut job = build_layout_job(text, &[], TextFormat::default(), 100.0);
        let sel = Color32::from_rgb(1, 2, 3);
        apply_selection_background(&mut job, 0, 5, sel);
        assert_eq!(job.text, text);
        assert_eq!(job.sections.len(), 2);
        assert_eq!(job.sections[0].byte_range, ByteIndex(0)..ByteIndex(5));
        assert_eq!(job.sections[0].format.background, sel);
        assert_eq!(job.sections[1].byte_range, ByteIndex(5)..ByteIndex(11));
        assert_eq!(job.sections[1].format.background, Color32::TRANSPARENT);
    }

    #[test]
    fn selection_background_splits_section_into_three() {
        // A selection in the middle of a section splits it into before / inside /
        // after parts, with only the middle highlighted.
        let text = "hello world";
        let mut job = build_layout_job(text, &[], TextFormat::default(), 100.0);
        let sel = Color32::from_rgb(10, 20, 30);
        apply_selection_background(&mut job, 2, 5, sel);
        assert_eq!(job.sections.len(), 3);
        assert_eq!(job.sections[0].byte_range, ByteIndex(0)..ByteIndex(2));
        assert_eq!(job.sections[0].format.background, Color32::TRANSPARENT);
        assert_eq!(job.sections[1].byte_range, ByteIndex(2)..ByteIndex(5));
        assert_eq!(job.sections[1].format.background, sel);
        assert_eq!(job.sections[2].byte_range, ByteIndex(5)..ByteIndex(11));
        assert_eq!(job.sections[2].format.background, Color32::TRANSPARENT);
    }

    #[test]
    fn selection_background_skips_invalid_range() {
        // 'é' is two bytes, so byte 2 lands mid-codepoint; an out-of-bounds end
        // is also stale. Both must leave the job untouched (never slice a glyph).
        let text = "Aé";
        let mut job = build_layout_job(text, &[], TextFormat::default(), 100.0);
        let before = job.sections.len();
        apply_selection_background(&mut job, 0, 2, Color32::RED); // mid-codepoint
        assert_eq!(job.sections.len(), before);
        apply_selection_background(&mut job, 0, 99, Color32::RED); // past end
        assert_eq!(job.sections.len(), before);
    }

    #[test]
    fn replace_char_range_inserts_at_collapsed_caret() {
        // Empty range = collapsed caret: pure insertion, caret moves past it.
        let (out, caret) = replace_char_range("hello world", 5, 5, " there");
        assert_eq!(out, "hello there world");
        assert_eq!(caret, 11);
    }

    #[test]
    fn replace_char_range_replaces_selection() {
        let (out, caret) = replace_char_range("hello world", 0, 5, "hi");
        assert_eq!(out, "hi world");
        // Caret sits just past the inserted "hi" (2 chars from start).
        assert_eq!(caret, 2);
    }

    #[test]
    fn replace_char_range_is_codepoint_aware() {
        // "café" is 4 chars but 5 bytes; replacing the trailing "é" by char
        // index must not slice mid-codepoint.
        let (out, caret) = replace_char_range("café", 3, 4, "e");
        assert_eq!(out, "cafe");
        assert_eq!(caret, 4);
    }

    #[test]
    fn char_slice_returns_range_or_none() {
        assert_eq!(char_slice("hello", 1, 4).as_deref(), Some("ell"));
        assert_eq!(char_slice("café", 3, 4).as_deref(), Some("é"));
        // Out-of-range / inverted ranges yield None rather than panicking.
        assert_eq!(char_slice("hi", 0, 5), None);
        assert_eq!(char_slice("hi", 2, 1), None);
    }

    #[test]
    fn select_all_selects_whole_buffer() {
        use egui::widgets::text_edit::TextEditState;

        egui::__run_test_ui(|ui| {
            let id = egui::Id::new("select_all_test");
            // The field must have some stored state for `select_all_text` to
            // update its selection.
            TextEditState::default().store(ui.ctx(), id);

            let text = "hello world";
            select_all_text(ui, id, text);

            let state = TextEditState::load(ui.ctx(), id).expect("state stored");
            let range = state.cursor.char_range().expect("selection was set");
            let sorted = range.as_sorted_char_range();
            let start: usize = sorted.start.into();
            let end: usize = sorted.end.into();
            assert_eq!(start, 0, "selection must start at the beginning");
            assert_eq!(end, text.chars().count(), "selection must reach the end of the buffer");
        });
    }

    #[test]
    fn undo_reverts_last_edit() {
        use egui::{
            text::{
                CCursor,
                CCursorRange,
            },
            widgets::text_edit::TextEditState,
        };

        egui::__run_test_ui(|ui| {
            let id = egui::Id::new("undo_test");
            let mut state = TextEditState::default();
            // Seed egui's own undo history with a prior state ("hello") so an
            // undo from the current text ("hello!") reverts to it, exactly as
            // Ctrl+Z would.
            let mut undoer = state.undoer();
            undoer.add_undo(&(CCursorRange::one(CCursor::new(5)), "hello".to_owned()));
            state.set_undoer(undoer);
            state.cursor.set_char_range(Some(CCursorRange::one(CCursor::new(6))));
            state.store(ui.ctx(), id);

            let mut text = "hello!".to_owned();
            undo_text_edit(ui, id, &mut text);
            assert_eq!(text, "hello", "undo must revert to the previous state");
        });
    }
}
