"""
Medical Spellcheck Generator - "medical_spellcheck"

Project goals: parse UMLS / RxNorm and develop two files: "medical.aff" and "medical.dic" files for spellchecking for Hunspell and MySpell dictionaries.
These are used in LibreOffice, OpenOffice

Existing Repository examples: https://github.com/wooorm/dictionaries

Dictionaries are in the dictionary folder at the project root

.dic (Dictionary): A plain text file where each line contains a word, optionally followed by flags separated by a slash (e.g., word/flags). The first line simply indicates the approximate total number of words in the file.
.aff (Affix): A companion file defining morphological prefix and suffix rules. When checking spelling, Hunspell uses these rules to identify root words and validate any alterations.
"""

import argparse
import logging
import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import chain, islice
from typing import Iterable, Iterator, Optional

from enums import (
    UMLSLanguageOfTerm,
    UMLSStringType,
    UMLSSuppresssFlag,
    UMLSTermAbbreviation,
    UMLSTermStatus,
)
from models import MetathesaurusConcept

logger = logging.getLogger("medical_spellcheck")

UMLS_LOCATION = r"C:\Users\Shawn\PycharmProjects\downloads\umls_meta_extracted\umls-2026AA-metathesaurus-full\2026AA\META"
MRCONSO_FILE = r"MRCONSO.RRF"

# Semantic-type file (CUI -> semantic type / TUI). Used to drop whole *kinds* of
# concept - specifically the taxonomy / organism hierarchy (species of bacteria,
# fungi, viruses, plants, animals, ...), which contributes tens of thousands of
# obscure Latin species names that no clinician dictates. Common pathogens
# (Staphylococcus, Streptococcus, Candida, ...) are retained because they also
# appear in non-organism *disease* concepts that are not filtered out here.
MRSTY_FILE = r"MRSTY.RRF"

# UMLS Semantic Network TUIs that make up the "Organisms" hierarchy. Concepts
# carrying any of these are taxonomy entries (genus/species/strain names) and
# are excluded wholesale. See https://lhncbc.nlm.nih.gov/semanticnetwork/ .
ORGANISM_TUIS = {
    "T001",  # Organism
    "T002",  # Plant
    "T004",  # Fungus
    "T005",  # Virus
    "T007",  # Bacterium
    "T008",  # Animal
    "T010",  # Vertebrate
    "T011",  # Amphibian
    "T012",  # Bird
    "T013",  # Fish
    "T014",  # Reptile
    "T015",  # Mammal
    "T016",  # Human
    "T194",  # Archaeon
    "T204",  # Eukaryote
}

# Directory of this generator module. NOT an output location - see OUTPUT_DIR.
GENERATOR_DIR = os.path.dirname(os.path.abspath(__file__))
# The crate root: <repo>/src/medical_dictionary_generator -> <repo>.
CRATE_ROOT = os.path.dirname(os.path.dirname(GENERATOR_DIR))

# Default output directory.
#
# This is deliberately *independent* of where the reference dictionary lives.
# Both used to be derived from this one value, so `--output-dir /tmp/scratch`
# silently moved the en_US reference to `<generator>/dictionaries/en_US.dic` -
# a path that does not exist in this repository - and de-duplication became a
# silent no-op (measured: 35,795 entries instead of 26,105, +37% bloat). Never
# derive the reference location from this value.
OUTPUT_DIR = os.path.join(GENERATOR_DIR, "dictionaries")

# Where the shipped dictionaries actually live (the crate's own dictionary
# folder). This is the real, checked-in location of en_US.dic / en_US.aff and is
# therefore the correct default for the de-duplication reference.
SHIPPED_DICTIONARY_DIR = os.path.join(CRATE_ROOT, "src", "spell_check", "dictionaries")

# Reference dictionary used to drop words that the base English dictionary
# already covers. The medical list is meant to *supplement* en_US, so any word
# already present there is redundant noise in medical.dic.
EN_US_DIC = os.path.join(SHIPPED_DICTIONARY_DIR, "en_US.dic")

# Companion affix file for the reference dictionary. When available, its PFX/SFX
# rules are expanded against en_US.dic so that *derived* forms (e.g.
# "unwillingness" from "willing/UPY", "unwinding" from "wind/UASG") are also
# treated as already covered and removed from medical.dic.
EN_US_AFF = os.path.join(SHIPPED_DICTIONARY_DIR, "en_US.aff")

# Pluralisation suffix flag (must match the SFX rule defined in medical.aff).
PLURAL_FLAG = "S"

# Genitive ("'s") suffix flag (must match the SFX rule defined in medical.aff).
# Mirrors the en_US.aff flag "M" (SFX M 0 's .) so the two dictionaries form the
# possessive consistently.
GENITIVE_FLAG = "M"

# Irregular (Latin/Greek) plural flags. Each must match an SFX class in
# :data:`AFF_CONTENT` and an entry of :data:`LATIN_PLURAL_CLASSES`.
LATIN_FLAG = "I"        # alveolus -> alveoli
GREEK_A_FLAG = "E"      # areola   -> areolae
NEUTER_FLAG = "U"       # acetabulum -> acetabula ; acrochordon -> acrochorda
GREEK_SIS_FLAG = "G"    # dermatosis -> dermatoses
X_FLAG = "X"            # pneumothorax -> pneumothoraces ; hallux -> halluces

# Affix file content. Kept deliberately small: every rule here can turn a
# non-word into an "accepted" word, so rules are only added when the generator
# can *prove* the derived form is real (see `collapse_attested_pairs`).
#
# IMPORTANT: the flag letters and rule lines below must stay in sync with the
# *_FLAG constants and with the collapse passes in `generate()`. A rule that is
# defined here but never applied at generation time is pure false-accept risk
# with no size benefit.
AFF_CONTENT = """SET UTF-8
TRY esianrtolcdugmphbyfvkwz

# Normalise input before checking. Two independent reasons:
#
# 1. The typographic apostrophe. Dictation software (and every word processor)
#    emits U+2019, so without this "Tourette\u2019s" is rejected while
#    "Tourette's" is accepted. Mirrors `ICONV 1` / `ICONV \u2019 '` in en_US.aff.
# 2. Diacritics. medical.dic and en_US.dic are both pure ASCII, so every
#    accented eponym UMLS contains (Charcot, Sjogren, Kienbock, Meniere,
#    Brown-Sequard, ...) would otherwise be flagged when dictated with its
#    accents. The generator folds the *dictionary* side (fold_diacritics) and
#    these rules fold the *user input* side, so both spellings meet in ASCII.
#    The set is derived from the 2026AA FREE corpus, not guessed. spellbook
#    short-circuits ICONV for pure-ASCII input, so unaccented words pay nothing.
ICONV 10
ICONV \u2019 '
ICONV \u00e9 e
ICONV \u00f6 o
ICONV \u00f4 o
ICONV \u00e8 e
ICONV \u00fc u
ICONV \u00e4 a
ICONV \u00e0 a
ICONV \u00eb e
ICONV \u00e7 c

# Split words at hyphens and check each part independently (Hunspell's default,
# made explicit). spellbook honours this, but ONLY for a whole hyphenated input
# and only within this one dictionary. The egui widget's tokenizer already splits
# on '-', so in the app this block is effectively inert: hyphenated terms are
# covered because the generator emits every hyphen sub-part as its own entry.
# Do not set BREAK 0 - collapse_hyphenated_words still assumes it.
BREAK 3
BREAK -
BREAK ^-
BREAK -$

# Digits are part of a word, so "HbA1c" is one token rather than "HbA" + "1c".
# Mirrors en_US.aff. INERT in spellbook 0.4.2 (no WORDCHARS parser); kept for
# real Hunspell. Digit tokens reach check() because the Rust tokenizer
# (src/spell_check.rs word_spans) keeps digits inside words; see
# NOTES-alphanumeric-tokens.md.
WORDCHARS 0123456789

# Minimal affix rules for the supplemental medical word list. A simple
# pluralisation suffix (flag S) is provided so e.g. "statins"/"troponins" are
# accepted, plus a genitive suffix (flag M) for the possessive "'s" form (e.g.
# "Tourette's", "Towne's"); the full English affix machinery lives in en_US.aff.
# The S and M rule lines are intentionally identical to en_US.aff so the two
# dictionaries inflect consistently.
SFX S Y 4
SFX S   y     ies        [^aeiou]y
SFX S   0     s          [aeiou]y
SFX S   0     es         [sxzh]
SFX S   0     s          [^sxzhy]

SFX M Y 1
SFX M   0     's          .

# Latin/Greek plurals. These are applied at generation time ONLY to pairs that
# UMLS actually contains (see `collapse_attested_pairs`), so a head word gains
# the flag only when the irregular plural is attested in the source data - the
# rules cannot invent a plural that no clinician wrote. Flags:
#   I  alveolus -> alveoli        E  areola -> areolae
#   U  acetabulum -> acetabula, acrochordon -> acrochorda
#   G  dermatosis -> dermatoses   (-sis -> -ses: Greek nouns of the -sis class)
#   X  pneumothorax -> pneumothoraces, hallux -> halluces
# Rule order matters within a class: Hunspell applies the first matching rule,
# so the longer stem of flag X (nx) must precede the shorter one (x).
SFX I Y 1
SFX I   us    i           .

SFX E Y 1
SFX E   a     ae          .

SFX U Y 2
SFX U   um    a           .
SFX U   on    a           .

SFX G Y 1
SFX G   sis   ses         .

SFX X Y 2
SFX X   nx    nges        .
SFX X   x     ces         .
"""

# Irregular plural classes applied at generation time, as ``flag -> [(strip,
# add), ...]``. Must match :data:`AFF_CONTENT` exactly; a test asserts this.
LATIN_PLURAL_CLASSES: dict[str, list[tuple[str, str]]] = {
    LATIN_FLAG: [("us", "i")],
    GREEK_A_FLAG: [("a", "ae")],
    NEUTER_FLAG: [("um", "a"), ("on", "a")],
    GREEK_SIS_FLAG: [("sis", "ses")],
    X_FLAG: [("nx", "nges"), ("x", "ces")],
}

# A "word" we are willing to add to the dictionary: a run of letters that may
# contain internal hyphens or apostrophes (e.g. "well-being", "Crohn's").
WORD_RE = re.compile(r"^[A-Za-z]+(?:[-'][A-Za-z]+)*$")

# An alphanumeric "word": like WORD_RE but each component may also contain
# digits (e.g. "HbA1c", "G6PD", "IL-6", "SARS-CoV-2", "CD4-positive").
ALNUM_WORD_RE = re.compile(r"^[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*$")

# --- Alphanumeric token policy (see NOTES-alphanumeric-tokens.md) -----------
# `extract_words` used to strip every digit, so the shipped medical.dic contained
# ZERO digits and real dictated tokens such as HbA1c, G6PD, IL-6, CD4, B12,
# SARS-CoV-2 and COVID-19 were flagged as misspellings. Emitting every
# digit-bearing token found in the three free sources is not viable though: a
# 2026AA scan found 2,970 distinct ones, and the overwhelming majority are not
# words a clinician dictates. Measured breakdown (distinct tokens):
#
#   1,079  start with a digit      - RxNorm strength/pack fragments ("25MG",
#                                    "24HR", "12y", "2-Week", "1-methyl" IUPAC
#                                    fragments, "1st"/"2nd" ordinals)
#     494  start lower-case        - chemical-suffix fragments ("ceteareth-20",
#                                    "oligopeptide-74", "type1", "beta-1a")
#     403  ranges                  - vertebral/dermatome spans ("T11-T12",
#                                    "C12-C14", "M60-M63")
#     338  contain a bare numeric part - RxNorm brand strengths
#                                    ("Kenalog-40", "Stalevo-100", "PEG-400")
#     139  ICD-10-CM codes         - "I70", "QA0", "J40-J4A", "O157"
#      86  PEG/PPG excipient polymers
#      16  longer than 20 chars
#
# So the policy is a small, explicit deny-list of those families. Everything else
# is emitted, which keeps the genuinely dictated tokens (CD4, CD8, HbA1c, G6PD,
# IL-6, IL-2 ... IL-18, IgG1-4, B1...B12, D1...D5, T1...T9, SARS-CoV-2,
# COVID-19, HTLV-1, PCV13, FEV1, CO2, NaHCO3, ZnSO4, anti-CCP-style
# "Anti-GD1a" antibodies, gene symbols such as MLH1/MSH2/KMT2D) while dropping
# the code/strength/polymer noise. Net effect on the 2026AA FREE build: ~+450
# entries, all of them real.
ICD10_CODE_RE = re.compile(r"^[A-TV-Z][0-9]{2,3}(?:\.[0-9]{1,3})?$")
"""An ICD-10-CM diagnosis code: letter, two or three digits, optional dot +
up to 3 digits ("I70", "J63.4", "O157"; "O00-O9A" is handled by the range
rule). The three-digit tail only matches six extra tokens in the 2026AA FREE
corpus (B420, F275, I123, I125, I131, O157), all of them codes, and it is
provenance-gated so no real term is affected."""

RANGE_TOKEN_RE = re.compile(r"^[A-Za-z]?[0-9]+-[A-Za-z]?[0-9]+$")
"""A numeric range: vertebral/dermatome/ICD spans ("T11-T12", "C12-C14",
"1st-2nd", "12-15")."""

BRAND_STRENGTH_RE = re.compile(r"^[A-Z][a-z]+-[0-9]{2,}$")
"""An RxNorm brand strength ("Kenalog-40", "Stalevo-100", "Lidocaine-50").

Deliberately narrow so that real clinical tokens survive: it needs a
Capitalised-lowercase-tail word, so all-caps "COVID-19" and "PEG-400" are not
matched, and it needs two or more digits, so "IL-6" and "SARS-CoV-2" survive.
Rejecting these costs nothing in recall because ``medical.aff`` declares
``BREAK -``, so Hunspell checks "Kenalog" and "40" separately anyway, and the
alphabetic part is emitted on its own by :func:`add_hyphen_sub_parts`.
"""

ORDINAL_RE = re.compile(r"^[0-9]+(?:st|nd|rd|th)$", re.IGNORECASE)
"""An ordinal ("1st", "24th") - prose, not a term."""

EXCIPIENT_POLYMER_RE = re.compile(
    r"^(?:PEG|PPG|PEG-PPG|bis-PEG|di-PEG|bis-PPG)(?:-[0-9A-Za-z]+)*$"
)
"""Macrogol/macrogol-copolymer excipient names ("PEG-400", "PPG-26",
"PEG-PPG-18-18"). Cosmetic/vehicle nomenclature, never dictated."""

CHEMICAL_LOCANT_MIN_LEN = 6
"""Shortest lower-case remainder rescued by :func:`extract_words`' locant
fallback. Six characters excludes the upper-case unit fragments ("MG", "HR",
"UG") that a digit-split used to leak, while keeping every real substituent name
("methyl", "naphthylamine", "diphosphoglycerate")."""

MAX_TOKEN_LEN = 20
"""Longest alphanumeric token accepted. Deliberately generous: real clinical
words are far longer ("esophagogastroduodenoscopy" is 26) - this only trims
systematic chemical strings like "PEG-PPG-18-18-dimethicone"."""


