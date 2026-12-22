//! License and attribution text for the crate and its bundled dictionaries, and
//! a ready-made egui view of it. The wording of every statement here is kept
//! identical to `THIRD_PARTY_NOTICES.md`; change both together.
//!
//! The long statements use `\` line continuations so each paragraph is one
//! logical line and egui can reflow it to the available width.

use egui::{
    FontId,
    Frame,
    Label,
    Margin,
    Rect,
    RichText,
    ScrollArea,
    Ui,
    vec2,
};
use std::sync::OnceLock;

const CRATE_NAME: &str = env!("CARGO_PKG_NAME");
const CRATE_VERSION: &str = env!("CARGO_PKG_VERSION");
const CRATE_LICENSE: &str = include_str!("../../LICENSE");
const CRATE_AUTHORS: &str = env!("CARGO_PKG_AUTHORS");
const CRATE_DESCRIPTION: &str = env!("CARGO_PKG_DESCRIPTION");

// --- en_US Hunspell dictionary (always compiled in) -------------------------

const EN_US_NAME: &str = "en_US Hunspell dictionary";
const EN_US_DESCRIPTION: &str = "The bundled English word list is the Hunspell en_US dictionary (WordNet 2.1 / SCOWL \
                                 based), redistributed unmodified from the JetBrains hunspell-dictionaries \
                                 collection. It is licensed separately from this crate's code, under the two \
                                 licenses below.";
const EN_US_URL: &str = "https://github.com/JetBrains/hunspell-dictionaries";
/// The WordNet license requires its copyright notice and disclaimer to "appear
/// on ALL copies", so it is shown in full rather than behind a collapsed header.
const EN_US_WORDNET_LICENSE: &str = include_str!("dictionaries/en_US_WordNet_license.txt");
const EN_US_LICENSE: &str = include_str!("dictionaries/en_US_license.txt");

// --- UMLS Metathesaurus -----------------------------------------------------

#[cfg(feature = "medical-en")]
const UMLS_NAME: &str = "UMLS Metathesaurus";
/// Clause 10 of the UMLS Metathesaurus License Agreement: acknowledge NLM as the
/// source, "citing the year and version number", without implying endorsement.
#[cfg(feature = "medical-en")]
const UMLS_ACKNOWLEDGEMENT: &str = "The medical vocabulary in this product includes material obtained from the UMLS \
                                    Metathesaurus, version 2026AA (2026), of the U.S. National Library of Medicine \
                                    (NLM). Neither NLM nor any organization whose vocabulary sources are included in \
                                    the UMLS has endorsed this product.";
/// Clause 11(a) of the UMLS Metathesaurus License Agreement. Verbatim: the clause
/// requires this wording to be displayed "in full".
#[cfg(feature = "medical-en")]
const UMLS_COPYRIGHT_NOTICE: &str = "Some material in the UMLS Metathesaurus is from copyrighted sources of the \
                                     respective copyright holders. Users of the UMLS Metathesaurus are solely \
                                     responsible for compliance with any copyright, patent or trademark restrictions \
                                     and are referred to the copyright, patent or trademark notices appearing in the \
                                     original sources, all of which are hereby incorporated by reference.";
/// Clause 11(a) also requires a list of the UMLS vocabularies used, each with its
/// copyright notice and whether all or only a portion of it is present.
#[cfg(feature = "medical-en")]
const UMLS_VOCABULARIES_INTRO: &str = "UMLS Metathesaurus vocabularies used in this product:";
#[cfg(feature = "medical-en")]
const UMLS_VOCABULARIES: [&str; 2] = [
    "RxNorm (RXNORM), version 20AA_260302F. Created by the U.S. National Library of Medicine; the RxNorm normalized \
     names are in the public domain. Only a portion is present: individual words taken from its term names.",
    "Human Phenotype Ontology (HPO), version 2025-11-24. \u{a9} The Human Phenotype Ontology Consortium. Only a \
     portion is present: individual words taken from its term names.",
];
#[cfg(feature = "medical-en")]
const UMLS_URL: &str = "https://www.nlm.nih.gov/research/umls/";

// --- RxNorm -----------------------------------------------------------------