def is_valid_alnum_token(token: str, *, from_icd10cm: bool = False) -> bool:
    """Whether a digit-bearing token is a real term rather than code noise.

    Returns ``False`` for the families enumerated next to the regexes above.
    See NOTES-alphanumeric-tokens.md for the measured counts and the tokenizer
    requirement on the Rust side.

    ``from_icd10cm`` enables the ICD-10 *shape* rule. It is deliberately
    provenance-aware rather than purely shape-based: the pattern
    ``[A-TV-Z][0-9]{2}`` is also the shape of real terms that come from other
    vocabularies - B12 and B6 (vitamins, RxNorm), C18 and C19 (complement
    components and cytokeratin genes, RxNorm/HGNC), T11 and T12 (thyroid
    receptors), Q10 (congenital hypothyroidism screening) - and rejecting those
    cost 139 real entries to remove 139 codes. The rule therefore only fires for
    rows whose SAB is ICD10CM, where the shape really is a diagnosis code.
    """
    if not token[0].isalpha():
        return False                      # "25MG", "12y", "1-methyl"
    if not token[0].isupper():
        return False                      # "ceteareth-20", "type1", "beta-1a"
    if len(token) > MAX_TOKEN_LEN:
        return False
    if from_icd10cm and ICD10_CODE_RE.match(token):
        return False
    if RANGE_TOKEN_RE.match(token):
        return False
    if BRAND_STRENGTH_RE.match(token):
        return False
    if ORDINAL_RE.match(token):
        return False
    if EXCIPIENT_POLYMER_RE.match(token):
        return False
    return True

# Amino acid / nucleotide sequence tokens: two or more single letters joined by
# hyphens, e.g. "A-T", "A-T-G-G", "a-t-a-t-t-t-g-g-c-g-a-t-g-g-c-t-t-c". These
# are biological sequence notations, not real words, so they are dropped.
SEQUENCE_RE = re.compile(r"^[A-Za-z](?:-[A-Za-z])+$")

# Three-letter amino acid codes (standard 20 + selenocysteine/pyrrolysine,
# ambiguity codes, and common non-standard residues). Used to detect peptide
# sequence notations such as "Val-Leu-Asn-Tyr-Tyr-Val-Trp" or
# "Val-Lys-PABC-DOX" which are chemical sequences, not real words.
AMINO_ACID_CODES = {
    "ala", "arg", "asn", "asp", "cys", "gln", "glu", "gly", "his", "ile",
    "leu", "lys", "met", "phe", "pro", "ser", "thr", "trp", "tyr", "val",
    "sec", "pyl", "asx", "glx", "xaa", "xle",
    "orn", "hyp", "nle", "nva", "abu", "aib", "cit", "sar", "dab", "dap",
    "hci", "hse", "hyl", "pen", "cha", "nal", "gla", "aad",
}


def is_amino_acid_sequence(token: str) -> bool:
    """Return ``True`` for hyphen-joined peptide sequences (e.g. ``Val-Leu``).

    A token is treated as an amino acid / peptide sequence when it is made of
    two or more hyphen-separated components and at least two of them are known
    three-letter amino acid codes that also form the majority of components.
    This catches pure sequences (``Val-Leu-Asn-Tyr``) and capped/modified ones
    (``Val-Leu-Gly-OH``, ``Val-Lys-PABC-DOX``, ``Val-MeArg-Gly-Asp``) while
    leaving real hyphenated words (``well-being``, ``I-Macroaggregated``,
    ``Pro-American``) untouched.
    """
    parts = token.split("-")
    if len(parts) < 2:
        return False
    aa = sum(1 for part in parts if part.lower() in AMINO_ACID_CODES)
    return aa >= 2 and aa * 2 >= len(parts)


# Spelled-out amino acid *acyl* residue names (the "-yl" forms used to name
# peptides, e.g. "glutamyl", "leucyl", "phenylalanyl"). Unlike the three-letter
# codes above, these are unambiguous chemistry terms that never appear as
# components of ordinary hyphenated English words, so a single one is enough to
# flag a hyphen-joined token as a systematic peptide/chemical name.
AMINO_ACID_ACYL = {
    "glycyl", "alanyl", "valyl", "leucyl", "isoleucyl", "prolyl",
    "phenylalanyl", "tryptophyl", "tryptophanyl", "methionyl", "seryl",
    "threonyl", "cysteinyl", "cystyl", "tyrosyl", "asparaginyl", "glutaminyl",
    "aspartyl", "aspartoyl", "glutamyl", "glutaryl", "lysyl", "arginyl",
    "histidyl",
    # Modified / non-standard residues commonly seen in UMLS peptide strings.
    "ornithyl", "citrullyl", "hydroxyprolyl", "hydroxylysyl", "selenocysteinyl",
    "pyroglutamyl", "sarcosyl", "norleucyl", "norvalyl", "homoseryl",
    "homocysteinyl", "alloisoleucyl", "pipecolyl", "betaalanyl",
}

# Full amino acid names. On their own these are legitimate dictionary words
# (e.g. "phenylalanine", "glycine"), so they only count toward peptide
# detection when they appear as a *component* of a hyphen-joined token.
AMINO_ACID_NAMES = {
    "glycine", "alanine", "valine", "leucine", "isoleucine", "proline",
    "phenylalanine", "tryptophan", "methionine", "serine", "threonine",
    "cysteine", "cystine", "tyrosine", "asparagine", "glutamine",
    "aspartate", "aspartic", "glutamate", "glutamic", "lysine", "arginine",
    "histidine", "ornithine", "citrulline", "selenocysteine",
    "hydroxyproline", "homoserine", "homocysteine", "norleucine", "norvaline",
}


def is_peptide_name(token: str) -> bool:
    """Return ``True`` for spelled-out peptide / acyl chemical names.

    UMLS contains systematic peptide names written with full amino-acid acyl
    residue names ("-yl" forms) and/or full amino-acid names joined by hyphens,
    e.g. `glutamyl-leucyl-aspartyl-...`, `glutamyl-phenylalanine`,
    `GLUTAMYL-L-TYROSYL-L-PROLYL` or short fragments like `glutamyl-lysyl`.
    These are chemical notations, not real words.

    A hyphen-joined token is treated as such a name when either:

    * at least one part is a known amino-acid acyl residue name (these are
      unambiguous chemistry terms), or
    * at least two parts are amino-acid acyl names or full amino-acid
      names.

    Single (non-hyphenated) tokens such as `phenylalanine` or `glutamyl`
    are left untouched, as are ordinary hyphenated words (`well-being`,
    `Pro-American`).
    """
    parts = token.split("-")
    if len(parts) < 2:
        return False
    acyl = 0
    aa = 0
    for part in parts:
        lower = part.lower()
        if lower in AMINO_ACID_ACYL:
            acyl += 1
            aa += 1
        elif lower in AMINO_ACID_NAMES:
            aa += 1
    return acyl >= 1 or aa >= 2


# Term types (TTY) that do not contribute to clinical terms a clinician would use
# in dictation. Dropping these at the record level removes the *source* of the
# noise (systematic chemical names, machine codes/abbreviations, obsolete
# content, machine-formatted drug strings) instead of pattern-matching each
# generated token. The goal is an aggressively pruned, clinically focused list,
# so we keep human-readable preferred/synonym/ingredient/finding/drug names and
# drop everything that is a code, an abbreviation, a machine format, obsolete,
# or a systematic chemical string.
EXCLUDED_TTY = {
    # --- Systematic chemical / CAS names & MeSH Supplementary Concept Records.
    # Overwhelmingly IUPAC/CAS strings and chemical substance names, not words.
    UMLSTermAbbreviation.CCN,   # Chemical code name
    UMLSTermAbbreviation.CHN,   # Chemical structure name
    UMLSTermAbbreviation.CSN,   # Chemical Structure Name
    UMLSTermAbbreviation.N1,    # Chemical Abstracts Service Type 1 name
    UMLSTermAbbreviation.NM,    # Name of Supplementary Concept
    UMLSTermAbbreviation.CE,    # Entry term for a Supplementary Concept
    UMLSTermAbbreviation.PCE,   # Preferred entry term for Supplementary Concept
    # --- Abbreviations, acronyms and short forms. A clinician dictates the full
    # word, not these contracted/initialism forms (and they are rarely real
    # words on their own).
    UMLSTermAbbreviation.AA,    # Attribute type abbreviation
    UMLSTermAbbreviation.AB,    # Abbreviation in any source vocabulary
    UMLSTermAbbreviation.ACR,   # Acronym
    UMLSTermAbbreviation.MTH_ACR,  # MTH acronym
    UMLSTermAbbreviation.AM,    # Short form of modifier
    UMLSTermAbbreviation.DS,    # Short form of descriptor
    UMLSTermAbbreviation.ES,    # Short form of entry term
    UMLSTermAbbreviation.NS,    # Short form of non-preferred term
    UMLSTermAbbreviation.OSN,   # Official short name
    UMLSTermAbbreviation.PS,    # Short forms that needed full specification
    UMLSTermAbbreviation.QAB,   # Qualifier abbreviation
    UMLSTermAbbreviation.RAB,   # Root abbreviation
    UMLSTermAbbreviation.SS,    # Synonymous "short" forms
    UMLSTermAbbreviation.SSN,   # Source short name (Knowledge Source Server)
    UMLSTermAbbreviation.VAB,   # Versioned abbreviation
    UMLSTermAbbreviation.OA,    # Obsolete abbreviation
    UMLSTermAbbreviation.OAM,   # Obsolete Modifier Abbreviation
    # --- Codes / identifiers that are not natural-language words.
    UMLSTermAbbreviation.CA2,   # ISO country code (alpha-2)
    UMLSTermAbbreviation.CA3,   # ISO country code (alpha-3)
    UMLSTermAbbreviation.CCS,   # FIPS 10-4 country code
    UMLSTermAbbreviation.CSY,   # Code system
    UMLSTermAbbreviation.HTN,   # HL7 Table Name
    # --- Machine-formatted drug name strings (concatenated/delimited/abbreviated
    # formats with no real spacing); the human-readable drug names come from
    # other TTYs (IN, PIN, BN, SCD, SBD, ...).
    UMLSTermAbbreviation.CDA,   # Clinical drug name in abbreviated format
    UMLSTermAbbreviation.CDC,   # Clinical drug name in concatenated format
    UMLSTermAbbreviation.CDD,   # Clinical drug name in delimited format
    # --- Obsolete content (no longer current clinical usage). This complements
    # the SUPPRESS=O filter for sources that flag obsolescence only via TTY.
    UMLSTermAbbreviation.IS,    # Obsolete Synonym
    UMLSTermAbbreviation.LO,    # Obsolete official fully specified name
    UMLSTermAbbreviation.OAF,   # Obsolete active fully specified name
    UMLSTermAbbreviation.OAP,   # Obsolete active preferred term
    UMLSTermAbbreviation.OAS,   # Obsolete active synonym
    UMLSTermAbbreviation.ODN,   # Obsolete Display Name
    UMLSTermAbbreviation.OET,   # Obsolete entry term
    UMLSTermAbbreviation.OF,    # Obsolete fully specified name
    UMLSTermAbbreviation.OLC,   # Obsolete Long common name
    UMLSTermAbbreviation.OLG,   # Obsolete LOINC group name
    UMLSTermAbbreviation.OL,    # Non-current Lower Level Term
    UMLSTermAbbreviation.OM,    # Obsolete modifiers in HCPCS
    UMLSTermAbbreviation.ONP,   # Obsolete non-preferred for language term
    UMLSTermAbbreviation.OOSN,  # Obsolete official short name
    UMLSTermAbbreviation.OPN,   # Obsolete preferred term, natural language form
    UMLSTermAbbreviation.OP,    # Obsolete preferred name
    UMLSTermAbbreviation.MTH_IS,   # MTH-supplied form of obsolete synonym
    UMLSTermAbbreviation.MTH_OAF,  # MTH obsolete active fully specified name
    UMLSTermAbbreviation.MTH_OAP,  # MTH obsolete active preferred term
    UMLSTermAbbreviation.MTH_OAS,  # MTH obsolete active synonym
    UMLSTermAbbreviation.MTH_OET,  # MTH obsolete entry term
    UMLSTermAbbreviation.MTH_OF,   # MTH obsolete fully specified name
    UMLSTermAbbreviation.MTH_OL,   # MTH Non-current Lower Level Term
    UMLSTermAbbreviation.MTH_OPN,  # MTH obsolete preferred (natural language)
    UMLSTermAbbreviation.MTH_OP,   # MTH obsolete preferred term
}


# Source vocabularies (SAB) to KEEP. This is the single biggest quality/size
# lever. UMLS aggregates ~100 sources; most of the bloat is low-yield for
# clinical dictation. In particular the NCBI Taxonomy (SAB "NCBI") alone
# contributes ~377k unique words - overwhelmingly Latin species/strain names of
# bacteria, fungi, viruses and other organisms that a clinician never dictates.
# Restricting to a curated, high-yield clinical set removes that noise at the
# record level (the source), which is far more reliable than trying to pattern
# match obscure terms one by one.
#
# LICENSING NOTE (read before changing these sets):
# The generated word list is a derivative of the source content, so which
# sources may feed a PUBLISHED build is a licensing question, not a quality one.
# The rule for the default (public) build is:
#
#   1. From UMLS, only sources whose Source Restriction Level (SRL) is 0 in that
#      release's own MRSAB.RRF. This is not taken on trust: generate() reads
#      MRSAB.RRF and refuses to build if any included source is not SRL 0 (see
#      check_source_restriction_levels). SRL 0 sources carry no restrictions
#      beyond the general terms of the UMLS licence; SRL 1-4 sources add the
#      restrictions of section 12 of that licence.
#   2. Anything else must come from a release its publisher puts in the public
#      domain, read from the publisher's own file and never through UMLS.
#
#   FREE_SAB     - the UMLS sources of the public build:
#                    RXNORM  - normalised clinical drug/ingredient/brand names
#                              (NLM, SRL 0; NLM states the RxNorm normalised
#                              names and codes are in the public domain).
#                    HPO     - Human Phenotype Ontology clinical phenotype
#                              descriptions (SRL 0). HPO also publishes its own
#                              licence terms (acknowledgement, version display,
#                              no alteration of HPO files); they are quoted in
#                              THIRD_PARTY_NOTICES.md, which carries the
#                              attribution.
#
#   ICD-10-CM is NOT in FREE_SAB and must never be read from MRCONSO.RRF for a
#   public build: the UMLS copy (SAB ICD10CM) is restriction category 4 for US
#   users and 3 for non-US users. The same descriptions are published by
#   CDC/NCHS; the public build reads that release directly via
#   --icd10cm-source (see load_icd10cm_words).
#
#   LICENSED_SAB - clinically valuable but RESTRICTIVELY licensed sources whose
#                  content (and therefore any derived word list) may NOT be
#                  redistributed without a separate agreement. These are opt-in
#                  only, via --include-licensed, and the resulting dictionary is
#                  for personal / authorized use and MUST NOT be published:
#                    SNOMEDCT_US - SNOMED CT US Edition. Requires a SNOMED CT
#                                  Affiliate License (free for use within UMLS
#                                  in Member territories, but redistribution is
#                                  governed by SNOMED International).
#                    MDR         - MedDRA. Requires a MedDRA subscription from
#                                  the MSSO; redistribution is prohibited.
#
# Deliberately excluded examples (available via --include-sab): NCBI
# (taxonomy/species), NCI & MSH (large, research-/chemical-heavy thesauri),
# LNC/LOINC (verbose lab strings), GO/HGNC (gene/molecular biology),
# OMIM/ORPHANET (rare-disease catalogues), plus dozens of small single-source
# synonym sets. Note that many of these carry their own restrictive licenses.
FREE_SAB = {
    "RXNORM",
    "HPO",
}

# UMLS Source Restriction Level required of every source in a public build.
PUBLIC_SRL = "0"

LICENSED_SAB = {
    "SNOMEDCT_US",
    "MDR",
}

# Default allow-list: only the UMLS restriction-level-0 sources, so the bundled
# output can be published. Enable the licensed sources with --include-licensed.
INCLUDED_SAB = set(FREE_SAB)


# A curated allow-list of high-yield clinical terms that MUST be present in the
# final dictionary. As the filters get more aggressive there is a risk of
# accidentally pruning a genuinely useful word; this set is a safety net. After
# all filtering, any of these terms not already present (and not already covered
# by the base en_US dictionary) is re-added, and a warning is logged. Keep it
# focused on words a clinician actually dictates across the common specialties.
MUST_HAVE_TERMS = {
    # Cardiology
    "myocardial", "infarction", "angina", "arrhythmia", "tachycardia",
    "bradycardia", "fibrillation", "ischemia", "ischemic", "atherosclerosis",
    "cardiomyopathy", "pericarditis", "endocarditis", "hypertension",
    "hypotension", "hyperlipidemia", "dyslipidemia",
    # Pulmonary
    "pneumonia", "asthma", "emphysema", "bronchitis", "bronchiectasis",
    "dyspnea", "tachypnea", "hypoxia", "hypoxemia", "pneumothorax",
    "atelectasis", "hemoptysis", "wheezing",
    # GI / hepatology
    "appendicitis", "cholecystitis", "cholelithiasis", "pancreatitis",
    "diverticulitis", "gastritis", "gastroenteritis", "hepatitis",
    "cirrhosis", "colitis", "dysphagia", "hematemesis", "melena",
    "esophagogastroduodenoscopy", "colonoscopy", "cholecystectomy",
    "appendectomy", "colectomy",
    # Neurology
    "seizure", "epilepsy", "migraine", "meningitis", "encephalitis",
    "neuropathy", "paresthesia", "aphasia", "ataxia", "syncope",
    "hemiparesis", "hemiplegia", "dementia",
    # Renal / endocrine / metabolic
    "nephropathy", "nephritis", "pyelonephritis", "proteinuria",
    "hematuria", "hyperkalemia", "hypokalemia", "hyponatremia",
    "hypernatremia", "hyperglycemia", "hypoglycemia", "diabetes",
    "hypothyroidism", "hyperthyroidism", "ketoacidosis",
    # Heme / onc / infectious
    "anemia", "leukocytosis", "leukopenia", "thrombocytopenia",
    "neutropenia", "coagulopathy", "lymphoma", "leukemia", "carcinoma",
    "sarcoma", "melanoma", "metastasis", "metastatic", "sepsis",
    "bacteremia", "cellulitis", "abscess",
    # Common medications
    "acetaminophen", "ibuprofen", "aspirin", "amoxicillin", "azithromycin",
    "ciprofloxacin", "metformin", "insulin", "lisinopril", "atorvastatin",
    "metoprolol", "amlodipine", "omeprazole", "furosemide", "warfarin",
    "heparin", "prednisone", "albuterol", "gabapentin", "levothyroxine",
    # General exam / status
    "afebrile", "febrile", "edema", "erythema", "jaundice", "pallor",
    "cyanosis", "malaise", "lethargy", "tachycardic", "hypertensive",

    # --- Clinical abbreviations / shorthand ---------------------------------
    # The single largest false-reject gap in the dictionary. A precision audit
    # measured 37 of 49 routine abbreviations absent from medical.dic and 20 of
    # 49 rejected by medical UNION en_US: the dictionary shipped `BAU` and
    # `jealosy` while rejecting `DKA`. For a dictation spellchecker a false
    # reject on `DKA` is at least as safety-relevant as a false accept of `BAU`.
    #
    # Every entry below was verified ABSENT from both the 2026AA FREE build and
    # the affix-expanded en_US reference before being added (a test re-checks
    # that they are all valid single tokens). They are absent for a structural
    # reason: RXNORM / ICD10CM / HPO simply do not carry order-set and lab-panel
    # shorthand, and the TTY filter drops the abbreviation term types from the
    # sources that do. Casing follows clinical convention; spellbook accepts the
    # all-caps form of any entry (a title-case entry also matches its ALL-CAPS
    # form), so `HbA1c` also accepts `HBA1C`.
    # Labs / panels
    "ABG", "VBG", "BMP", "CMP", "CBC", "BUN", "Cr", "FBC", "TFTs", "UA",
    "INR", "PTT", "aPTT", "RDW", "PLT", "RET", "HGB", "WBC", "HCT",
    "MCV", "MCH", "MCHC", "ESR", "CRP", "PCT", "BNP", "NTproBNP", "TEG",
    "ROTEM", "CO2", "PO4", "GFR", "eGFR", "A1c", "HbA1", "HbA1c", "OGTT",
    "FPG", "PPG", "CA125", "CA199", "AFP", "CEA", "PSA", "fPSA", "hCG",
    "TSH", "T3", "T4", "FT4", "ACTH", "AMH", "FSH", "LH", "PRL", "C3",
    "C4", "CH50", "IgA", "IgG", "IgM", "IgE", "WNL",
    # Organisms / serology
    "HCV", "HBV", "HDV", "HEV", "HIV", "HTLV", "CMV", "EBV", "HSV", "VZV",
    "RSV", "HPV", "MRSA", "VRE", "ESBL", "TB", "SARS", "MERS", "AIDS",
    "STI", "STD", "UTI", "PID",
    # Cardiac / pulmonary
    "CVA", "TIA", "CAD", "CHF", "MI", "AMI", "NSTEMI", "STEMI", "AFib",
    "SVT", "VT", "VF", "NSR", "COPD", "OSA", "CKD", "AKI", "ARF", "ESRD",
    "DKA", "HHS", "SIADH", "ARDS", "SIRS", "MSOF", "DVT", "PE",
    # Imaging / procedures
    "CXR", "KUB", "MRI", "MRA", "MRCP", "ERCP", "EUS", "POCUS", "TTE",
    "TEE", "ECHO", "ECG", "EKG", "EEG", "EMG", "EP", "ETT", "NGT", "PEG",
    "GJ", "RT", "LMA", "TJR", "THR", "TKR", "IFU",
    # Care settings / units (RxNorm has no concept for most of these; they are
    # order-set and note shorthand only).
    "ICU", "MICU", "SICU", "CCU", "NICU", "PICU", "ED", "OR", "PACU", "LTCF",
    "SNF", "ALF", "Hospice", "Homehealth", "Observation",
    # Orders / route / frequency shorthand
    "NPO", "PRN", "BID", "TID", "QID", "QD", "QOD", "HS", "AC", "PC",
    "PO", "IV", "IM", "SC", "SQ", "SL", "PR", "NG", "OG", "FTU", "DNR",
    "DNI", "STAT",
    # Exam / note shorthand
    "BP", "HR", "RR", "SpO2", "BMI", "BSA", "EBL", "HPI", "PMH", "PSH",
    "FHx", "SocHx", "ROS", "PND", "POC", "OA", "IBS", "IBD", "GERD",
    "PUD", "Crohn", "UC", "BPH", "CSA", "SLE", "RA", "SBO", "LBO",
    "HTN", "SMA", "MDS", "MPN", "CLL", "CML", "AML", "ALL",
    # Molecular / biochemical
    "DNA", "RNA", "mRNA", "tRNA", "rRNA", "cDNA", "gDNA", "siRNA",
    "miRNA", "snRNA", "hnRNA", "preRNA", "ATP", "ADP", "AMP", "GTP",
    "GDP", "GMP", "cAMP", "cGMP", "NAD", "NADP", "NADH", "NADPH", "FAD",
    "FADH", "CoA", "UDP", "UTP", "CTP", "dATP", "dCTP", "dGTP", "dTTP",
    "G6P", "G3P", "PRPP", "THF", "SAH", "SAM", "G6PD", "PK", "HDL",
    "LDL", "VLDL", "IDL", "TNF", "IL-6", "CD4", "CD20", "VEGF", "BRCA1",
    "CYP3A4", "vitD", "HLA", "ABO", "Rh",
    # Drug classes
    "SSRI", "SNRI", "TCA", "MAOI", "NSAID", "PPI", "CCB", "ACE", "ARB",

    # --- Delisted brands that are still dictated ----------------------------
    # RxNorm marks a brand SUPPRESS=O when the product is discontinued, and the
    # generator drops suppressed rows - so a 2026AA regen silently loses these
    # names even though clinicians dictate them daily (Zofran, Mefoxin,
    # Talwin, Sulfazine, Ofirmev, Evusheld, ...). Computed by diffing the
    # shipped dictionary against a fresh 2026AA build and keeping every dropped
    # entry that is a human clinical brand name. Deliberately EXCLUDED:
    # veterinary (Vetrishield, Tera), consumer/product-text fragments (Yums,
    # Hydrin, QSR, Familycare, FLUBOK, HZV, Generess, Caricia, Casporyn) and
    # non-brand chemical fragments (ammoniume, fenortho, myelogram,
    # propofol-Lipuro).
        "A-Hydrocort", "A-MethaPred", "Adlyxin", "Alfenta",
    "Angidol", "Apeaz", "Axid", "Banalg",
    "Belprofen", "Benzaclin", "Berri-Freez", "Betagen",
    "Butatron", "Capastat", "Carprodyl", "ChronoMate",
    "Clindamed", "Cyclafem", "Dent-O-Kain", "Dermakleen",
    "Desogen", "Docefrez", "Duzallo", "Ecpirin",
    "Enuclene", "Evusheld", "Firstflush", "Flura-Loz",
    "Folbalin", "Fucidin", "Gingicaine", "Gonak",
    "Intron", "Ivercare", "Jakemans", "Kineticream",
    "Lartruvo", "Liceout", "Lypqozet", "Mefoxin",
    "Metaxal", "Myorx", "Niravi", "NuLytely",
    "Ofirmev", "PainZone", "Pegintron", "Pharmasal",
    "Pharmaseb", "Primor", "Probuphine", "Retre-Gel",
    "Risvan", "Seizalam", "Sochlor", "Sprayzoin",
    "Sulfazine", "Sylatron", "Synercid", "Talwin",
    "Tanzeum", "Toxi-Sorb", "Ukoniq", "Vaniqa",
    "Vesanoid", "Xeglyze", "Xylamed", "Zaldyon",
    "Zofran",
}


# MRCONSO.RRF is a pipe ("|") delimited file. Column order (0-based):
# 0 CUI, 1 LAT, 2 TS, 3 LUI, 4 STT, 5 SUI, 6 ISPREF, 7 AUI, 8 SAUI, 9 SCUI,
# 10 SDUI, 11 SAB, 12 TTY, 13 CODE, 14 STR, 15 SRL, 16 SUPPRESS, 17 CVF
_NUM_FIELDS = 18


def _to_optional(value: str) -> Optional[str]:
    """Empty MRCONSO fields are optional values."""
    return value if value != "" else None


# Rows dropped by :func:`parse_line`, keyed ``"<FIELD>=<value>"`` (e.g.
# ``"LAT=SLK"``) or ``"other"`` for non-enum malformations. Module-level so the
# streaming parser stays allocation-free; reported by
# :func:`log_parse_drop_counts`. Reset per run by :func:`generate`.
DROP_COUNTS: Counter[str] = Counter()


def _parse_enum(enum_cls, field_name: str, value: str):
    """Convert ``value`` to ``enum_cls``, counting (and returning ``None`` for)
    values the enum does not know.

    Without the counter, an enum that lags behind the UMLS release drops rows in
    total silence: `enums.py` was missing ``SLK``/``SLV``, and 239,988 MRCONSO
    rows disappeared into a bare ``except ValueError: return None``.
    """
    try:
        return enum_cls(value)
    except ValueError:
        DROP_COUNTS[f"{field_name}={value}"] += 1
        return None


def log_parse_drop_counts() -> Counter[str]:
    """Log (once) every field/value dropped by :func:`parse_line`.

    Returns the counter so callers/tests can inspect it. A non-empty counter
    means the UMLS release contains values our enums do not model: the fix is
    normally to add the value to `enums.py`, not to ignore the row.
    """
    if DROP_COUNTS:
        worst = ", ".join(f"{k}: {v}" for k, v in DROP_COUNTS.most_common(12))
        logger.warning(
            "Dropped %d MRCONSO row(s) with unparseable field values (%d kinds). "
            "If these are legitimate UMLS values, add them to enums.py: %s",
            sum(DROP_COUNTS.values()),
            len(DROP_COUNTS),
            worst,
        )
    return DROP_COUNTS


def parse_line(line: str) -> Optional[MetathesaurusConcept]:
    """Parse a single MRCONSO.RRF line into a :class:`MetathesaurusConcept`.

    Returns `None` for blank lines or malformed records. Unknown enum values are
    counted in :data:`DROP_COUNTS` (see :func:`_parse_enum`) instead of being
    dropped silently.
    """
    line = line.rstrip("\n").rstrip("\r")
    if not line:
        return None
    fields = line.split("|")
    # Each well-formed record ends with a trailing "|", producing one extra,
    # empty element after split().
    if len(fields) < _NUM_FIELDS:
        return None
    lat = _parse_enum(UMLSLanguageOfTerm, "LAT", fields[1])
    if lat is None:
        return None
    ts = _parse_enum(UMLSTermStatus, "TS", fields[2])
    if ts is None:
        return None
    stt = None
    if fields[4]:
        stt = _parse_enum(UMLSStringType, "STT", fields[4])
        if stt is None:
            return None
    tty = _parse_enum(UMLSTermAbbreviation, "TTY", fields[12])
    if tty is None:
        return None
    suppress = _parse_enum(UMLSSuppresssFlag, "SUPPRESS", fields[16])
    if suppress is None:
        return None
    try:
        return MetathesaurusConcept(
            CUI=fields[0],
            LAT=lat,
            TS=ts,
            LUI=fields[3],
            STT=stt,
            SUI=fields[5],
            ISPREF=fields[6] == "Y",
            AUI=fields[7],
            SAUI=_to_optional(fields[8]),
            SCUI=_to_optional(fields[9]),
            SDUI=_to_optional(fields[10]),
            SAB=fields[11],
            TTY=tty,
            CODE=fields[13],
            STR=fields[14],
            SRL=int(fields[15]) if fields[15] else 0,
            SUPPRESS=suppress,
            CVF=int(fields[17]) if fields[17] else None,
        )
    except ValueError:
        # Non-numeric SRL/CVF - a genuinely malformed row, not an enum gap.
        DROP_COUNTS["other"] += 1
        return None


def iter_concepts(path: str, limit: Optional[int] = None) -> Iterator[MetathesaurusConcept]:
    """Stream :class:`MetathesaurusConcept` records from an MRCONSO.RRF file."""
    count = 0
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            concept = parse_line(raw)
            if concept is None:
                continue
            yield concept
            count += 1
            if limit is not None and count >= limit:
                break


def is_relevant(
    concept: MetathesaurusConcept,
    included_sab: Optional[set[str]] = None,
    keep_obsolete_brands: bool = True,
) -> bool:
    """Keep only English, non-suppressed concept names from high-yield sources.

    Filtering, in order:

    * language must be English and the record must not be suppressed, with one
      exception when ``keep_obsolete_brands`` is set (the default): an RxNorm
      brand name (``SAB`` RXNORM, ``TTY`` BN) marked obsolete is kept. RxNorm
      obsoletes a brand when the product leaves the market, but clinicians go
      on writing the name for years - as shorthand for the drug, and in
      medication histories - so "Vioxx" and "Darvon" are still correct
      spellings. Editor-suppressed (Y/E) rows stay dropped;
    * the source vocabulary (``SAB``) must be in ``included_sab`` (defaults to
      :data:`INCLUDED_SAB`) - this is the biggest quality/size lever, removing
      whole low-yield sources such as the NCBI Taxonomy (bacteria/species
      names). Pass an empty set to accept *all* sources;
    * the term type (``TTY``) must not be in :data:`EXCLUDED_TTY` - systematic
      chemical/CAS names, MeSH Supplementary Concept Record names,
      abbreviations/acronyms/short forms, machine codes, machine-formatted drug
      strings and obsolete content, none of which are dictatable clinical terms.
    """
    if included_sab is None:
        included_sab = INCLUDED_SAB
    if concept.LAT != UMLSLanguageOfTerm.ENG:
        return False
    if concept.SUPPRESS in (UMLSSuppresssFlag.Y, UMLSSuppresssFlag.E):
        return False
    if concept.SUPPRESS == UMLSSuppresssFlag.O and not (
        keep_obsolete_brands
        and concept.SAB == "RXNORM"
        and concept.TTY == UMLSTermAbbreviation.BN
    ):
        return False
    if included_sab and concept.SAB not in included_sab:
        return False
    if concept.TTY in EXCLUDED_TTY:
        return False
    return True