#[cfg(feature = "medical-en")]
const RXNORM_NAME: &str = "RxNorm";
/// NLM's requested acknowledgement wording.
#[cfg(feature = "medical-en")]
const RXNORM_ATTRIBUTION: &str = "This product uses publicly available data courtesy of the U.S. National Library of \
                                  Medicine (NLM), National Institutes of Health, Department of Health and Human \
                                  Services; NLM is not responsible for the product and does not endorse or recommend \
                                  this or any other product.";
#[cfg(feature = "medical-en")]
const RXNORM_SNAPSHOT: &str = "The medical vocabulary in this crate includes words derived from RxNorm version \
                               20AA_260302F, as contained in UMLS 2026AA.";
/// NLM's terms require this to be made known "in a clear and conspicuous
/// manner", so it is rendered in strong text.
#[cfg(feature = "medical-en")]
const RXNORM_NOT_CURRENT: &str =
    "It is a static snapshot and does not reflect the most current/accurate data available from NLM.";

// --- ICD-10-CM --------------------------------------------------------------

#[cfg(feature = "medical-en")]
const ICD_10_CM_NAME: &str = "ICD-10-CM";
#[cfg(feature = "medical-en")]
const ICD_10_CM_ATTRIBUTION: &str = "This product includes words derived from ICD-10-CM (FY2027 release), developed \
                                     by the Centers for Disease Control and Prevention (CDC), National Center for \
                                     Health Statistics (NCHS). The material is otherwise available on the agency \
                                     website for no charge:";
#[cfg(feature = "medical-en")]
const ICD_10_CM_URL: &str = "https://www.cdc.gov/nchs/icd/icd-10-cm/files.html";

// --- Human Phenotype Ontology -----------------------------------------------

#[cfg(feature = "medical-en")]
const HPO_NAME: &str = "Human Phenotype Ontology";
#[cfg(feature = "medical-en")]
const HPO_ATTRIBUTION: &str = "This product is using the Human Phenotype Ontology (version 2025-11-24, as \
                               distributed in UMLS 2026AA). Find out more at \
                               http://www.human-phenotype-ontology.org. See K\u{f6}hler S, et al. \"The Human \
                               Phenotype Ontology in 2021.\" Nucleic Acids Research.";
#[cfg(feature = "medical-en")]
const HPO_URL: &str = "http://www.human-phenotype-ontology.org";

// MeSH is not shipped, so nothing is displayed for it. If a MeSH build is ever
// adopted, the three statements under "MeSH" in `THIRD_PARTY_NOTICES.md` (the
// "Courtesy of the U.S. National Library of Medicine" attribution, the
// no-endorsement statement and the static-snapshot disclosure) must be added
// here in the same commit.

/// Width of the accent bar painted down the left edge of a quoted statement.
const QUOTE_BAR_WIDTH: f32 = 3.0;
/// Height cap for a full license text shown in its own scroll area.
const LICENSE_SCROLL_HEIGHT: f32 = 220.0;
/// Font size of a full, preformatted license text.
const LICENSE_FONT_SIZE: f32 = 10.0;

/// Renders the license and attribution statements this crate needs displayed,
/// for an "About" / "Licenses" section of your app.
///
/// It shows the crate's own license, the notices for the bundled `en_US`
/// dictionary and, when the `medical-en` feature is enabled, the
/// acknowledgements for the medical word list's sources (the UMLS
/// Metathesaurus, RxNorm, ICD-10-CM and the Human Phenotype Ontology).
///
/// The content grows vertically; put it in a scrolling container such as
/// `egui::Window::vscroll(true)` or an `egui::ScrollArea`. Colors come from
/// the active `egui::Visuals`, so it follows light and dark themes.
pub fn license_ui(ui: &mut Ui) {
    ui.horizontal(|ui| {
        ui.heading(CRATE_NAME);
        ui.label(format!("Version {CRATE_VERSION}"));
    });
    ui.small(CRATE_DESCRIPTION);
    ui.label(format!("Created by: {CRATE_AUTHORS}"));
    ui.add_space(12.0);
    ui.label("The source code of this crate is licensed under the Mozilla Public License 2.0.");
    full_license_text(ui, "Mozilla Public License 2.0 (full text)", CRATE_LICENSE);

    ui.add_space(8.0);
    ui.label(
        "The bundled dictionary data is licensed separately from the code. The statements below apply to that data.",
    );

    section(ui, EN_US_NAME);
    en_us_ui(ui);

    #[cfg(feature = "medical-en")]
    medical_ui(ui);
}