def fold_diacritics(token: str) -> str:
    """Fold accented characters to ASCII (``Sjögren`` -> ``Sjogren``).

    ``medical.dic`` ships pure ASCII and ``en_US.dic`` does too, so every
    diacritic-bearing eponym UMLS contains (``Charcôt``, ``Sézary``,
    ``Kienböck``, ``Brown-Séquard``, ... - 43 distinct tokens in 2026AA FREE)
    was previously dropped by :data:`WORD_RE` and flagged in the UI. Folding on
    the *dictionary* side plus the ``ICONV`` rules in :data:`AFF_CONTENT` (which
    fold the user's accented input the same way) makes both ``Sjogren`` and
    ``Sjögren`` resolve to the same entry.
    """
    if token.isascii():
        return token
    decomposed = unicodedata.normalize("NFKD", token)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


# Characters folded by :func:`fold_diacritics` that also need a matching ICONV
# rule so accented *input* folds the same way. Derived from the 2026AA FREE
# corpus (see the probe in the round notes) rather than guessed: e/o/o/e/u/a/a/e/c.
ICONV_FOLDS: tuple[tuple[str, str], ...] = (
    ("\u00e9", "e"),  # e-acute      Charcot, Sezary
    ("\u00f6", "o"),  # o-umlaut     Sjogren, Kienbock
    ("\u00f4", "o"),  # o-circumflex Charcot
    ("\u00e8", "e"),  # e-grave      Meniere, Dejerine
    ("\u00fc", "u"),  # u-umlaut     Gerstmann-Straussler
    ("\u00e4", "a"),  # a-umlaut     Straussler
    ("\u00e0", "a"),  # a-grave      Folie a deux
    ("\u00eb", "e"),  # e-umlaut     Pelger-Huet
    ("\u00e7", "c"),  # c-cedilla    Behcet
)


def extract_words(
    text: str, allow_digits: bool = True, *, from_icd10cm: bool = False
) -> Iterator[str]:
    """Split a concept string into individual dictionary words.

    Splits on whitespace and on punctuation that is not part of a word (commas,
    parentheses, slashes, etc.), then yields tokens that look like real words.

    Two non-obvious behaviours, both measured (see the round notes):

    * **Accented characters are folded to ASCII** (see :func:`fold_diacritics`).
      Hyphen sub-parts are NOT emitted here; that is a separate post-pass,
      :func:`add_hyphen_sub_parts`, so this function keeps whole-token semantics.
    * **Accented characters are folded to ASCII** (see :func:`fold_diacritics`).

    With ``allow_digits`` (the default) a token may contain digits - "HbA1c",
    "G6PD", "IL-6", "SARS-CoV-2" - subject to :func:`is_valid_alnum_token`,
    which rejects ICD-10 codes, vertebral ranges, RxNorm strengths and
    excipient polymer names. Pass ``False`` for the pre-2026 behaviour (digits
    act as word separators, so "HbA1c" yields "HbA" and "c").
    """
    # Fold FIRST, then split: the splitter treats any non-ASCII letter as a
    # separator, so folding per-token would turn "Sjogren" into "Sj" + "gren".
    text = fold_diacritics(text)
    splitter = r"[^A-Za-z0-9'\-]+" if allow_digits else r"[^A-Za-z'\-]+"
    for raw_token in re.split(splitter, text):
        raw_token = raw_token.strip("-'")
        if len(raw_token) < 2:
            continue
        if SEQUENCE_RE.match(raw_token):
            # Amino acid / nucleotide sequence (e.g. "A-T-G-G"); not a word.
            continue
        if is_amino_acid_sequence(raw_token):
            # Peptide sequence (e.g. "Val-Leu-Asn-Tyr"); not a word.
            continue
        if is_peptide_name(raw_token):
            # Spelled-out peptide / acyl name (e.g. "glutamyl-leucyl-..."); not
            # a word.
            continue
        token = raw_token
        if WORD_RE.match(token):
            yield token
            continue
        if not allow_digits:
            continue
        if ALNUM_WORD_RE.match(token) and is_valid_alnum_token(
            token, from_icd10cm=from_icd10cm
        ):
            yield token
            continue
        # FALLBACK for locant-prefixed chemical names. With digits treated as
        # word characters, "2-methylbutyryl-CoA" or "2,3-diphosphoglycerate"
        # arrives as ONE token and the alphanumeric policy rejects it (leading
        # digit). Before digits were word characters those strings split on the
        # digit and yielded "methylbutyryl" / "diphosphoglycerate" - real words
        # that must not be lost. Measured: without this fallback 393 in-sample
        # tokens that the shipped dictionary accepted became newly flagged
        # (methylglutaconic, naphthylamine, diphosphoglycerate, ...).
        #
        # Deliberately narrow: only a *lower-case-initial* remainder of at least
        # CHEMICAL_LOCANT_MIN_LEN characters is rescued. That is the shape of a
        # chemical substituent name, and it excludes the noise the same shape
        # would otherwise resurrect - "25MG" -> "MG" and "24HR" -> "HR" are
        # upper-case and short, so they stay rejected.
        if token[0].isdigit():
            remainder = token.lstrip("0123456789").strip("-'")
            if (
                len(remainder) >= CHEMICAL_LOCANT_MIN_LEN
                and remainder[0].islower()
                and WORD_RE.match(remainder)
                and not is_amino_acid_sequence(remainder)
                and not is_peptide_name(remainder)
            ):
                yield remainder


def add_hyphen_sub_parts(
    words: Iterable[str], *, from_icd10cm: bool = False
) -> set[str]:
    """Also emit every hyphen-separated part of a word as its own entry.

    WHY. The Rust tokenizer (``spell_check.rs::word_spans``) treats ``-`` as a
    *separator*, so ``check()`` is never called with a hyphenated token and a
    hyphenated head word is unreachable from prose: the shipped dictionary had
    ``Cheyne-Stokes`` but not ``Cheyne``, so "Cheyne-Stokes" was flagged anyway
    and ``medical.aff``'s ``BREAK -`` block was dead code. 1,274 shipped entries
    were unreachable this way, and 1,475 of their 2,463 sub-parts were absent as
    standalone entries. Emitting the parts removes ~73% of in-sample false flags
    - by far the largest single win available in the generator.

    Deliberately **unfiltered**. A "part must appear in >= 2 head words" filter
    was measured and is harmful: 91% of the candidate parts occur in exactly one
    head word, so the filter cut the benefit from 73.4% to 12.2%. The precision
    cost is a few hundred odd-looking fragments (``atlanto``, ``depo``, RxNorm
    biosimilar suffixes such as ``aacf``) that no clinician types as free text,
    traded against fixing the majority of real false flags.

    Parts are validated with the same token rules as whole words, and are added
    BEFORE the en_US de-duplication pass so ordinary English parts
    (``syndrome``, ``based``) are removed again by the normal pipeline.
    """
    out: set[str] = set()
    for word in words:
        out.add(word)
        if "-" not in word:
            continue
        for part in word.split("-"):
            part = fold_diacritics(part.strip("-'"))
            if len(part) < 2:
                continue
            if WORD_RE.match(part) or (
                ALNUM_WORD_RE.match(part)
                and is_valid_alnum_token(part, from_icd10cm=from_icd10cm)
            ):
                out.add(part)
    return out


def load_excluded_cuis(
    path: str, tuis: Iterable[str] = ORGANISM_TUIS
) -> set[str]:
    """Load the CUIs whose semantic type (TUI) is in ``tuis`` from MRSTY.RRF.

    MRSTY.RRF is pipe-delimited as ``CUI|TUI|STN|STY|ATUI|CVF|``. The returned
    set is used to drop whole concepts (e.g. the taxonomy / organism hierarchy)
    regardless of source or term type. Returns an empty set if the file is
    missing (the filter then becomes a no-op).
    """
    tuis = set(tuis)
    cuis: set[str] = set()
    if not path or not os.path.exists(path):
        logger.warning("Semantic-type file %s not found; skipping organism filter", path)
        return cuis
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            parts = raw.split("|", 2)
            if len(parts) >= 2 and parts[1] in tuis:
                cuis.add(parts[0])
    return cuis


def build_word_set(
    concepts: Iterable[MetathesaurusConcept],
    included_sab: Optional[set[str]] = None,
    exclude_cuis: Optional[set[str]] = None,
    keep_obsolete_brands: bool = True,
    obsolete_brand_only: Optional[set[str]] = None,
) -> set[str]:
    """Build the de-duplicated set of dictionary words from concept records.

    ``included_sab`` is forwarded to :func:`is_relevant` (the source-vocabulary
    allow-list); ``None`` uses the default :data:`INCLUDED_SAB`. ``exclude_cuis``
    is an optional set of concept identifiers to skip entirely (e.g. the
    taxonomy / organism CUIs from :func:`load_excluded_cuis`).

    If ``obsolete_brand_only`` is given it is filled with the words that came
    *only* from obsolete RxNorm brand rows (see :func:`is_relevant`), i.e. the
    words that are in the result solely because ``keep_obsolete_brands`` is on.
    :func:`drop_near_miss_words` screens exactly that set.
    """
    words: set[str] = set()
    current: set[str] = set()
    for concept in concepts:
        if exclude_cuis and concept.CUI in exclude_cuis:
            continue
        if not is_relevant(
            concept, included_sab=included_sab, keep_obsolete_brands=keep_obsolete_brands
        ):
            continue
        # ``from_icd10cm`` lets the ICD-10 *shape* rule fire only on rows that
        # actually are ICD-10 codes, so B12/C18/T11 (real terms that merely look
        # like codes) survive from their HPO/RxNorm rows.
        obsolete = concept.SUPPRESS == UMLSSuppresssFlag.O
        for word in extract_words(
            concept.STR, from_icd10cm=concept.SAB == "ICD10CM"
        ):
            words.add(word)
            if not obsolete:
                current.add(word)
    if obsolete_brand_only is not None:
        obsolete_brand_only.clear()
        obsolete_brand_only.update(words - current)
    return words


def _one_deletion_forms(word: str) -> set[str]:
    return {word[:i] + word[i + 1 :] for i in range(len(word))}


def _is_one_edit_apart(a: str, b: str) -> bool:
    """True if ``a`` and ``b`` differ by exactly one insertion, deletion,
    substitution or transposition of adjacent letters."""
    if a == b:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        if len(diff) == 1:
            return True
        return (
            len(diff) == 2
            and diff[1] == diff[0] + 1
            and a[diff[0]] == b[diff[1]]
            and a[diff[1]] == b[diff[0]]
        )
    longer, shorter = (a, b) if len(a) > len(b) else (b, a)
    return len(longer) - len(shorter) == 1 and shorter in _one_deletion_forms(longer)


def drop_near_miss_words(
    candidates: Iterable[str], accepted: Iterable[str]
) -> tuple[set[str], dict[str, str]]:
    """Split ``candidates`` into those safe to add and those that would mask a typo.

    A candidate is dropped when it is exactly one edit (insert, delete,
    substitute, or swap of adjacent letters; case ignored) from a word in
    ``accepted``: adding it would make that one-keystroke slip stop being
    flagged. This is what keeps obsolete brand names from teaching the checker
    ``azinthromycin`` (one letter from azithromycin) or ``arisoprodol``
    (carisoprodol), both of which RxNorm lists as obsolete brands.

    Returns ``(kept, dropped)`` where ``dropped`` maps each rejected candidate to
    one accepted word it collides with (the smallest, for a stable log).
    Candidates are not compared with each other, and a candidate that is itself
    in ``accepted`` under another casing is kept.
    """
    accepted_lower = {word.lower() for word in accepted}
    index: dict[str, set[str]] = {}
    for word in accepted_lower:
        index.setdefault(word, set()).add(word)
        for form in _one_deletion_forms(word):
            index.setdefault(form, set()).add(word)
    kept: set[str] = set()
    dropped: dict[str, str] = {}
    for candidate in sorted(candidates):
        lower = candidate.lower()
        if lower in accepted_lower:
            kept.add(candidate)
            continue
        nearby: set[str] = set()
        for form in {lower} | _one_deletion_forms(lower):
            nearby |= index.get(form, set())
        hits = sorted(word for word in nearby if _is_one_edit_apart(lower, word))
        if hits:
            dropped[candidate] = hits[0]
        else:
            kept.add(candidate)
    return kept, dropped


class ReferenceDictionaryError(FileNotFoundError):
    """The de-duplication reference dictionary could not be found.

    Raised by :func:`resolve_reference_dictionary` unless the caller explicitly
    opts out with ``allow_missing_reference=True`` (CLI: ``--allow-missing-reference``).
    A missing reference used to be a single WARNING line buried in a 160-second
    run's log, and the output silently grew by ~37% - which is worse than
    failing, because the bloated dictionary still looked plausible.
    """


def resolve_reference_dictionary(
    exclude_dic: Optional[str] = EN_US_DIC,
    exclude_aff: Optional[str] = EN_US_AFF,
    allow_missing_reference: bool = False,
) -> tuple[Optional[str], Optional[str]]:
    """Validate the de-duplication reference paths and return them.

    Returns the ``(dic, aff)`` pair to use, or ``(None, None)`` when de-dup was
    explicitly disabled by passing an empty ``exclude_dic``.

    Raises :class:`ReferenceDictionaryError` when ``exclude_dic`` names a file
    that does not exist and ``allow_missing_reference`` is False. The companion
    ``.aff`` is *not* fatal - expanding affix rules is an optimisation, and
    matching bare head words is a legitimate (if weaker) mode.
    """
    if not exclude_dic:
        logger.warning(
            "De-duplication against the base English dictionary is DISABLED "
            "(no --exclude-dic); the output will contain every word en_US "
            "already covers."
        )
        return None, None
    if not os.path.exists(exclude_dic):
        if allow_missing_reference:
            logger.warning(
                "Reference dictionary %s not found; continuing WITHOUT "
                "de-duplication because --allow-missing-reference was given. "
                "Expect a substantially larger dictionary.",
                exclude_dic,
            )
            return None, None
        raise ReferenceDictionaryError(
            f"de-duplication reference dictionary not found: {exclude_dic!r}. "
            f"The default is the shipped copy at {EN_US_DIC!r}; pass "
            f"--exclude-dic to point somewhere else, or "
            f"--allow-missing-reference to build deliberately without de-dup."
        )
    if exclude_aff and not os.path.exists(exclude_aff):
        logger.warning(
            "Reference affix file %s not found; de-duplicating against bare "
            "en_US head words only (derived forms such as 'unwillingness' will "
            "not be recognised as already covered).",
            exclude_aff,
        )
        return exclude_dic, None
    return exclude_dic, exclude_aff


def load_reference_words(path: str) -> set[str]:
    """Load the (lower-cased) head words of a Hunspell/MySpell `.dic` file.

    Each `.dic` line is `word` optionally followed by `/flags` and/or
    space-separated morphological data. We only need the head word. The first
    line (an approximate word count) and blank lines are ignored. Words are
    lower-cased, so the comparison against the medical list is case-insensitive
    (e.g. `Albumin` is treated as already covered by `albumin`).
    """
    reference: set[str] = set()
    if not path or not os.path.exists(path):
        logger.warning("Reference dictionary %s not found; skipping de-duplication", path)
        return reference
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        first = True
        for raw in handle:
            line = raw.rstrip("\n").rstrip("\r").strip()
            if first:
                first = False
                # Skip the leading count line (it is just a number).
                if line.isdigit():
                    continue
            if not line:
                continue
            # Drop morphological data (after the first whitespace) and the
            # affix flags (after the first "/").
            head = line.split(None, 1)[0]
            head = head.split("/", 1)[0]
            head = head.strip("-'")
            if head:
                reference.add(head.lower())
    return reference


def remove_reference_words(words: Iterable[str], reference: set[str]) -> set[str]:
    """Drop words already present in ``reference`` (compared case-insensitively)."""
    if not reference:
        return set(words)
    return {word for word in words if word.lower() not in reference}


def collapse_hyphenated_words(
    words: Iterable[str], reference: Optional[set[str]] = None
) -> set[str]:
    """Drop hyphenated words whose every component is independently coverable.

    Hunspell's default ``BREAK`` table (also set explicitly in ``medical.aff``)
    splits an unknown word at hyphens and re-checks each part, so a hyphenated
    compound like ``cytokine-induced`` is accepted as long as both ``cytokine``
    and ``induced`` are accepted on their own. Storing every such combination
    (``Cytokine-associated``, ``Cytokine-based``, ``Cytokine-induced`` ...) is
    therefore redundant and only bloats the list.

    A hyphenated word is dropped when *every* one of its hyphen-separated
    components is independently coverable, i.e. each component (compared
    case-insensitively) is either:

    * present in ``reference`` (the base en_US dictionary, affix-expanded), or
    * present as a standalone, non-hyphenated word in ``words``.

    Hyphenated words with a component that is not otherwise covered (e.g.
    ``I-Macroaggregated``) are kept, since Hunspell could not validate them
    from their parts alone.
    """
    words = set(words)
    reference = reference or set()
    # Words that can stand on their own: the base dictionary plus every
    # non-hyphenated medical word.
    coverable = reference | {w.lower() for w in words if "-" not in w}
    result: set[str] = set()
    for word in words:
        if "-" in word:
            parts = word.split("-")
            if all(part and part.lower() in coverable for part in parts):
                continue
        result.add(word)
    return result


def _fewest_capitals_first(word: str) -> tuple:
    """Sort key preferring the least-capitalised surface form (``Tylenol`` > ``TYLENOL``).

    The project's casing convention, first established in
    :func:`collapse_case_variants`: a Title-case entry also accepts its all-caps
    form, whereas an all-caps entry does not accept the Title-case one, so when
    only one capitalised variant can survive it should be the one with the
    fewest upper-case letters. The raw string is the final tie-break so the order
    is total and never depends on set iteration order.
    """
    return (sum(1 for ch in word if ch.isupper()), word)


def collapse_case_variants(words: Iterable[str]) -> set[str]:
    """Collapse case-only duplicates (``Cytokine``/``CYTOKINE``/``cytokine``).

    Hunspell accepts the capitalised and all-caps forms of a *lower-case* root
    automatically, so storing every case variant is redundant. For each group of
    words that share a lower-cased form:

    * if the lower-case surface form is present, keep **only** it (the Title-case
      and ALL-CAPS variants are then accepted for free), otherwise
    * the word never occurs in lower case (a genuinely capitalised brand name,
      eponym or acronym such as ``Tylenol`` or ``MRSA``); keep a single best
      capitalised form - the one with the *fewest* upper-case letters (prefer
      ``Tylenol`` over ``TYLENOL``), since a Title-case entry also accepts its
      all-caps form whereas an all-caps entry does not accept the Title-case
      one.

    This is the largest easy intra-list win and respects the project's intent of
    keeping legitimately capitalised names (those simply have no lower-case form
    to collapse onto).
    """
    groups: dict[str, list[str]] = {}
    for word in words:
        groups.setdefault(word.lower(), []).append(word)
    result: set[str] = set()
    for lower, variants in groups.items():
        if lower in variants:
            result.add(lower)
            continue
        # No lower-case form: keep the variant with the fewest capital letters
        # (ties broken alphabetically for deterministic output).
        best = min(variants, key=_fewest_capitals_first)
        result.add(best)
    return result


def classify_hunspell_casing(word: str) -> str:
    """spellbook's ``classify_casing`` (spellbook-0.4.2 ``src/lib.rs:462``).

    Returns one of ``"none"`` (all lower), ``"init"`` (only the first letter
    capital), ``"all"`` (no lower-case letters), ``"pascal"`` (first letter
    capital plus other capitals) or ``"camel"`` (first letter lower, some other
    capital). Mirrors Hunspell's NOCAP / INITCAP / ALLCAP / HUHINITCAP / HUHCAP.
    """
    upper = sum(1 for ch in word if ch.isupper())
    lower = sum(1 for ch in word if ch.islower())
    if upper == 0:
        return "none"
    first_capital = word[0].isupper()
    if first_capital and upper == 1:
        return "init"
    if lower == 0:
        return "all"
    if first_capital:
        return "pascal"
    return "camel"


# Head words shorter than this are never de-capitalised. Two-letter names are
# overwhelmingly acronyms (``CT``, ``PE``, ``RA``) whose capitalisation is the
# point, and the win from de-casing them is negligible.
MIN_DECAPITALISE_LEN = 3


def add_lowercase_headwords(
    words: Iterable[str], min_len: int = MIN_DECAPITALISE_LEN
) -> tuple[set[str], dict[str, str]]:
    """Make capitalised head words accept their lower-cased input.

    WHY. spellbook only tries the lower-cased form of a word when the *input*
    was already capitalised. ``Checker::spell_casing`` (checker.rs:194) routes an
    all-lower-case input straight to an exact lookup, and only reaches
    ``spell_casing_title`` - which is what tries the lower-case form - for
    ``Casing::Init`` / ``Casing::All`` input. So a Title-case head word does NOT
    accept its lower-case input: with the shipped dictionary ``Eclampsia`` checks
    true but ``eclampsia`` checks false. Measured on the shipped dictionaries,
    case-only failures are 3.4% of flagged token *occurrences* in-sample and
    4.1% held-out, and 10,011 of 25,703 head words (39%) are capitalised with no
    lower-case twin.

    spellbook exposes ``check_lower_as_title(true)`` to fix this at runtime, but
    that costs a second lookup on every lower-case word: perf-fix measured 1.294
    vs 0.947 us/word, a **1.4x** check cost, on the UI path. Doing it in the
    dictionary is free at runtime and symmetric, so this is the adopted route.

    WHAT. For every head word that is capitalised and has no lower-case twin:

    * ``init`` (``Eclampsia``) - **replace** with the lower-case form. A
      lower-case head word accepts lower, Title and ALL-CAPS input via
      ``spell_casing_title`` / ``spell_casing_upper``, so nothing is lost and the
      dictionary does not grow.
    * ``all`` / ``pascal`` / ``camel`` (``NPO``, ``HbA1c``, ``Anti-GD1a``) -
      **add** the lower-case twin and keep the original. A lower-case twin still
      does not accept a Pascal input (``hba1c`` does not match ``HbA1c``, because
      spellbook's ``titlecase`` lower-cases the tail), so the original is needed
      for that casing.

    Words shorter than ``min_len`` are left alone, and a word is never touched
    when its lower-case form is already a head word (that group is handled by
    :func:`collapse_case_variants`).

    Returns ``(words, flags)`` where ``flags`` maps each *added* lower-case twin
    to the flag string of the head word it came from, so an added twin keeps its
    affix rules (``Eclampsia/S`` must yield ``eclampsia/S``, not a bare
    ``eclampsia`` that rejects ``eclampsias``). Replaced words inherit the
    original's flags automatically because the caller keys flags by word.
    """
    words = set(words)
    lower_present = {w for w in words if w == w.lower()}
    result: set[str] = set()
    added_flags: dict[str, str] = {}
    # Iterated in a fixed order, NOT set order. Two capitalised variants of the
    # same lower group (``HBS`` + ``HbS``, reachable via --keep-case-variants) map
    # to the SAME twin key ``hbs``, and a last-write-wins assignment over set
    # order made the twin's inherited flags depend on PYTHONHASHSEED - the same
    # bug class as _collapse_by_suffix. Preferring the fewest-capitals source
    # matches collapse_case_variants' documented casing convention.
    for word in sorted(words, key=_fewest_capitals_first):
        casing = classify_hunspell_casing(word)
        if len(word) < min_len or word.lower() in lower_present:
            result.add(word)
            continue
        if casing == "init":
            result.add(word.lower())
        elif casing in ("all", "pascal", "camel"):
            result.add(word)
            twin = word.lower()
            result.add(twin)
            # setdefault + the sort above = the fewest-capitals source wins.
            added_flags.setdefault(twin, word)
        else:
            result.add(word)
    return result, added_flags


def ensure_must_have_terms(
    words: set[str],
    must_have: Iterable[str] = MUST_HAVE_TERMS,
    reference: Optional[set[str]] = None,
) -> set[str]:
    """Guarantee high-yield clinical terms survive aggressive filtering.

    Any term in ``must_have`` that is neither already present (case-insensitive)
    nor covered by ``reference`` (the base en_US dictionary, lower-cased) is
    re-added to ``words``. This is a safety net so that tightening the source /
    term-type filters can never silently drop an essential clinical word. The
    number of re-added and en_US-covered terms is logged.
    """
    reference = reference or set()
    present = {w.lower() for w in words}
    readded: list[str] = []
    covered: list[str] = []
    for term in must_have:
        low = term.lower()
        if low in present:
            continue
        if low in reference:
            covered.append(term)
            continue
        words.add(term)
        present.add(low)
        readded.append(term)
    if readded:
        logger.warning(
            "Re-added %d must-have term(s) missing after filtering: %s",
            len(readded),
            ", ".join(sorted(readded)),
        )
    if covered:
        logger.info(
            "%d must-have term(s) already covered by the base dictionary",
            len(covered),
        )
    return words


@dataclass
class AffixRule:
    """A single Hunspell PFX/SFX rule line.

    `kind` is `"PFX"` or `"SFX"`; `cross` records whether the class
    permits a prefix/suffix combination; `strip` is the characters removed from
    the stem (`""` for "0"); `add` is the affix appended/prepended; and
    `condition` is the compiled regex used to test applicability.
    """

    kind: str
    flag: str
    cross: bool
    strip: str
    add: str
    condition: re.Pattern


def _parse_affix_lines(lines: Iterable[str]) -> dict[str, list[AffixRule]]:
    """Parse PFX/SFX rules from already-read ``.aff`` lines.

    Shared by :func:`parse_affix_rules` (file on disk) and
    :func:`medical_affix_rules` (the in-memory :data:`AFF_CONTENT`). Returns a
    mapping ``flag -> [AffixRule, ...]``.
    """
    lines = list(lines)
    rules: dict[str, list[AffixRule]] = {}
    for raw in lines:
        line = raw.rstrip("\n").rstrip("\r").strip()
        if not line or (line[:3] not in ("PFX", "SFX")):
            continue
        parts = line.split()
        # Header line: "PFX flag cross count" (4 fields). Rule lines have a
        # strip/add/condition payload (>= 5 fields after the flag).
        if len(parts) < 5:
            continue
        kind, flag, strip, add = parts[0], parts[1], parts[2], parts[3]
        condition = parts[4]
        # Strip continuation flags from the affix ("able/MS" -> "able").
        add = add.split("/", 1)[0]
        strip = "" if strip == "0" else strip
        add = "" if add == "0" else add
        # The cross-product flag lives on the class header, not the rule
        # line, so it is filled in by the second pass below.
        try:
            regex = re.compile(("" if condition == "." else condition) + "$") if kind == "SFX" \
                else re.compile("^" + ("" if condition == "." else condition))
        except re.error:
            continue
        rules.setdefault(flag, []).append(
            AffixRule(kind=kind, flag=flag, cross=False, strip=strip, add=add, condition=regex)
        )
    # Second pass: read cross-product flags from the class headers and apply
    # them to every rule of that flag.
    for raw in lines:
        parts = raw.split()
        if len(parts) == 4 and parts[0] in ("PFX", "SFX") and parts[3].isdigit():
            flag, cross = parts[1], parts[2] == "Y"
            for rule in rules.get(flag, []):
                rule.cross = cross
    return rules


def parse_affix_rules(path: str) -> dict[str, list[AffixRule]]:
    """Parse the PFX/SFX rules of a Hunspell ``.aff`` file.

    Returns a mapping ``flag -> [AffixRule, ...]``. Only the affix-creation
    options (``PFX``/``SFX``) are needed for de-duplication; compounding,
    replacement, and other options are ignored.
    """
    if not path or not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return _parse_affix_lines(handle)


def medical_affix_rules() -> dict[str, list[AffixRule]]:
    """Parse the affix rules of the generated :data:`AFF_CONTENT` (medical.aff).

    Used by :func:`collapse_plurals` so the de-duplication uses exactly the same
    pluralisation rules that ship in ``medical.aff``.
    """
    return _parse_affix_lines(AFF_CONTENT.splitlines())


def _apply_suffix(word: str, rule: AffixRule) -> Optional[str]:
    if not rule.condition.search(word):
        return None
    if rule.strip:
        if not word.endswith(rule.strip):
            return None
        stem = word[: -len(rule.strip)]
    else:
        stem = word
    return stem + rule.add


def _apply_prefix(word: str, rule: AffixRule) -> Optional[str]:
    if not rule.condition.match(word):
        return None
    if rule.strip:
        if not word.startswith(rule.strip):
            return None
        stem = word[len(rule.strip):]
    else:
        stem = word
    return rule.add + stem


def expand_word(word: str, flags: str, rules: dict[str, list[AffixRule]]) -> set[str]:
    """Expand a single dictionary entry into all forms its affix flags allow.

    Generates the bare word, every prefix/suffix form, and prefix+suffix
    cross-products (when both classes permit cross-product). Twofold affix
    stripping is not modelled, which matches the simple en_US ruleset.
    """
    forms: set[str] = {word}
    prefix_rules = [r for f in flags for r in rules.get(f, []) if r.kind == "PFX"]
    suffix_rules = [r for f in flags for r in rules.get(f, []) if r.kind == "SFX"]

    suffixed: list[str] = []
    for rule in suffix_rules:
        new = _apply_suffix(word, rule)
        if new is not None:
            forms.add(new)
            suffixed.append(new)

    for rule in prefix_rules:
        new = _apply_prefix(word, rule)
        if new is None:
            continue
        forms.add(new)
        if rule.cross:
            # Combine this prefix with each cross-product suffix form.
            for suffix_rule in suffix_rules:
                if not suffix_rule.cross:
                    continue
                combined = _apply_prefix(_apply_suffix(word, suffix_rule) or word, rule)
                if combined is not None:
                    forms.add(combined)
    return forms


def load_reference_words_expanded(dic_path: str, aff_path: str) -> set[str]:
    """Load reference words and expand them with the companion `.aff` rules.

    Returns the lower-cased set of every form accepted by `dic_path` +
    `aff_path` (bare roots plus all affixed/derived forms). Falls back to the
    plain head-word loader when no affix rules are available.
    """
    rules = parse_affix_rules(aff_path)
    if not rules:
        return load_reference_words(dic_path)

    reference: set[str] = set()
    if not dic_path or not os.path.exists(dic_path):
        logger.warning("Reference dictionary %s not found; skipping de-duplication", dic_path)
        return reference
    with open(dic_path, "r", encoding="utf-8", errors="replace") as handle:
        first = True
        for raw in handle:
            line = raw.rstrip("\n").rstrip("\r").strip()
            if first:
                first = False
                if line.isdigit():
                    continue
            if not line:
                continue
            head = line.split(None, 1)[0]
            word, _, flags = head.partition("/")
            word = word.strip("-'")
            if not word:
                continue
            for form in expand_word(word, flags, rules):
                form = form.strip("-'")
                if form:
                    reference.add(form.lower())
    return reference