fn en_us_ui(ui: &mut Ui) {
    ui.label(EN_US_DESCRIPTION);
    ui.hyperlink(EN_US_URL);
    quote_block(ui, |ui| {
        static REFLOWED: OnceLock<String> = OnceLock::new();
        ui.label(REFLOWED.get_or_init(|| reflow(EN_US_WORDNET_LICENSE)).as_str());
    });
    full_license_text(
        ui,
        "en_US dictionary license: GNU General Public License v2 (full text)",
        EN_US_LICENSE,
    );
}

#[cfg(feature = "medical-en")]
fn medical_ui(ui: &mut Ui) {
    section(ui, UMLS_NAME);
    quote_block(ui, |ui| {
        ui.label(UMLS_ACKNOWLEDGEMENT);
        ui.hyperlink(UMLS_URL);
    });
    quote_block(ui, |ui| {
        ui.label(UMLS_COPYRIGHT_NOTICE);
    });
    ui.label(UMLS_VOCABULARIES_INTRO);
    for vocabulary in UMLS_VOCABULARIES {
        ui.horizontal_top(|ui| {
            ui.label("\u{2022}");
            ui.vertical(|ui| ui.label(vocabulary));
        });
    }

    section(ui, RXNORM_NAME);
    quote_block(ui, |ui| {
        ui.label(RXNORM_ATTRIBUTION);
        ui.add_space(6.0);
        ui.label(RXNORM_SNAPSHOT);
        ui.label(RichText::new(RXNORM_NOT_CURRENT).strong());
    });

    section(ui, ICD_10_CM_NAME);
    quote_block(ui, |ui| {
        ui.label(ICD_10_CM_ATTRIBUTION);
        ui.hyperlink(ICD_10_CM_URL);
    });

    section(ui, HPO_NAME);
    quote_block(ui, |ui| {
        ui.label(HPO_ATTRIBUTION);
        ui.hyperlink(HPO_URL);
    });
}

/// Joins the hard-wrapped lines of each paragraph of a plain-text license so
/// the paragraph can be re-wrapped to the available width. Paragraphs (runs of
/// lines separated by blank lines) are kept, separated by one blank line.
fn reflow(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut at_paragraph_start = true;
    for line in text.trim().lines().map(str::trim) {
        if line.is_empty() {
            if !at_paragraph_start {
                out.push_str("\n\n");
            }
            at_paragraph_start = true;
        } else {
            if !at_paragraph_start {
                out.push(' ');
            }
            out.push_str(line);
            at_paragraph_start = false;
        }
    }
    out
}

/// A separator followed by the name of the source the next statements belong to.
fn section(ui: &mut Ui, name: &str) {
    ui.add_space(4.0);
    ui.separator();
    ui.label(RichText::new(name).strong().size(15.0));
}

/// Sets a statement apart the way a Markdown block quote does: a tinted
/// background spanning the available width, with an accent bar down the left
/// edge. Colors are taken from the current visuals so the block stays readable
/// in both light and dark themes.
fn quote_block(ui: &mut Ui, add_contents: impl FnOnce(&mut Ui)) {
    let fill = ui.visuals().code_bg_color;
    let accent = ui.visuals().hyperlink_color;
    let response = Frame::new()
        .fill(fill)
        .corner_radius(3)
        .inner_margin(Margin {
            left: 12,
            right: 8,
            top: 6,
            bottom: 6,
        })
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            add_contents(ui);
        })
        .response;
    let bar = Rect::from_min_size(response.rect.min, vec2(QUOTE_BAR_WIDTH, response.rect.height()));
    ui.painter().rect_filled(bar, 0.0, accent);
    ui.add_space(4.0);
}

/// A collapsed header holding a full, preformatted license text in a quote
/// block with its own scroll area. `title` doubles as the widget id, so it must
/// be unique within one `license_ui` call.
fn full_license_text(ui: &mut Ui, title: &str, text: &str) {
    ui.collapsing(title, |ui| {
        quote_block(ui, |ui| {
            ScrollArea::both()
                .id_salt(title)
                .max_height(LICENSE_SCROLL_HEIGHT)
                .auto_shrink([false, true])
                .show(ui, |ui| {
                    // Preformatted: fixed-width, never re-wrapped; scrolls sideways if narrow.
                    ui.add(
                        Label::new(RichText::new(text.trim_end()).font(FontId::monospace(LICENSE_FONT_SIZE))).extend(),
                    );
                });
        });
    });
}