def _twin_removal_preference(word: str) -> tuple:
    """Sort key ordering the candidates a collapse pass may drop, best target first.

    When a generated affix form matches several stored head words that share one
    lower-cased form (``Hb`` + ``S`` -> ``hbs``, and the list holds both ``HbS``
    and ``hbs``), exactly one of them is dropped. This key decides which.

    TIE-BREAK: keep the CAPITALISED form, drop the lower-case twin. Rationale, in
    order of weight:

    1. **The capitalised form is the one UMLS actually supplied; the lower-case
       twin is synthetic.** By the time the collapse passes run,
       :func:`collapse_case_variants` has already reduced each lower-cased group
       to a single form (and would have kept the lower-case one had UMLS supplied
       it), and :func:`add_lowercase_headwords` then *adds* the lower-case twin of
       every capitalised-only head word. So a surviving ``HbS``/``hbs`` pair is
       always "real term + twin we invented", and dropping our own convenience
       entry loses less than dropping the source-vocabulary term.
    2. **Acronyms ending in ``S`` are not plurals.** ``HbS`` (sickle haemoglobin),
       ``IBS``, ``CRPS``, ``TTS``, ``ROS``, ``UTIs`` are being matched as the
       plural of ``Hb``/``IB``/``CRP``/``TT``/``RO``/``UTI`` only because the
       ``SFX S`` rule fires on the trailing letter. Silently deleting the
       acronym - the form a clinician actually types - is the worst possible
       outcome of that misfire, so the misfire must never eat the acronym.
    3. Among capitalised variants the *fewest*-capital one survives (``Hbs`` over
       ``HBS``), matching :func:`collapse_case_variants`, because a Title-case
       entry also accepts its all-caps form whereas the reverse is not true.

    The tuple is a total order (casing class, capital count, then the raw string)
    so the winner is a pure function of the word set and never depends on set
    iteration order.
    """
    return (
        0 if not any(ch.isupper() for ch in word) else 1,
        -sum(1 for ch in word if ch.isupper()),
        word,
    )


def _lower_map(words: Iterable[str]) -> dict[str, str]:
    """Map ``word.lower() -> word`` deterministically; capitalised twin survives.

    WHY THIS EXISTS. The previous implementation built this map with
    ``setdefault`` while iterating a ``set``, commented as "first-seen wins for
    deterministic behaviour". That was false: a ``set`` of strings iterates in
    hash order and string hashing is randomised per process unless
    ``PYTHONHASHSEED`` is pinned. Four generator runs from identical inputs
    produced four different ``medical.dic`` files differing in 3-6 capitalised
    entries (``HbS``, ``UTIs``, ``IBS``, ``CRPS``, ``TTS``, ``ACTUATS``, ``ROS``)
    - a clinical term could vanish from a regenerated dictionary with no test
    failing.

    Sorting before the ``setdefault`` makes the winner deterministic. The value
    stored is the word that will be *removed* if a collapse matches it, so the
    sort puts the preferred removal target first - see
    :func:`_twin_removal_preference`.
    """
    lower_map: dict[str, str] = {}
    for word in sorted(words, key=_twin_removal_preference):
        lower_map.setdefault(word.lower(), word)
    return lower_map


def _collapse_by_suffix(
    words: Iterable[str],
    flag: str,
    rules: Optional[dict[str, list[AffixRule]]] = None,
) -> tuple[set[str], dict[str, str]]:
    """Collapse derived suffix forms onto their base word for one SFX ``flag``.

    Shared by :func:`collapse_plurals` (flag ``S``) and :func:`collapse_genitives`
    (flag ``M``). For every base word, the SFX rules of ``flag`` are applied; if a
    generated form is also stored as its own head word (case-insensitively), the
    derived entry is dropped and the base word is tagged with ``flag`` so Hunspell
    re-expands it. The base word's original casing is preserved.

    Returns ``(remaining_words, flags)`` where ``flags`` maps a kept base word to
    the affix flag string it should be written with.
    """
    if rules is None:
        rules = medical_affix_rules()
    suffix_rules = [r for r in rules.get(flag, []) if r.kind == "SFX"]
    words = set(words)
    if not suffix_rules:
        return words, {}

    # Lower-cased lookup so a generated form can find its stored entry
    # regardless of casing. Where a capitalised acronym and its lower-case twin
    # collide, the acronym is the one kept (see _twin_removal_preference).
    lower_map = _lower_map(words)

    flags: dict[str, str] = {}
    removed: set[str] = set()
    # Process base words in a stable order so output is deterministic.
    for word in sorted(words, key=lambda w: (w.lower(), w)):
        if word in removed:
            continue
        for rule in suffix_rules:
            derived = _apply_suffix(word, rule)
            if not derived or derived.lower() == word.lower():
                continue
            target = lower_map.get(derived.lower())
            if target is None or target == word or target in removed:
                continue
            removed.add(target)
            flags[word] = flag
            break

    result = {word for word in words if word not in removed}
    return result, flags


def collapse_plurals(
    words: Iterable[str],
    rules: Optional[dict[str, list[AffixRule]]] = None,
) -> tuple[set[str], dict[str, str]]:
    """Collapse regular plural duplicates using the ``medical.aff`` SFX S rule.

    ``medical.aff`` ships an ``SFX S`` pluralisation rule but, until now, the
    generator never applied it: regular singular/plural pairs such as
    ``millilitre``/``millilitres`` were both stored as separate head words. This
    function removes the plural form whenever its singular is also present and
    tags the singular with the ``/S`` affix flag, so Hunspell still accepts the
    plural while the ``.dic`` shrinks (mirroring how the base ``en_US`` list
    stores ``root/S`` rather than the explicit plural).

    Matching is case-insensitive: the plural generated from a stored singular is
    looked up against the lower-cased word set, so e.g. ``millimole`` collapses
    ``Millimoles`` too (Hunspell accepts the capitalised form of a lower-case
    root). The singular's original casing is preserved.

    Returns ``(remaining_words, flags)`` where ``flags`` maps a kept singular to
    the affix flag string (``"S"``) it should be written with.
    """
    return _collapse_by_suffix(words, PLURAL_FLAG, rules)


def collapse_genitives(
    words: Iterable[str],
    rules: Optional[dict[str, list[AffixRule]]] = None,
) -> tuple[set[str], dict[str, str]]:
    """Collapse genitive (``'s``) duplicates using the ``medical.aff`` SFX M rule.

    UMLS supplies possessive eponyms both as a base form and as an explicit
    genitive (e.g. ``Towne`` + ``Towne's``, ``Tourette`` + ``Tourette's``). This
    drops the ``'s`` entry whenever its base word is also present and tags the
    base with the ``/M`` affix flag, so Hunspell still accepts the possessive
    while the ``.dic`` shrinks (mirroring how ``en_US`` stores ``root/M`` rather
    than the explicit ``root's``).

    Matching is case-insensitive and the base word's original casing is kept.

    Returns ``(remaining_words, flags)`` where ``flags`` maps a kept base word to
    the affix flag string (``"M"``) it should be written with.
    """
    return _collapse_by_suffix(words, GENITIVE_FLAG, rules)


def collapse_attested_pairs(
    words: Iterable[str],
    classes: Optional[dict[str, list[tuple[str, str]]]] = None,
) -> tuple[set[str], dict[str, str]]:
    """Collapse attested Latin/Greek plural pairs onto their singular.

    Same shape as :func:`collapse_plurals`, but for the irregular classes in
    :data:`LATIN_PLURAL_CLASSES` (``alveolus``/``alveoli``, ``areola``/``areolae``,
    ``acetabulum``/``acetabula``, ``dermatosis``/``dermatoses``,
    ``pneumothorax``/``pneumothoraces``).

    The crucial safety property: a head word is only tagged with a plural flag
    when the *irregular plural is itself present in the source data*. The rules
    therefore never invent a plural - ``diverticulosis`` does not gain a
    ``/G`` flag, because ``diverticuloses`` is not a word UMLS contains. That is
    what keeps the false-accept cost of these rules near zero; a blanket
    ``-is -> -es`` rule instead would have invented ~1,200 non-words.

    Returns ``(remaining_words, flags)`` where ``flags`` maps the kept singular to
    its affix flag string.
    """
    if classes is None:
        classes = LATIN_PLURAL_CLASSES
    words = set(words)
    # Same deterministic lower-cased lookup as _collapse_by_suffix; the previous
    # set-ordered ``setdefault`` made the winner depend on PYTHONHASHSEED.
    lower_map = _lower_map(words)

    flags: dict[str, str] = {}
    removed: set[str] = set()
    for word in sorted(words, key=lambda w: (w.lower(), w)):
        if word in removed:
            continue
        lw = word.lower()
        for flag, rules in classes.items():
            for strip, add in rules:
                if not lw.endswith(strip):
                    continue
                derived = lw[: -len(strip)] + add
                if derived == lw:
                    continue
                target = lower_map.get(derived)
                if target is None or target == word or target in removed:
                    continue
                removed.add(target)
                flags[word] = flags.get(word, "") + flag
                break
    return {word for word in words if word not in removed}, flags


class SourceRestrictionError(ValueError):
    """An included UMLS source is not cleared for a redistributable build."""


def load_source_restriction_levels(meta_dir: str) -> dict[str, str]:
    """Map each current source abbreviation (``RSAB``) to its ``SRL``.

    Read from ``MRSAB.RRF`` in the ``META`` directory, the release's own record
    of each source's restriction level (field 14, ``SRL``; field 4 is ``RSAB``;
    field 22, ``CURVER``, is ``Y`` for the version actually in the release).
    Raises :class:`FileNotFoundError` if the file is absent: without it the
    restriction level cannot be checked, and guessing is exactly what this
    check exists to prevent.
    """
    path = os.path.join(meta_dir, "MRSAB.RRF")
    levels: dict[str, str] = {}
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            parts = raw.rstrip("\r\n").split("|")
            if len(parts) < 22:
                continue
            if parts[21] and parts[21] != "Y":
                continue
            rsab, srl = parts[3], parts[13]
            if rsab:
                levels[rsab] = srl
    return levels


def check_source_restriction_levels(
    included_sab: Iterable[str],
    levels: dict[str, str],
    required: str = PUBLIC_SRL,
) -> None:
    """Refuse a public build that includes any source that is not ``required``.

    Raises :class:`SourceRestrictionError` naming every offending source and its
    level, including sources absent from ``levels`` (an unknown level is not a
    cleared one).
    """
    bad = sorted(
        (sab, levels.get(sab, "unknown"))
        for sab in included_sab
        if levels.get(sab) != required
    )
    if bad:
        listing = ", ".join(f"{sab} (SRL {level})" for sab, level in bad)
        raise SourceRestrictionError(
            f"Source(s) not at UMLS restriction level {required}: {listing}. A "
            "dictionary built from them must not be published. Remove them from "
            "the source list, or pass --allow-restricted-sources for a private "
            "build that will not be redistributed."
        )


# ICD-10-CM tabular XML elements whose text names the condition a code covers:
# the code's own description and its inclusion terms. Notes under ``excludes1``,
# ``excludes2``, ``codeFirst``, ``codeAlso`` and ``useAdditionalCode`` point at
# *other* codes (whose own descriptions are read anyway), and the instructional
# notes are prose about coding, so neither is vocabulary for this code.
_ICD10CM_NOTE_PARENTS = ("inclusionTerm", "includes")

# A parenthesised code reference inside a description: "(J4B)", "(K52.9)",
# "(A00-B99)", "(S00.-)", "(K65-K68, K6A)". These are pointers, not words.
# Most are caught later by the ICD-10 code-shape rule in is_valid_alnum_token,
# but that rule expects digits after the letter and so misses the newer
# categories with a letter in third place (J4B, K6A), which would otherwise be
# shipped as "words". Removing the reference at the source catches every shape.
_ICD10CM_CODE = r"[A-Z][0-9][0-9A-Z](?:\.[0-9A-Z-]{1,4})?-?"
_ICD10CM_CODE_REFERENCE = re.compile(
    r"\(\s*" + _ICD10CM_CODE + r"(?:\s*[-,]\s*" + _ICD10CM_CODE + r")*\s*\)"
)


def _strip_icd10cm_code_references(text: str) -> str:
    return _ICD10CM_CODE_REFERENCE.sub(" ", text).strip()


def iter_icd10cm_descriptions(path: str) -> Iterator[str]:
    """Yield the description strings of a CDC/NCHS ICD-10-CM release file.

    Reads the publisher's own files, never the UMLS copy. Two layouts are
    accepted, chosen by extension:

    * ``.xml`` - the *tabular* file from the "table and index" archive
      (``icd10cm-tabular*.xml``). Yields every ``<desc>`` (chapter, section and
      code descriptions) and every ``<note>`` under ``<inclusionTerm>`` or
      ``<includes>``. This is the fuller source and the one the shipped
      dictionary is built from.
    * ``.txt`` - the *order* file from the "code descriptions" archive
      (``icd10cm-order-YYYY.txt``): fixed-width, long description from column
      78. Code descriptions only, no inclusion terms.
    """
    lower = path.lower()
    if lower.endswith(".xml"):
        import xml.etree.ElementTree as ElementTree

        stack: list[str] = []
        for event, element in ElementTree.iterparse(path, events=("start", "end")):
            if event == "start":
                stack.append(element.tag)
                continue
            stack.pop()
            text = _strip_icd10cm_code_references("".join(element.itertext()))
            if element.tag == "desc" and text:
                yield text
            elif (
                element.tag == "note"
                and text
                and stack
                and stack[-1] in _ICD10CM_NOTE_PARENTS
            ):
                yield text
            if element.tag in ("diag", "section", "chapter"):
                element.clear()
        return
    if lower.endswith(".txt"):
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for raw in handle:
                line = raw.rstrip("\r\n")
                # order number (5) + space + code (7) + space + header flag (1)
                # + space + short description (60) + space + long description.
                if len(line) > 77 and line[:5].isdigit():
                    text = _strip_icd10cm_code_references(line[77:])
                    if text:
                        yield text
        return
    raise ValueError(
        f"Unrecognised ICD-10-CM source {path!r}: expected the CDC/NCHS tabular "
        "XML (icd10cm-tabular*.xml) or order file (icd10cm-order-YYYY.txt)."
    )


def detect_icd10cm_release(path: str) -> str:
    """The fiscal year of an ICD-10-CM release file, or ``"unknown"``.

    Taken from the tabular XML's ``<version>`` element when present, else from a
    four-digit year in the file name.
    """
    if path.lower().endswith(".xml"):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                head = handle.read(4096)
        except OSError:
            head = ""
        match = re.search(r"<version>\s*(\d{4})\s*</version>", head)
        if match:
            return match.group(1)
    match = re.search(r"(20\d{2})", os.path.basename(path))
    return match.group(1) if match else "unknown"


def load_icd10cm_words(path: str) -> set[str]:
    """Dictionary words from a CDC/NCHS ICD-10-CM release file.

    Each description goes through :func:`extract_words` with
    ``from_icd10cm=True``, exactly as the UMLS ``ICD10CM`` rows used to, so the
    same code-shape and token filters apply. Raises :class:`ValueError` if the
    file yields nothing: an empty result means the wrong file was passed, and a
    silent zero would ship a dictionary missing a tenth of its vocabulary.
    """
    words: set[str] = set()
    descriptions = 0
    for text in iter_icd10cm_descriptions(path):
        descriptions += 1
        for word in extract_words(text, from_icd10cm=True):
            words.add(word)
    if not descriptions:
        raise ValueError(f"No ICD-10-CM descriptions found in {path!r}")
    logger.info(
        "ICD-10-CM (CDC/NCHS %s): %d word(s) from %d description(s) in %s",
        detect_icd10cm_release(path),
        len(words),
        descriptions,
        path,
    )
    return words


def load_mesh_words(
    mesh_file: str,
    kinds: Optional[set[str]] = None,
    require_whole_label: bool = True,
) -> set[str]:
    """Curated single-word head words contributed by a MeSH RDF release.

    Thin wrapper over :mod:`mesh_source` (which owns all MeSH parsing - do not
    reimplement it here). Returns tokens that are NOT already covered by the
    caller's word list or the de-duplication reference, so the merge is additive
    and the size effect is directly observable in the log.

    The filter set is the one selected by the MeSH evaluation recorded in the
    generator README ("Quirks" section on MeSH), not the module's looser
    defaults:

    * kinds ``{TopicalDescriptor, SCR_Disease, SCR_Protocol, SCR_Anatomy}`` -
      drops the 611k ``SCR_Chemical`` and 92k ``SCR_Organism`` labels and the
      ``SCR_Population`` ethnic/language proper nouns;
    * tree branches ``B`` and ``Z`` excluded, but only when *every* tree number
      of a term is excluded (``Onchocerciasis`` is Z01+C03 and must survive);
    * ``require_whole_label`` - a token that is itself a complete MeSH label is a
      curated NLM term name; a token only ever seen inside a longer phrase is
      ``ratti``-class Latin epithets, eponym surnames and gene fragments. This
      one lever is the difference between +14.6k real words and +35k of which
      ~20k is junk, i.e. a net regression.

    Licensing: MeSH redistribution requires the phrase "Courtesy of the U.S.
    National Library of Medicine" to appear conspicuously, and a frozen snapshot
    must say so. :func:`provenance_comment` records the release year in the
    ``.dic`` header; ``THIRD_PARTY_NOTICES.md`` carries
    the attribution itself. A build that includes MeSH is NOT equivalent to a
    FREE_SAB-only build.
    """
    import mesh_source as mesh

    if kinds is None:
        kinds = {
            "TopicalDescriptor",
            "SCR_Disease",
            "SCR_Protocol",
            "SCR_Anatomy",
        }
    structure = mesh.scan_mesh(mesh_file)
    stats = mesh.FilterStats(sample_limit=0)
    terms = mesh.extract_terms(
        mesh.iter_terms(mesh_file, structure=structure), kinds=kinds, stats=stats
    )
    out: set[str] = set()
    labels = 0
    for term in terms:
        labels += 1
        tokens = list(mesh.extract_words(term.label))
        # Exactly one surviving token IS the whole-label condition (the same
        # definition mesh_source.analyze uses for its "whole-label" tier): a
        # label like "Aspirin/administration & dosage" yields three tokens and
        # contributes none, so "Aspirin" can only enter via a label that is
        # itself just "Aspirin". Multi-word labels cannot be .dic entries at all.
        if len(tokens) != 1:
            continue
        token = tokens[0]
        if mesh.reject_token(token) is not None:
            continue
        if not require_whole_label:
            out.add(token)
            continue
        out.add(token)
    logger.info(
        "MeSH %s: %d curated single-word candidate(s) from %d kept label(s)",
        mesh.MESH_YEAR,
        len(out),
        labels,
    )
    return out


def provenance_comment(
    entry_count: int,
    umls_location: str = "",
    included_sab: Optional[set[str]] = None,
    generated_utc: Optional[str] = None,
    mesh_year: Optional[int] = None,
    restriction_levels: Optional[dict[str, str]] = None,
    icd10cm_source: Optional[str] = None,
) -> list[str]:
    """Build the ``#``-prefixed provenance header for ``medical.dic``.

    Nothing used to record which UMLS release produced a shipped dictionary, so
    a stale ``medical.dic`` was indistinguishable from a fresh one. The header is
    emitted as full-line ``#`` comments *before* the count line, which
    ``spellbook`` 0.4.2 skips explicitly (``aff/parser.rs`` skips ``#`` lines
    before the count and in the body). Two constraints that follow from that
    parser and MUST be honoured:

    * a comment must occupy its own line - an inline ``word # note`` is stored as
      the literal word ``"word # note"``;
    * any *entry* line starting with ``#`` is silently dropped, so
      :func:`write_dictionary` asserts that no generated word begins with ``#``.

    The count line is only a capacity hint and is never validated against the
    real entry count, so the header does not need to be counted.
    """
    release = detect_umls_release(umls_location) if umls_location else "unknown"
    sabs = ", ".join(sorted(included_sab)) if included_sab else "(all sources)"
    stamp = generated_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        "# medical.dic - generated by src/medical_dictionary_generator/main.py",
        f"# UMLS release: {release}",
        f"# source vocabularies (SAB): {sabs}",
    ]
    if restriction_levels is not None and included_sab:
        levels = ", ".join(
            f"{sab}={restriction_levels.get(sab, 'unknown')}" for sab in sorted(included_sab)
        )
        lines.append(f"# UMLS source restriction levels (SRL, from MRSAB.RRF): {levels}")
    if icd10cm_source:
        lines.append(
            f"# ICD-10-CM: CDC/NCHS FY{detect_icd10cm_release(icd10cm_source)} release "
            f"({os.path.basename(icd10cm_source)}), read directly, not via UMLS"
        )
    if mesh_year:
        # NLM's terms require a frozen snapshot to say it is frozen.
        lines.append(
            f"# MeSH {mesh_year} (does NOT reflect the most current NLM data); "
            f"Courtesy of the U.S. National Library of Medicine"
        )
    lines += [
        f"# generated (UTC): {stamp}",
        f"# entries: {entry_count}",
    ]
    return lines


def detect_umls_release(meta_dir: str) -> str:
    """Best-effort UMLS release identifier for a ``META`` directory.

    Prefers ``MRSAB.RRF`` (field 10 is the release each source was loaded from;
    the modal value across sources is the release of the whole metafile set),
    falls back to a ``YYYY[AB][AB]`` pattern in the path, else ``"unknown"``.
    """
    rsab = os.path.join(meta_dir, "MRSAB.RRF")
    if os.path.exists(rsab):
        counts: Counter[str] = Counter()
        try:
            with open(rsab, "r", encoding="utf-8", errors="replace") as handle:
                for raw in handle:
                    parts = raw.split("|")
                    if len(parts) > 9 and parts[9]:
                        counts[parts[9]] += 1
        except OSError:
            counts.clear()
        if counts:
            return counts.most_common(1)[0][0]
    match = re.search(r"(\d{4}[A-Z][A-Z])", os.path.abspath(meta_dir))
    return match.group(1) if match else "unknown"


def write_dictionary(
    words: Iterable[str],
    output_dir: str = OUTPUT_DIR,
    flags: Optional[dict[str, str]] = None,
    provenance: Optional[Iterable[str]] = None,
) -> tuple[str, str]:
    """Write the `medical.dic` and `medical.aff` files.

    ``flags`` optionally maps a word to the Hunspell affix flag string it should
    carry (e.g. ``{"millilitre": "S"}`` -> ``millilitre/S``), which lets a single
    head word also accept its affixed (e.g. plural) forms.

    ``provenance`` optionally supplies full-line ``#`` comment lines (see
    :func:`provenance_comment`) written before the count line.

    Returns the paths of the written `(dic, aff)` files.
    """
    os.makedirs(output_dir, exist_ok=True)
    flags = flags or {}
    # Case-insensitive, then case-sensitive sort for stable, readable output.
    sorted_words = sorted(set(words), key=lambda w: (w.lower(), w))

    # spellbook silently *drops* any entry line that starts with '#', so a word
    # like that would vanish from the dictionary without any error. Nothing in
    # UMLS starts with '#', but assert rather than trust.
    hashy = [w for w in sorted_words if w.startswith("#")]
    if hashy:
        raise ValueError(
            f"refusing to emit {len(hashy)} word(s) starting with '#', which "
            f"spellbook would silently drop as comments: {hashy[:5]}"
        )

    dic_path = os.path.join(output_dir, "medical.dic")
    aff_path = os.path.join(output_dir, "medical.aff")

    with open(dic_path, "w", encoding="utf-8", newline="\n") as dic:
        for line in provenance or ():
            dic.write(f"{line}\n")
        dic.write(f"{len(sorted_words)}\n")
        for word in sorted_words:
            flag = flags.get(word)
            dic.write(f"{word}/{flag}\n" if flag else f"{word}\n")

    with open(aff_path, "w", encoding="utf-8", newline="\n") as aff:
        aff.write(AFF_CONTENT)

    return dic_path, aff_path


def generate(
    umls_location: str = UMLS_LOCATION,
    mrconso_file: str = MRCONSO_FILE,
    output_dir: str = OUTPUT_DIR,
    limit: Optional[int] = None,
    exclude_dic: Optional[str] = EN_US_DIC,
    exclude_aff: Optional[str] = EN_US_AFF,
    collapse_hyphens: bool = True,
    collapse_case: bool = True,
    dedup_plurals: bool = True,
    dedup_genitives: bool = True,
    ensure_must_have: bool = True,
    included_sab: Optional[set[str]] = None,
    include_licensed: bool = False,
    mrsty_file: Optional[str] = MRSTY_FILE,
    extra_sources: Optional[Iterable[str]] = None,
    allow_missing_reference: bool = False,
    dedup_irregular_plurals: bool = True,
    stamp_provenance: bool = True,
    emit_hyphen_sub_parts: bool = True,
    decapitalise: bool = True,
    mesh_file: Optional[str] = None,
    icd10cm_source: Optional[str] = None,
    allow_restricted_sources: bool = False,
    keep_obsolete_brands: bool = True,
    drop_brand_near_misses: bool = True,
    near_miss_report: Optional[str] = None,
) -> tuple[str, str]:
    """End-to-end generation of the medical Hunspell/MySpell dictionary.

    ``allow_missing_reference`` downgrades a missing ``exclude_dic`` from a
    :class:`ReferenceDictionaryError` to a warning (CLI:
    ``--allow-missing-reference``); it exists for deliberate no-dedup runs and
    must not be the default - a silently missing reference inflated the output by
    ~37% while looking like a normal build. ``stamp_provenance`` writes the
    UMLS release / SAB set / run date / entry count as ``#`` comment lines at the
    top of ``medical.dic``.

    ``icd10cm_source`` is the path of a CDC/NCHS ICD-10-CM release file (see
    :func:`iter_icd10cm_descriptions`); its words are merged with the UMLS-derived
    ones before de-duplication. Unless ``allow_restricted_sources`` (or
    ``include_licensed``) is set, every included UMLS source must be at
    restriction level 0 in the release's ``MRSAB.RRF`` or the build is refused
    (:func:`check_source_restriction_levels`).

    ``included_sab`` selects the source vocabularies to keep; ``None`` uses the
    restriction-level-0 default (:data:`FREE_SAB`). ``include_licensed`` adds
    the restrictively licensed sources (:data:`LICENSED_SAB`, e.g. SNOMED CT and
    MedDRA); the resulting word list is a derivative of licensed content and
    MUST NOT be redistributed. ``extra_sources`` is an optional list of extra
    ``*CONSO.RRF`` file paths to parse in addition to the UMLS ``MRCONSO.RRF``
    (e.g. a standalone RxNorm ``RXNCONSO.RRF``); every source shares the same
    18-column layout.
    """
    sources = [os.path.join(umls_location, mrconso_file)]
    if extra_sources:
        sources.extend(extra_sources)
    for source in sources:
        logger.info("Parsing %s", source)
    DROP_COUNTS.clear()
    if included_sab is None:
        included_sab = set(FREE_SAB)
    if include_licensed and included_sab:
        # Union in the restrictive sources. If included_sab is empty ("all"),
        # every source is already accepted so there is nothing to add.
        included_sab = included_sab | LICENSED_SAB
        logger.warning(
            "Including LICENSED sources (%s); the output is a derivative of "
            "restrictively licensed content and MUST NOT be redistributed.",
            ", ".join(sorted(LICENSED_SAB)),
        )
    logger.info(
        "Including %s source(s): %s",
        len(included_sab) if included_sab else "all",
        ", ".join(sorted(included_sab)) if included_sab else "(all)",
    )
    # Check restriction levels before any streaming, for the same reason as the
    # reference check below: a build that must not ship should fail in seconds.
    restriction_levels: Optional[dict[str, str]] = None
    if include_licensed or allow_restricted_sources or not included_sab:
        logger.warning(
            "Source restriction levels are NOT being enforced; this output is "
            "for private use and MUST NOT be redistributed."
        )
    else:
        restriction_levels = load_source_restriction_levels(umls_location)
        check_source_restriction_levels(included_sab, restriction_levels)
        logger.info(
            "All included UMLS sources are at restriction level %s in MRSAB.RRF",
            PUBLIC_SRL,
        )
    if icd10cm_source and not os.path.exists(icd10cm_source):
        raise FileNotFoundError(f"--icd10cm-source not found: {icd10cm_source}")
    # Validate the de-dup reference *before* spending ~3 minutes streaming
    # MRCONSO, so a wrong path fails immediately instead of silently producing a
    # bloated dictionary.
    exclude_dic, exclude_aff = resolve_reference_dictionary(
        exclude_dic=exclude_dic,
        exclude_aff=exclude_aff,
        allow_missing_reference=allow_missing_reference,
    )
    exclude_cuis: set[str] = set()
    if mrsty_file:
        # Drop taxonomy / organism concepts (species of bacteria, fungi, etc.).
        exclude_cuis = load_excluded_cuis(os.path.join(umls_location, mrsty_file))
        logger.info("Excluding %d organism/taxonomy concepts (via MRSTY)", len(exclude_cuis))
    concepts = chain.from_iterable(iter_concepts(src) for src in sources)
    if limit is not None:
        concepts = islice(concepts, limit)
    obsolete_brand_only: set[str] = set()
    words = build_word_set(
        concepts,
        included_sab=included_sab,
        exclude_cuis=exclude_cuis,
        keep_obsolete_brands=keep_obsolete_brands,
        obsolete_brand_only=obsolete_brand_only,
    )
    if obsolete_brand_only:
        logger.info(
            "%d word(s) come only from obsolete RxNorm brand names",
            len(obsolete_brand_only),
        )
    logger.info("Extracted %d unique words", len(words))
    log_parse_drop_counts()
    if icd10cm_source:
        # Merged BEFORE de-duplication, like every other source, so ordinary
        # English words in the descriptions are removed by the normal pipeline.
        before = len(words)
        icd_words = load_icd10cm_words(icd10cm_source)
        obsolete_brand_only -= icd_words
        words |= icd_words
        logger.info(
            "Merged CDC/NCHS ICD-10-CM vocabulary; %d -> %d words", before, len(words)
        )
    mesh_year: Optional[int] = None
    if mesh_file:
        # MeSH is merged BEFORE de-duplication so ordinary English MeSH labels
        # (there are ~17k of them) are removed again by the normal pipeline and
        # the log shows the true additive contribution.
        import mesh_source as mesh

        before = len(words)
        mesh_words = load_mesh_words(mesh_file)
        obsolete_brand_only -= mesh_words
        words |= mesh_words
        mesh_year = mesh.MESH_YEAR
        logger.info(
            "Merged curated MeSH %s vocabulary; %d -> %d words",
            mesh.MESH_YEAR,
            before,
            len(words),
        )
    words_before_sub_parts = set(words)
    if emit_hyphen_sub_parts:
        # Emit the hyphen-separated parts as standalone entries: the Rust
        # tokenizer never asks about a hyphenated token, so a hyphenated head
        # word is unreachable. Runs BEFORE de-duplication so ordinary English
        # parts are removed again by the normal pipeline.
        before = len(words)
        words = add_hyphen_sub_parts(words)
        logger.info(
            "Emitted hyphen sub-parts as standalone entries; %d -> %d words",
            before,
            len(words),
        )
    # Settle which words exist ONLY because of obsolete brands, now that the
    # hyphen sub-parts are in. Everything a current source supplies, directly or
    # as a sub-part ("Alka" from the current "Alka-Seltzer"), is attested. What
    # is left is the obsolete-only words AND their sub-parts: a sub-part of an
    # obsolete brand is as unvetted as the brand, and is the form the Rust
    # tokenizer actually asks about, so it must be screened too.
    obsolete_brand_only &= words_before_sub_parts
    if obsolete_brand_only:
        current_words = words_before_sub_parts - obsolete_brand_only
        if emit_hyphen_sub_parts:
            current_words = add_hyphen_sub_parts(current_words)
        obsolete_brand_only = words - current_words
    reference: set[str] = set()
    if exclude_dic:
        # Expand the reference dictionary with its affix rules so derived forms
        # (e.g. "unwillingness", "unwinding") are also treated as covered.
        if exclude_aff:
            reference = load_reference_words_expanded(exclude_dic, exclude_aff)
        else:
            reference = load_reference_words(exclude_dic)
        if obsolete_brand_only and drop_brand_near_misses:
            # Screen the obsolete-brand-only words against everything else that
            # will be accepted (the other medical words and all of en_US). Done
            # here because this is the first point both sets exist.
            others = words - obsolete_brand_only
            _, near_misses = drop_near_miss_words(obsolete_brand_only, others | reference)
            words -= set(near_misses)
            if near_miss_report:
                # One "dropped<TAB>collides-with" line per rejected brand, so a
                # maintainer can review them and promote real ones to
                # MUST_HAVE_TERMS.
                with open(near_miss_report, "w", encoding="utf-8", newline="\n") as handle:
                    for word in sorted(near_misses, key=str.lower):
                        handle.write(f"{word}\t{near_misses[word]}\n")
            sample = ", ".join(
                f"{word}~{near_misses[word]}" for word in sorted(near_misses)[:12]
            )
            logger.info(
                "Dropped %d of %d obsolete brand name(s) that are one edit from an "
                "accepted word (e.g. %s); %d kept",
                len(near_misses),
                len(obsolete_brand_only),
                sample,
                len(obsolete_brand_only) - len(near_misses),
            )
        if reference:
            before = len(words)
            words = remove_reference_words(words, reference)
            logger.info(
                "Removed %d words already present in %s; %d remain",
                before - len(words),
                exclude_dic,
                len(words),
            )
    if collapse_case:
        # Collapse case-only duplicates ("Cytokine"/"CYTOKINE"/"cytokine").
        # Hunspell accepts capitalised forms of a lower-case root, so only the
        # lower-case form needs storing; genuinely capitalised-only names
        # (brands/eponyms) are preserved.
        before = len(words)
        words = collapse_case_variants(words)
        logger.info(
            "Collapsed %d case-variant duplicates; %d remain",
            before - len(words),
            len(words),
        )
    if collapse_hyphens:
        # Drop repetitive hyphenated compounds (e.g. "cytokine-induced") whose
        # parts are each independently coverable, relying on the affix file's
        # BREAK rules to still accept them in prose.
        before = len(words)
        words = collapse_hyphenated_words(words, reference)
        logger.info(
            "Collapsed %d redundant hyphenated words; %d remain",
            before - len(words),
            len(words),
        )
    if ensure_must_have:
        # Safety net: re-add any essential clinical term that aggressive
        # filtering may have removed (unless already covered by en_US).
        before = len(words)
        words = ensure_must_have_terms(words, reference=reference)
        if len(words) != before:
            logger.info("Final word count after must-have re-add: %d", len(words))
    case_twins: dict[str, str] = {}
    if decapitalise:
        # Make capitalised head words accept their lower-cased input, which
        # spellbook does not do for a capitalised head word. Runs AFTER the
        # case-variant collapse (so it only sees genuinely capitalised-only
        # names) and BEFORE the affix collapses (so an added lower-case twin
        # picks up its /S and /M flags from the normal passes rather than
        # needing flags carried across).
        before = len(words)
        words, case_twins = add_lowercase_headwords(words)
        logger.info(
            "De-capitalised capitalised-only head words so lower-case input "
            "matches; %d -> %d words",
            before,
            len(words),
        )
    head_flags: dict[str, str] = {}
    if dedup_plurals:
        # Apply the medical.aff "SFX S" rule: drop a stored plural when its
        # singular is also present and tag the singular with "/S" so Hunspell
        # still accepts the plural (e.g. "millilitre/S" replaces the pair
        # "millilitre" + "millilitres").
        before = len(words)
        words, plural_flags = collapse_plurals(words)
        for word, flag in plural_flags.items():
            head_flags[word] = head_flags.get(word, "") + flag
        logger.info(
            "Collapsed %d plural duplicates onto singular/S forms; %d remain",
            before - len(words),
            len(words),
        )
    if dedup_genitives:
        # Apply the medical.aff "SFX M" rule: drop a stored genitive when its
        # base word is also present and tag the base with "/M" so Hunspell still
        # accepts the possessive (e.g. "Towne/M" replaces "Towne" + "Towne's").
        before = len(words)
        words, genitive_flags = collapse_genitives(words)
        for word, flag in genitive_flags.items():
            head_flags[word] = head_flags.get(word, "") + flag
        logger.info(
            "Collapsed %d genitive ('s) duplicates onto base/M forms; %d remain",
            before - len(words),
            len(words),
        )
    if dedup_irregular_plurals:
        # Apply the medical.aff Latin/Greek plural classes (I/E/U/G/X), but only
        # to pairs UMLS itself contains - see collapse_attested_pairs.
        before = len(words)
        words, latin_flags = collapse_attested_pairs(words)
        for word, flag in latin_flags.items():
            head_flags[word] = head_flags.get(word, "") + flag
        logger.info(
            "Collapsed %d irregular (Latin/Greek) plural duplicates; %d remain",
            before - len(words),
            len(words),
        )
    if case_twins:
        # An added lower-case twin of an ALL/Pascal head word (npo <- NPO) must
        # carry the affix flags its source ended up with, or "npos" would be
        # rejected while "NPOs" is accepted. The flag passes above key by word,
        # so they never see the twin.
        for twin, source in case_twins.items():
            if source in head_flags and twin not in head_flags:
                head_flags[twin] = head_flags[source]

    provenance = None
    if stamp_provenance:
        provenance = provenance_comment(
            entry_count=len(words),
            umls_location=umls_location,
            included_sab=included_sab,
            mesh_year=mesh_year,
            restriction_levels=restriction_levels,
            icd10cm_source=icd10cm_source,
        )
    dic_path, aff_path = write_dictionary(
        words, output_dir=output_dir, flags=head_flags, provenance=provenance
    )
    logger.info("Wrote %s and %s", dic_path, aff_path)
    return dic_path, aff_path


def _parse_included_sab(value: Optional[str]) -> Optional[set[str]]:
    """Turn the --include-sab CLI value into a set for :func:`generate`.

    ``None`` -> use the default :data:`INCLUDED_SAB`; ``"all"`` (any case) ->
    empty set (accept every source); otherwise a comma-separated list of source
    abbreviations.
    """
    if value is None:
        return None
    value = value.strip()
    if not value or value.lower() == "all":
        return set()
    return {part.strip() for part in value.split(",") if part.strip()}


def _parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate medical.aff / medical.dic from UMLS MRCONSO.RRF")
    parser.add_argument("--umls-location", default=UMLS_LOCATION, help="Directory containing MRCONSO.RRF")
    parser.add_argument("--mrconso-file", default=MRCONSO_FILE, help="MRCONSO file name")
    parser.add_argument("--output-dir", default=OUTPUT_DIR, help="Directory to write the dictionary files into")
    parser.add_argument("--limit", type=int, default=None, help="Only read the first N records (useful for testing)")
    parser.add_argument(
        "--exclude-dic",
        default=EN_US_DIC,
        help="Hunspell .dic whose words are removed from the output (default: en_US.dic). Pass an empty string to disable.",
    )
    parser.add_argument(
        "--exclude-aff",
        default=EN_US_AFF,
        help="Companion .aff for --exclude-dic; its affix rules are expanded so derived forms are also removed (default: en_US.aff). Pass an empty string to match only bare head words.",
    )
    parser.add_argument(
        "--keep-hyphenated",
        dest="collapse_hyphens",
        action="store_false",
        help="Keep redundant hyphenated compounds whose parts are each independently coverable (by default they are collapsed and accepted via the affix BREAK rules).",
    )
    parser.add_argument(
        "--keep-case-variants",
        dest="collapse_case",
        action="store_false",
        help="Keep case-only duplicates (e.g. Cytokine/CYTOKINE/cytokine) instead of collapsing them onto the lower-case root.",
    )
    parser.add_argument(
        "--keep-plurals",
        dest="dedup_plurals",
        action="store_false",
        help="Keep explicit plural entries instead of collapsing them onto a singular '/S' head word (e.g. keep both 'millilitre' and 'millilitres' rather than 'millilitre/S').",
    )
    parser.add_argument(
        "--keep-genitives",
        dest="dedup_genitives",
        action="store_false",
        help="Keep explicit genitive entries instead of collapsing them onto a base '/M' head word (e.g. keep both 'Towne' and \"Towne's\" rather than 'Towne/M').",
    )
    parser.add_argument(
        "--no-must-have",
        dest="ensure_must_have",
        action="store_false",
        help="Do not re-add the curated must-have clinical terms after filtering.",
    )
    parser.add_argument(
        "--allow-missing-reference",
        dest="allow_missing_reference",
        action="store_true",
        help=(
            "Build WITHOUT de-duplication even if --exclude-dic points at a "
            "missing file. By default a missing reference is a hard error, "
            "because a silent no-op inflated the dictionary by ~37%% while "
            "looking like a normal run. Use this deliberately, never by "
            "accident."
        ),
    )
    parser.add_argument(
        "--keep-irregular-plurals",
        dest="dedup_irregular_plurals",
        action="store_false",
        help=(
            "Keep explicit Latin/Greek plural entries instead of collapsing "
            "attested pairs onto a flagged singular (e.g. keep both 'alveolus' "
            "and 'alveoli' rather than 'alveolus/I')."
        ),
    )
    parser.add_argument(
        "--keep-hyphen-subparts",
        dest="emit_hyphen_sub_parts",
        action="store_false",
        help=(
            "Do not emit the hyphen-separated parts of a compound as their own "
            "entries. On by default because the Rust tokenizer splits on '-', so "
            "a hyphenated head word can never be matched from prose."
        ),
    )
    parser.add_argument(
        "--keep-capitalisation",
        dest="decapitalise",
        action="store_false",
        help=(
            "Do not de-capitalise capitalised-only head words. On by default "
            "because spellbook does NOT accept a lower-case input for a "
            "capitalised head word (Eclampsia checks true, eclampsia false), and "
            "the runtime alternative check_lower_as_title(true) costs 1.4x per "
            "check. Off, the dictionary keeps UMLS's sentence casing verbatim."
        ),
    )
    parser.add_argument(
        "--no-provenance-stamp",
        dest="stamp_provenance",
        action="store_false",
        help=(
            "Do not write the '#'-comment provenance header (UMLS release, SAB "
            "set, run date, entry count) at the top of medical.dic."
        ),
    )
    parser.add_argument(
        "--mesh-file",
        default=None,
        help=(
            "Path to a MeSH RDF N-Triples release (mesh2026.nt.gz, gzipped or "
            "plain) to merge as an additional curated source. OFF by default: "
            "MeSH carries its own NLM redistribution obligations (attribution + "
            "a frozen-snapshot disclosure) and adds ~14.6k head words. Use the "
            "YEAR-SPECIFIC URL - the year-agnostic path is stale. See "
            "mesh_source.py and the MeSH section of the generator README."
        ),
    )
    parser.add_argument(
        "--mrsty-file",
        default=MRSTY_FILE,
        help=(
            "Semantic-type file used to drop taxonomy/organism concepts "
            "(species of bacteria, fungi, ...). Default: MRSTY.RRF. Pass an "
            "empty string to disable the organism filter."
        ),
    )
    parser.add_argument(
        "--include-sab",
        default=None,
        help=(
            "Comma-separated source vocabularies (SAB) to keep (default: the "
            "restriction-level-0 FREE_SAB set: "
            + ", ".join(sorted(FREE_SAB))
            + "). Pass 'all' to accept every source. NOTE: many other sources "
            "carry restrictive licenses; only publish output built from freely "
            "redistributable sources."
        ),
    )
    parser.add_argument(
        "--include-licensed",
        dest="include_licensed",
        action="store_true",
        help=(
            "Also include the restrictively licensed sources ("
            + ", ".join(sorted(LICENSED_SAB))
            + "). Requires the appropriate SNOMED CT Affiliate / MedDRA "
            "licenses. The resulting dictionary is a derivative of licensed "
            "content and MUST NOT be redistributed (personal / authorized use "
            "only)."
        ),
    )
    parser.add_argument(
        "--rxnorm-location",
        default=None,
        help=(
            "Optional directory containing a standalone RxNorm release "
            "(RXNCONSO.RRF). When given, its concepts are parsed in addition "
            "to the UMLS MRCONSO.RRF. Only its SAB=RXNORM rows are kept by the "
            "default source list."
        ),
    )
    parser.add_argument(
        "--rxnorm-file",
        default="RXNCONSO.RRF",
        help="RxNorm concept file name inside --rxnorm-location (default: RXNCONSO.RRF).",
    )
    parser.add_argument(
        "--icd10cm-source",
        default=None,
        help=(
            "Path to a CDC/NCHS ICD-10-CM release file: the tabular XML "
            "(icd10cm-tabular*.xml, descriptions plus inclusion terms; "
            "recommended) or the order file (icd10cm-order-YYYY.txt, code "
            "descriptions only). Its words are merged into the dictionary. "
            "This is the ONLY way ICD-10-CM vocabulary enters a public build: "
            "the UMLS copy (SAB ICD10CM) is restriction category 4 (US) / 3 "
            "(non-US) and is refused. Download from "
            "https://www.cdc.gov/nchs/icd/icd-10-cm/files.html"
        ),
    )
    parser.add_argument(
        "--no-obsolete-brands",
        dest="keep_obsolete_brands",
        action="store_false",
        help=(
            "Drop RxNorm brand names that RxNorm marks obsolete (products no "
            "longer marketed). They are kept by default because clinicians keep "
            "writing them."
        ),
    )
    parser.add_argument(
        "--keep-brand-near-misses",
        dest="drop_brand_near_misses",
        action="store_false",
        help=(
            "Keep obsolete brand names even when they are one edit from an "
            "accepted word. By default those are dropped, because accepting "
            "them hides one-keystroke misspellings of the nearby word."
        ),
    )
    parser.add_argument(
        "--near-miss-report",
        default=None,
        help=(
            "Write the obsolete brand names dropped as near-misses, with the "
            "word each collides with, to this file (tab-separated) for review."
        ),
    )
    parser.add_argument(
        "--allow-restricted-sources",
        action="store_true",
        help=(
            "Skip the check that every included UMLS source is at restriction "
            "level 0 in MRSAB.RRF. For private builds only: the output MUST NOT "
            "be redistributed."
        ),
    )
    args = parser.parse_args(argv)
    return args


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = _parse_args()
    extra_sources: list[str] = []
    if args.rxnorm_location:
        extra_sources.append(os.path.join(args.rxnorm_location, args.rxnorm_file))
    generate(
        umls_location=args.umls_location,
        mrconso_file=args.mrconso_file,
        output_dir=args.output_dir,
        limit=args.limit,
        exclude_dic=args.exclude_dic or None,
        exclude_aff=args.exclude_aff or None,
        collapse_hyphens=args.collapse_hyphens,
        collapse_case=args.collapse_case,
        dedup_plurals=args.dedup_plurals,
        dedup_genitives=args.dedup_genitives,
        ensure_must_have=args.ensure_must_have,
        included_sab=_parse_included_sab(args.include_sab),
        include_licensed=args.include_licensed,
        mrsty_file=args.mrsty_file or None,
        extra_sources=extra_sources or None,
        allow_missing_reference=args.allow_missing_reference,
        dedup_irregular_plurals=args.dedup_irregular_plurals,
        stamp_provenance=args.stamp_provenance,
        emit_hyphen_sub_parts=args.emit_hyphen_sub_parts,
        decapitalise=args.decapitalise,
        mesh_file=args.mesh_file or None,
        icd10cm_source=args.icd10cm_source or None,
        allow_restricted_sources=args.allow_restricted_sources,
        keep_obsolete_brands=args.keep_obsolete_brands,
        drop_brand_near_misses=args.drop_brand_near_misses,
        near_miss_report=args.near_miss_report or None,
    )
