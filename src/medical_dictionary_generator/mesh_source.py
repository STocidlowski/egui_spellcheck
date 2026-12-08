"""
MeSH (Medical Subject Headings) source module - "mesh_source"

Extracts dictionary words from the NLM MeSH RDF release so that they can be fed
into the same pipeline as UMLS ``MRCONSO.RRF`` records (see ``main.py``).

Why a separate module
---------------------
MeSH is not read from the UMLS Metathesaurus here. UMLS ships MeSH as SAB
``MSH``, but that copy is one year behind, drops the MeSH-specific structure
(term lexical tags, Supplementary Concept Record kinds), and requires the full
UMLS licence agreement. The native MeSH RDF is free to redistribute under the
NLM terms (attribution only), so we parse it directly.

Format notes
------------
The legacy *ASCII* MeSH files (``descYYYY.gz`` / ``d2026.xml`` under
``/projects/mesh/YYYY/ASCII``) were **discontinued in January 2026**. Only the
RDF/XML and RDF/N-Triples serialisations are published now. The working
download is::

    https://nlmpubs.nlm.nih.gov/projects/mesh/rdf/<YEAR>/mesh<YEAR>.nt.gz

This module parses the **N-Triples** serialisation (``mesh2026.nt.gz``): one
``<subject> <predicate> <object> .`` triple per line, UTF-8, gzip-compressed.
N-Triples is line-oriented, so it can be streamed with a plain ``gzip`` reader
and no XML/RDF library - which matters because this project deliberately has
**zero third-party dependencies**.

The file is grouped by subject (all triples of one subject are consecutive),
but this module does *not* rely on that: it makes two streaming passes.

* pass 1 - structure: descriptor kind (TopicalDescriptor / SCR_Chemical / ...),
  each descriptor's preferred concept, and each concept's terms.
* pass 2 - terms: every ``mesh:Term`` block, joined to its owning descriptor.

Licensing (NLM Terms and Conditions, https://www.nlm.nih.gov/databases/download/terms_and_conditions.html)
----------------------------------------------------------------------------------------------------------
* No fee, redistribution permitted.
* Must acknowledge the source with the exact phrase "Courtesy of the U.S.
  National Library of Medicine" in a clear and conspicuous manner.
* Must not indicate or imply that NLM endorses the product.
* When redistributing a static snapshot, must make known in a clear and
  conspicuous manner that the product does not reflect the most current/accurate
  data available from NLM.

Usage
-----
::

    python3 mesh_source.py --help
    python3 mesh_source.py terms --mesh-file mesh2026.nt.gz --limit 20
    python3 mesh_source.py words  --mesh-file mesh2026.nt.gz > mesh_words.txt
    python3 mesh_source.py analyze --mesh-file mesh2026.nt.gz
    python3 mesh_source.py filters --mesh-file mesh2026.nt.gz
"""

import argparse
import gzip
import json
import logging
import os
import random
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, Iterator, Optional

logger = logging.getLogger("medical_spellcheck.mesh")

# ---------------------------------------------------------------------------
# Defaults / constants
# ---------------------------------------------------------------------------

#: Default location of the MeSH RDF N-Triples release (gzip). Override with
#: ``--mesh-file``.
MESH_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "mesh2026.nt.gz"
)

#: The MeSH release year this module was written against, and the URL the file
#: was obtained from. Recorded here so a generated dictionary can be traced back
#: to the exact source release.
MESH_YEAR = 2026
MESH_SOURCE_URL = "https://nlmpubs.nlm.nih.gov/projects/mesh/rdf/2026/mesh2026.nt.gz"

#: Source-vocabulary abbreviation this module stands in for. In UMLS, MeSH is
#: SAB ``MSH``; ``main.py`` keeps ``MSH`` out of ``FREE_SAB``, so a MeSH-derived
#: word list is merged in alongside the ``FREE_SAB`` output rather than parsed
#: as an MRCONSO source.
MESH_SAB = "MSH"

#: Required NLM attribution phrase (see module docstring).
NLM_ATTRIBUTION = "Courtesy of the U.S. National Library of Medicine"

MESH_NS = "http://id.nlm.nih.gov/mesh/2026/"
MESH_VOCAB = "http://id.nlm.nih.gov/mesh/vocab#"
# NOTE the slashes in the RDF namespace: it is the standard
# "http://www.w3.org/1999/02/22-rdf-syntax-ns#" (the date 1999/02/22 written with slashes, not dashes). Getting this wrong silently matches nothing.
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"

#: MeSH record kinds (``rdf:type`` of a descriptor). ``SCR_*`` are Supplementary
#: Concept Records - substances/organisms auto-created from the literature, not
#: curated MeSH descriptors.
MESH_KINDS = frozenset(
    {
        "TopicalDescriptor",
        "GeographicalDescriptor",
        "PublicationType",
        "Qualifier",
        "CheckTag",
        "SCR_Chemical",
        "SCR_Organism",
        "SCR_Disease",
        "SCR_Population",
        "SCR_Protocol",
        "SCR_Anatomy",
    }
)

#: Descriptor kinds kept by default. ``SCR_Chemical`` / ``SCR_Organism`` are the
#: two huge auto-generated populations (research reagents and species/strain
#: names) that a clinician never dictates - the MeSH equivalent of the NCBI
#: Taxonomy that ``main.py`` drops via ``ORGANISM_TUIS``, and of the MeSH
#: Supplementary Concept Record term types it drops via ``EXCLUDED_TTY``
#: (``NM``/``CE``/``PCE``). ``GeographicalDescriptor`` and ``PublicationType``
#: are place and journal names, i.e. proper nouns a spellchecker must not
#: blanket-accept.
DEFAULT_KINDS = frozenset(
    {
        "TopicalDescriptor",
        "SCR_Disease",
        "SCR_Population",
        "SCR_Protocol",
        "SCR_Anatomy",
    }
)

#: MeSH ``lexicalTag`` values. NLM's own classification of each term string:
#: ``NON`` normal text, ``ABB`` abbreviation, ``ACR`` acronym, ``LAB`` laboratory
#: code name, ``TRD`` trade name, ``ABX`` antibody name, ``EPO`` eponym,
#: ``NAM`` name of a non-MeSH concept (geographic etc.), ``HIST`` historical
#: (obsolete racial/ethnic terms).
LEXICAL_TAGS = frozenset(
    {"NON", "ABB", "ACR", "LAB", "TRD", "ABX", "EPO", "NAM", "HIST"}
)

#: Lexical tags rejected by default. ``ABB``/``ACR``/``LAB`` are exactly the
#: "abbreviations-only" and machine-code classes the project already drops for
#: UMLS (``EXCLUDED_TTY``: ``AB``, ``ACR``, ``MTH_ACR``, ...). ``TRD`` brand
#: names are already covered by RxNorm, which the generator already ships.
#: ``NAM``/``HIST`` are geographic and obsolete demographic proper nouns.
#: ``EPO`` (eponyms such as "Parkinson disease") is *kept* by default: the
#: eponymous surnames are exactly the medical proper nouns a dictation spell-
#: checker is most likely to be asked about.
DEFAULT_EXCLUDED_LEXICAL_TAGS = frozenset({"ABB", "ACR", "LAB", "TRD", "NAM", "HIST"})

#: MeSH tree-number branches dropped by default. A tree number such as
#: ``C01.523.050`` begins with the top-level MeSH branch letter, which is MeSH's
#: own top-level taxonomy and therefore the closest analogue of the UMLS semantic
#: types ``main.py`` filters on (``ORGANISM_TUIS``).
#:
#: ``B`` (Organisms) is the botanical/zoological branch. MeSH indexes the
#: literature of every organism, so it holds thousands of genus names
#: (``Acidiphilium``, ``Polyangium``, ``Schefflera``) and, worse, the *second*
#: word of every binomial (``ratti``, ``hormaechei``, ``desulfuricans``,
#: ``glaucescens``). Those Latin epithets are not clinical vocabulary and a
#: dictation spellchecker should never accept them. Measured on MeSH 2026: the
#: ``B`` branch contributes 21,674 otherwise-kept labels and 8,398 candidate
#: tokens, and is the single largest junk source after the SCR classes.
#:
#: ``Z`` (Geographic Locations) is place names - proper nouns, the same class
#: already dropped via ``kind:GeographicalDescriptor`` and ``lexicalTag:NAM``.
#:
#: ``A`` (Anatomy) is deliberately **kept**: it yields real clinical vocabulary
#: (``Ectoderms``, ``Hyphas``) and only 1,921 candidate tokens, of which the
#: curated whole-label subset is small and clean.
DEFAULT_EXCLUDED_TREE_BRANCHES = frozenset({"B", "Z"})

#: Labels matching these patterns are rejected wholesale, before tokenisation.
#: Following ``main.py``'s stated philosophy, noise is removed at the *record*
#: level rather than by pattern-matching every generated token.
REJECTED_LABEL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Chemical nomenclature / registry strings: "(131)I-...", "N-[(2,6-..."
    ("chemical_nomenclature", re.compile(r"[()\[\]{}<>]|(?<![A-Za-z])\d+[-/]")),
    # Gene/protein nomenclature with an organism qualifier:
    # "calcium binding protein, human", "Phip protein, mouse".
    ("organism_qualified_protein", re.compile(r"\bprotein,", re.IGNORECASE)),
    # Journal / conference / report titles - bibliographic, not vocabulary.
    (
        "publication_title",
        re.compile(
            r"conference|congress|symposium|proceedings|workshop|meeting of|"
            r"\bjournal\b|\bnewsletter\b|\bannual report\b",
            re.IGNORECASE,
        ),
    ),
    # Explicit non-English / diacritic-bearing strings.
    ("non_ascii", re.compile(r"[^\x00-\x7F]")),
)

#: A token longer than this is a systematic chemical / IUPAC string, not a word.
MAX_TOKEN_LENGTH = 45

#: A label longer than this is a machine-formatted string, not a term.
MAX_LABEL_LENGTH = 80

# ---------------------------------------------------------------------------
# Tokenisation - mirrors main.py exactly
# ---------------------------------------------------------------------------

# A "word" we are willing to add to the dictionary: a run of letters that may
# contain internal hyphens or apostrophes (e.g. "well-being", "Crohn's").
# Identical to main.WORD_RE.
WORD_RE = re.compile(r"^[A-Za-z]+(?:[-'][A-Za-z]+)*$")

# Amino acid / nucleotide sequence tokens: two or more single letters joined by
# hyphens, e.g. "A-T", "A-T-G-G". Identical to main.SEQUENCE_RE.
SEQUENCE_RE = re.compile(r"^[A-Za-z](?:-[A-Za-z])+$")

# Three-letter amino acid codes. Identical to main.AMINO_ACID_CODES.
AMINO_ACID_CODES = {
    "ala", "arg", "asn", "asp", "cys", "gln", "glu", "gly", "his", "ile",
    "leu", "lys", "met", "phe", "pro", "ser", "thr", "trp", "tyr", "val",
    "sec", "pyl", "asx", "glx", "xaa", "xle",
    "orn", "hyp", "nle", "nva", "abu", "aib", "cit", "sar", "dab", "dap",
    "hci", "hse", "hyl", "pen", "cha", "nal", "gla", "aad",
}

# Spelled-out amino acid acyl residue names. Identical to main.AMINO_ACID_ACYL.
AMINO_ACID_ACYL = {
    "glycyl", "alanyl", "valyl", "leucyl", "isoleucyl", "prolyl",
    "phenylalanyl", "tryptophyl", "tryptophanyl", "methionyl", "seryl",
    "threonyl", "cysteinyl", "cystyl", "tyrosyl", "asparaginyl", "glutaminyl",
    "aspartyl", "aspartoyl", "glutamyl", "glutaryl", "lysyl", "arginyl",
    "histidyl",
    "ornithyl", "citrullyl", "hydroxyprolyl", "hydroxylysyl", "selenocysteinyl",
    "pyroglutamyl", "sarcosyl", "norleucyl", "norvalyl", "homoseryl",
    "homocysteinyl", "alloisoleucyl", "pipecolyl", "betaalanyl",
}

# Full amino acid names. Identical to main.AMINO_ACID_NAMES.
AMINO_ACID_NAMES = {
    "glycine", "alanine", "valine", "leucine", "isoleucine", "proline",
    "phenylalanine", "tryptophan", "methionine", "serine", "threonine",
    "cysteine", "cystine", "tyrosine", "asparagine", "glutamine",
    "aspartate", "aspartic", "glutamate", "glutamic", "lysine", "arginine",
    "histidine", "ornithine", "citrulline", "selenocysteine",
    "hydroxyproline", "homoserine", "homocysteine", "norleucine", "norvaline",
}


def is_amino_acid_sequence(token: str) -> bool:
    """Return ``True`` for hyphen-joined peptide sequences (e.g. ``Val-Leu``).

    Identical to ``main.is_amino_acid_sequence``.
    """
    parts = token.split("-")
    if len(parts) < 2:
        return False
    aa = sum(1 for part in parts if part.lower() in AMINO_ACID_CODES)
    return aa >= 2 and aa * 2 >= len(parts)


def is_peptide_name(token: str) -> bool:
    """Return ``True`` for spelled-out peptide / acyl chemical names.

    Identical to ``main.is_peptide_name``.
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


def _fallback_extract_words(text: str) -> Iterator[str]:
    """Tokeniser used only when ``main`` cannot be imported.

    Mirrors ``main.extract_words``'s alphabetic behaviour (digits act as word
    separators). It is a fallback, not a second implementation to keep in sync -
    :func:`extract_words` prefers the real one.
    """
    for token in re.split(r"[^A-Za-z'\-]+", text):
        token = token.strip("-'")
        if len(token) < 2:
            continue
        if SEQUENCE_RE.match(token):
            continue
        if is_amino_acid_sequence(token):
            continue
        if is_peptide_name(token):
            continue
        if WORD_RE.match(token):
            yield token


def extract_words(text: str) -> Iterator[str]:
    """Split a MeSH term string into individual dictionary words.

    Delegates to ``main.extract_words`` so a MeSH-derived word list is
    tokenised *identically* to the UMLS-derived one by construction, not by
    duplicated code. ``main.py`` owns the tokenisation policy (including its
    alphanumeric-token rules) and is evolving; copying it here would silently
    drift. Falls back to :func:`_fallback_extract_words` when ``main`` is not
    importable, so this module stays usable standalone.
    """
    try:
        from main import extract_words as _main_extract_words
    except ImportError:
        yield from _fallback_extract_words(text)
        return
    yield from _main_extract_words(text)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class MeshTerm:
    """One MeSH term string, joined to the descriptor that owns it.

    Mirrors the role of ``models.MetathesaurusConcept``: a flat record with the
    fields the filters need, produced by a streaming parser.
    """

    identifier: str
    """MeSH term identifier, e.g. ``T070739`` (the ``T...`` part of the URI)."""

    label: str
    """The term string (``mesh:prefLabel`` or ``mesh:altLabel``)."""

    is_preferred: bool
    """``True`` for the descriptor/concept's preferred term (``prefLabel``)."""

    lexical_tag: str
    """MeSH ``lexicalTag``: NON / ABB / ACR / LAB / TRD / ABX / EPO / NAM / HIST."""

    concept_id: str = ""
    """Owning concept identifier (``M...``), empty when the term is orphaned."""

    descriptor_id: str = ""
    """Owning descriptor identifier (``D...`` or ``C...``), empty when unknown."""

    kind: str = ""
    """RDF type of the owning descriptor, e.g. ``TopicalDescriptor``."""

    tree_numbers: tuple[str, ...] = ()
    """``mesh:treeNumber`` values of the owning descriptor, e.g.
    ``("C01.523.050",)``. The first character is the top-level MeSH branch
    (A anatomy, B organisms, C diseases, D chemicals/drugs, ...), which is the
    MeSH equivalent of the UMLS semantic types ``main.py`` filters on."""

    is_concept_preferred: bool = False
    """Whether this term is its concept's ``mesh:preferredTerm`` - the strongest
    signal that the string is the name NLM would actually use."""

    thesaurus_ids: tuple[str, ...] = ()

    thesaurus_ids: tuple[str, ...] = ()
    """``mesh:thesaurusID`` provenance strings, e.g. ``("NLM (1991)",)``."""

    @property
    def is_scr(self) -> bool:
        """Whether the owning descriptor is a Supplementary Concept Record."""
        return self.kind.startswith("SCR_")

    @property
    def tree_branches(self) -> frozenset[str]:
        """Distinct top-level MeSH branch letters of the owning descriptor.

        Empty when the descriptor has no tree number - which is normal for
        Supplementary Concept Records - so an empty result must never be
        treated as matching an excluded branch.
        """
        return frozenset(tn[0] for tn in self.tree_numbers if tn)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _open(path: str):
    """Open a MeSH release file, transparently handling ``.gz``."""
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "r", encoding="utf-8", errors="replace")


def _split_triple(line: str) -> Optional[tuple[str, str, str]]:
    """Split one N-Triples line into ``(subject, predicate, object)``.

    Returns ``None`` for blank or malformed lines. The object is returned
    verbatim (still URI-bracketed or quote-bracketed); callers only ever compare
    it against a known prefix, so full N-Triples unescaping is unnecessary.
    """
    if not line.startswith("<"):
        return None
    end = line.find("> ")
    if end < 0:
        return None
    subject = line[1:end]
    rest = line[end + 2 :]
    end = rest.find("> ")
    if end < 0:
        return None
    # rest starts with "<", so slice from index 1 to drop it. The object is
    # everything after the predicate, minus the N-Triples sentence terminator.
    object_ = rest[end + 2 :].strip()
    if object_.endswith(" ."):
        object_ = object_[:-2]
    return subject, rest[1:end], object_


def _literal_value(object_: str) -> str:
    """Extract the text of an N-Triples literal (``"text"@en`` / ``"text"^^<...>``)."""
    if not object_.startswith('"'):
        return ""
    end = object_.rfind('"')
    if end <= 0:
        return ""
    return object_[1:end]


def _uri_local(object_: str) -> str:
    """Extract the local name of an N-Triples URI object (``<...#Term>`` -> ``Term``)."""
    if not object_.startswith("<"):
        return ""
    end = object_.find(">")
    if end < 0:
        return ""
    value = object_[1:end]
    return value.rsplit("#", 1)[-1] if "#" in value else value


#: A MeSH descriptor id: ``D`` + digits (curated descriptors, qualifiers,
#: publication types) or ``C`` + digits (Supplementary Concept Records).
#: ``D001665Q000031`` style ids are descriptor/qualifier *pairs* whose labels
#: read "Aspirin/administration & dosage" - indexing syntax, not vocabulary -
#: and deliberately do not match.
DESCRIPTOR_RE = re.compile(r"^[DC]\d+$")


def _ref_id(object_: str) -> str:
    """Extract the local id of a MeSH URI reference (``<...2026/M0000133>`` -> ``M0000133``)."""
    value = object_.strip()
    if value.startswith("<"):
        value = value[1:]
    if value.endswith(">"):
        value = value[:-1]
    return value[len(MESH_NS) :] if value.startswith(MESH_NS) else value


def scan_structure(
    path: str,
) -> tuple[dict[str, str], dict[str, list[str]], dict[str, list[str]]]:
    """First pass: descriptor kinds and descriptor -> concept links.

    Returns ``(descriptor_kind, descriptor_concepts)`` where

    * ``descriptor_kind`` maps a descriptor id (``D...``/``C...``) to its RDF
      type name (``TopicalDescriptor``, ``SCR_Chemical``, ...);
    * ``descriptor_concepts`` maps a descriptor id to its concept ids
      (``M...``), preferred concept first. This is how a term is traced back to
      its descriptor.

    Both ``mesh:preferredConcept`` and ``mesh:concept`` are collected. Reading
    only ``preferredConcept`` loses ~108k concepts (every non-preferred concept
    of a descriptor), which would misattribute their terms as "unknown kind" and
    silently drop them - in MeSH 2026 that was 203,478 term labels, so this is
    not a corner case.
    """
    descriptor_kind: dict[str, str] = {}
    descriptor_trees: dict[str, list[str]] = {}
    preferred: dict[str, str] = {}
    listed: dict[str, list[str]] = {}
    with _open(path) as handle:
        for line in handle:
            triple = _split_triple(line)
            if triple is None:
                continue
            subject, predicate, object_ = triple
            if not subject.startswith(MESH_NS):
                continue
            local = subject[len(MESH_NS) :]
            if not DESCRIPTOR_RE.match(local):
                continue
            if predicate == RDF_TYPE:
                kind = _uri_local(object_)
                if kind in MESH_KINDS:
                    descriptor_kind[local] = kind
            elif predicate == MESH_VOCAB + "preferredConcept":
                preferred[local] = _ref_id(object_)
            elif predicate == MESH_VOCAB + "concept":
                listed.setdefault(local, []).append(_ref_id(object_))
            elif predicate == MESH_VOCAB + "treeNumber":
                descriptor_trees.setdefault(local, []).append(_ref_id(object_))
    descriptor_concepts: dict[str, list[str]] = {}
    for descriptor in set(preferred) | set(listed):
        concepts: list[str] = []
        if descriptor in preferred:
            concepts.append(preferred[descriptor])
        for concept in listed.get(descriptor, ()):
            if concept not in concepts:
                concepts.append(concept)
        descriptor_concepts[descriptor] = concepts
    return descriptor_kind, descriptor_concepts, descriptor_trees


def scan_term_owners(
    path: str,
    descriptor_concepts: Optional[dict[str, list[str]]] = None,
) -> dict[str, tuple[str, str, bool]]:
    """Second pass: ``term_id -> (descriptor_id, concept_id, is_concept_preferred)``.

    Walks each concept's ``mesh:term`` / ``mesh:preferredTerm`` links and
    resolves the concept back to the descriptor that prefers it. A term shared
    by several concepts is attributed to the first concept seen;
    ``is_concept_preferred`` is ``True`` when the term is that concept's
    ``preferredTerm``.
    """
    if descriptor_concepts is None:
        _, descriptor_concepts, _ = scan_structure(path)
    concept_to_descriptor: dict[str, str] = {}
    # Preferred concepts are inserted first, so a concept that is both listed and
    # preferred under some descriptor resolves to the descriptor that prefers it.
    for descriptor, concepts in descriptor_concepts.items():
        for concept in concepts:
            concept_to_descriptor.setdefault(concept, descriptor)

    owner: dict[str, tuple[str, str, bool]] = {}
    concept: Optional[str] = None
    terms: list[str] = []
    preferred: Optional[str] = None

    def flush() -> None:
        if concept is None:
            return
        descriptor = concept_to_descriptor.get(concept, "")
        for term in terms:
            owner.setdefault(term, (descriptor, concept, False))
        if preferred is not None:
            owner[preferred] = (descriptor, concept, True)

    with _open(path) as handle:
        for line in handle:
            triple = _split_triple(line)
            if triple is None:
                continue
            subject, predicate, object_ = triple
            if not subject.startswith(MESH_NS):
                continue
            local = subject[len(MESH_NS) :]
            if not local.startswith("M"):
                continue
            if local != concept:
                flush()
                concept = local
                terms = []
                preferred = None
            if predicate == MESH_VOCAB + "term":
                terms.append(_ref_id(object_))
            elif predicate == MESH_VOCAB + "preferredTerm":
                preferred = _ref_id(object_)
        flush()
    return owner


def scan_mesh(
    path: str,
) -> tuple[dict[str, str], dict[str, tuple[str, str, bool]], dict[str, list[str]]]:
    """Run both structural passes and return ``(descriptor_kind, term_owner)``.

    This is the value accepted by :func:`iter_terms`' ``structure`` argument, so
    a caller that iterates the terms many times pays the two structural passes
    only once.
    """
    descriptor_kind, descriptor_concepts, descriptor_trees = scan_structure(path)
    return descriptor_kind, scan_term_owners(path, descriptor_concepts), descriptor_trees


def iter_terms(
    path: str,
    limit: Optional[int] = None,
    structure: Optional[
        tuple[dict[str, str], dict[str, tuple[str, str, bool]], dict[str, list[str]]]
    ] = None,
) -> Iterator[MeshTerm]:
    """Stream :class:`MeshTerm` records from a MeSH RDF N-Triples file.

    ``structure`` optionally supplies ``(descriptor_kind, term_owner)`` from
    :func:`scan_mesh`; pass it to avoid re-scanning the file on every call.
    Terms whose owning descriptor cannot be determined get ``descriptor_id=""``
    and ``kind=""``.
    """
    if structure is None:
        structure = scan_mesh(path)
    descriptor_kind, owners, descriptor_trees = structure

    identifier = ""
    pref: Optional[str] = None
    alts: list[str] = []
    tag = ""
    thesaurus: list[str] = []

    def flush() -> Iterator[MeshTerm]:
        nonlocal pref, alts, thesaurus
        if not identifier:
            return
        descriptor_id, concept_id, concept_preferred = owners.get(
            identifier, ("", "", False)
        )
        kind = descriptor_kind.get(descriptor_id, "")
        trees = tuple(descriptor_trees.get(descriptor_id, ()))
        if pref is not None:
            yield MeshTerm(
                identifier=identifier,
                label=pref,
                is_preferred=True,
                lexical_tag=tag,
                concept_id=concept_id,
                descriptor_id=descriptor_id,
                kind=kind,
                is_concept_preferred=concept_preferred,
                tree_numbers=trees,
                thesaurus_ids=tuple(thesaurus),
            )
        for alt in alts:
            yield MeshTerm(
                identifier=identifier,
                label=alt,
                is_preferred=False,
                lexical_tag=tag,
                concept_id=concept_id,
                descriptor_id=descriptor_id,
                kind=kind,
                is_concept_preferred=False,
                tree_numbers=trees,
                thesaurus_ids=tuple(thesaurus),
            )
        pref, alts, thesaurus = None, [], []

    if limit is not None and limit <= 0:
        return
    count = 0
    with _open(path) as handle:
        for line in handle:
            triple = _split_triple(line)
            if triple is None:
                continue
            subject, predicate, object_ = triple
            if not subject.startswith(MESH_NS):
                continue
            local = subject[len(MESH_NS) :]
            if not local.startswith("T"):
                continue
            if local != identifier:
                for term in flush():
                    yield term
                    count += 1
                    if limit is not None and count >= limit:
                        return
                identifier = local
                pref, alts, thesaurus = None, [], []
            if predicate == MESH_VOCAB + "prefLabel":
                pref = _literal_value(object_)
            elif predicate == MESH_VOCAB + "altLabel":
                alts.append(_literal_value(object_))
            elif predicate == MESH_VOCAB + "lexicalTag":
                tag = _literal_value(object_)
            elif predicate == MESH_VOCAB + "thesaurusID":
                thesaurus.append(_literal_value(object_))
        for term in flush():
            yield term
            count += 1
            if limit is not None and count >= limit:
                return


# ---------------------------------------------------------------------------
# Filtering
# ---------------------------------------------------------------------------


@dataclass
class Rejection:
    """Why a term or token was rejected."""

    reason: str
    """Stable machine-readable reason code."""
    detail: str = ""
    """Human-readable extra context (the matched pattern, the offending token)."""


@dataclass
class FilterStats:
    """Counter of rejection reasons plus samples for reporting."""

    counts: Counter[str] = field(default_factory=Counter)
    samples: dict[str, list[str]] = field(default_factory=dict)
    sample_limit: int = 40

    def add(self, reason: str, example: str) -> None:
        self.counts[reason] += 1
        bucket = self.samples.setdefault(reason, [])
        if len(bucket) < self.sample_limit:
            bucket.append(example)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def reject_label(
    term: MeshTerm,
    kinds: Optional[set[str]] = None,
    excluded_lexical_tags: Optional[set[str]] = None,
    excluded_tree_branches: Optional[set[str]] = None,
) -> Optional[Rejection]:
    """Decide whether a whole MeSH term string is unusable. Noise is dropped
    here - at the record level - rather than by pattern-matching each generated
    token, mirroring ``main.is_relevant``.

    Returns ``None`` when the term is acceptable, otherwise the first
    :class:`Rejection` that applies.
    """
    if kinds is None:
        kinds = set(DEFAULT_KINDS)
    if excluded_lexical_tags is None:
        excluded_lexical_tags = set(DEFAULT_EXCLUDED_LEXICAL_TAGS)
    if excluded_tree_branches is None:
        excluded_tree_branches = set(DEFAULT_EXCLUDED_TREE_BRANCHES)

    if kinds and term.kind not in kinds:
        return Rejection("kind:" + (term.kind or "unknown"), term.label)
    if term.lexical_tag in excluded_lexical_tags:
        return Rejection("lexical_tag:" + term.lexical_tag, term.label)
    # Reject only when *every* tree number is on an excluded branch: a term that
    # is also filed under a clinical branch is clinical vocabulary.
    branches = term.tree_branches
    if branches and branches <= excluded_tree_branches:
        return Rejection("tree:" + ",".join(sorted(branches)), term.label)
    if len(term.label) > MAX_LABEL_LENGTH:
        return Rejection("label_too_long", term.label)
    if not term.label.strip():
        return Rejection("empty", term.label)
    for name, pattern in REJECTED_LABEL_PATTERNS:
        if pattern.search(term.label):
            return Rejection("pattern:" + name, term.label)
    return None


def reject_token(token: str) -> Optional[Rejection]:
    """Decide whether a single extracted token is unusable as a dictionary entry."""
    if len(token) > MAX_TOKEN_LENGTH:
        return Rejection("token_too_long", token)
    if not WORD_RE.match(token):
        return Rejection("token_not_a_word", token)
    # An all-caps token of 1-4 letters with no lower-case is an initialism
    # (HLA, HIV, DNA). The project's policy is that a clinician dictates the
    # expanded word, and Hunspell already accepts the caps form of a lower-case
    # root, so these are dropped unless a lower-case form exists elsewhere.
    if token.isupper() and len(token) <= 4 and "-" not in token:
        return Rejection("initialism", token)
    return None


def is_multi_word(term: MeshTerm) -> bool:
    """Whether a MeSH term string is a multi-word phrase.

    A Hunspell ``.dic`` file is word-level: a line is a single head word
    (optionally with affix flags / morphological data), so a phrase such as
    ``Type 2 Diabetes Mellitus`` cannot be represented at all. This is the
    project's single biggest architectural constraint, and it is measured - not
    solved - here.
    """
    return len(list(extract_words(term.label))) > 1


def extract_terms(
    terms: Iterable[MeshTerm],
    kinds: Optional[set[str]] = None,
    excluded_lexical_tags: Optional[set[str]] = None,
    stats: Optional[FilterStats] = None,
    excluded_tree_branches: Optional[set[str]] = None,
) -> Iterator[MeshTerm]:
    """Yield the MeSH terms that survive :func:`reject_label` (deduplicated)."""
    stats = stats if stats is not None else FilterStats()
    seen: set[str] = set()
    for term in terms:
        if term.label in seen:
            continue
        seen.add(term.label)
        rejection = reject_label(
            term, kinds, excluded_lexical_tags, excluded_tree_branches
        )
        if rejection is not None:
            stats.add(rejection.reason, term.label)
            continue
        yield term


def extract_words_from_terms(
    terms: Iterable[MeshTerm],
    stats: Optional[FilterStats] = None,
) -> Iterator[tuple[str, MeshTerm]]:
    """Yield ``(token, source_term)`` pairs for every token of every term."""
    stats = stats if stats is not None else FilterStats()
    for term in terms:
        tokens = list(extract_words(term.label))
        if not tokens:
            stats.add("label_yields_no_tokens", term.label)
            continue
        for token in tokens:
            rejection = reject_token(token)
            if rejection is not None:
                stats.add(rejection.reason, f"{token} <- {term.label}")
                continue
            yield token, term


def _affix_path_for(dic_path: str) -> str:
    """The ``.aff`` sitting next to ``dic_path`` (``x.dic`` -> ``x.aff``)."""
    if not dic_path:
        return ""
    base, _ = os.path.splitext(dic_path)
    return base + ".aff"


def expand_reference(path: str) -> set[str]:
    """Load a ``.dic`` and expand it with its companion ``.aff`` affix rules.

    Delegates to ``main.load_reference_words_expanded`` so the affix engine is
    defined exactly once; falls back to bare head words when ``main`` cannot be
    imported (this module is deliberately importable on its own). The expanded
    set is what Hunspell really accepts, so comparing against it - not only
    against the bare head words - is what makes bucket (a) honest.
    """
    aff = _affix_path_for(path)
    if not aff or not os.path.exists(aff):
        return load_dictionary_words(path)
    try:
        from main import load_reference_words_expanded
    except ImportError:  # pragma: no cover - standalone use
        return load_dictionary_words(path)
    return load_reference_words_expanded(path, aff)


def load_dictionary_words(path: str) -> set[str]:
    """Load the lower-cased head words of a Hunspell ``.dic`` file.

    Same contract as ``main.load_reference_words`` (first count line, affix
    flags and morphological data stripped, lower-cased for case-insensitive
    comparison).
    """
    words: set[str] = set()
    if not path or not os.path.exists(path):
        logger.warning("Dictionary %s not found; treating it as empty", path)
        return words
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        first = True
        for raw in handle:
            line = raw.strip()
            if first:
                first = False
                if line.isdigit():
                    continue
            if not line:
                continue
            head = line.split(None, 1)[0].split("/", 1)[0].strip("-'")
            if head:
                words.add(head.lower())
    return words


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


def _sample(values: Iterable[str], n: int = 40, seed: int = 1234) -> list[str]:
    values = list(values)
    if len(values) <= n:
        return values
    return random.Random(seed).sample(values, n)


def _is_compound(token: str) -> bool:
    """Whether a token contains a hyphen or apostrophe (a Hunspell compound)."""
    return "-" in token or "'" in token


#: A token that looks like a Latin binomial component / obscure taxon name.
#: MeSH ``SCR_Organism`` is already dropped by ``DEFAULT_KINDS``; this catches
#: the organism names that leak in through other kinds.
_TAXON_HINT = re.compile(r"(aceae|bacter|virus|coccus|bacill|myces|saurus|iformes)", re.I)

#: A token that looks like a research-gene / protein symbol that survived the
#: lexicalTag filter (mixed case with digits inside, e.g. "Npm1", "Serpina1").
_GENE_SYMBOL = re.compile(r"^[A-Z][a-z]{1,6}\d+[a-zA-Z]?$")


def classify_new_token(token: str, term: MeshTerm) -> str:
    """Assign a new token to a quality bucket, for the risk assessment.

    Buckets are ordered from most to least likely to be a word a clinician
    actually dictates. This is a *reporting* aid, not a shipping filter: the
    point is to quantify how much of bucket (b) is real vocabulary before
    anyone decides what to wire in.
    """
    bare = token.replace("-", "").replace("'", "")
    if term.lexical_tag == "EPO":
        return "eponym_proper_noun"
    if term.lexical_tag == "TRD":
        return "brand_name"
    if term.kind == "GeographicalDescriptor":
        return "geographic_proper_noun"
    if term.kind == "PublicationType":
        return "publication_type"
    if term.kind.startswith("SCR_"):
        return "supplementary_concept_record"
    if _GENE_SYMBOL.match(token):
        return "gene_or_protein_symbol"
    if _TAXON_HINT.search(token):
        return "taxon_or_organism_name"
    if token.isupper():
        return "all_caps_initialism"
    if token[0].isupper():
        return "capitalised_proper_noun"
    if len(bare) <= 5:
        return "very_short_word"
    return "lowercase_common_noun"


def collect_lowercase_evidence(
    terms: Iterable[MeshTerm],
    kinds: Optional[set[str]] = None,
    excluded_lexical_tags: Optional[set[str]] = None,
) -> set[str]:
    """Return the lower-cased tokens that MeSH itself writes in lower case at least once.

    This is the single most effective proper-noun filter available from MeSH
    alone, and it needs no word list. MeSH labels are sentence-cased, so a term
    appearing capitalised tells you almost nothing - "Diabetes" is capitalised
    only because it sometimes starts a label. But a word MeSH *ever* writes in
    lower case is a common noun, not a surname or a gene symbol.

    Feed the result to :func:`build_word_set` as ``require_lowercase_evidence``.
    """
    evidence: set[str] = set()
    for term in terms:
        if reject_label(term, kinds, excluded_lexical_tags) is not None:
            continue
        for token in extract_words(term.label):
            if token[0].islower():
                evidence.add(token.lower())
    return evidence


def build_word_set(
    terms: Iterable[MeshTerm],
    kinds: Optional[set[str]] = None,
    excluded_lexical_tags: Optional[set[str]] = None,
    reference: Optional[set[str]] = None,
    require_lowercase_evidence: Optional[set[str]] = None,
    stats: Optional[FilterStats] = None,
) -> tuple[set[str], set[str]]:
    """The word-level output MeSH can contribute, as ``main.py`` would consume it.

    Returns ``(single_word_entries, multi_word_phrases)``. ``single_word_entries``
    are Hunspell-ready head words (already de-duplicated against ``reference``);
    ``multi_word_phrases`` are the MeSH phrases a ``.dic`` file structurally
    cannot hold, returned separately so the loss is visible rather than silent.

    ``require_lowercase_evidence`` (from :func:`collect_lowercase_evidence`)
    drops any token MeSH never writes in lower case - the proper-noun /
    gene-symbol filter.
    """
    stats = stats if stats is not None else FilterStats(sample_limit=0)
    reference = reference or set()
    words: set[str] = set()
    phrases: set[str] = set()
    for term in terms:
        if reject_label(term, kinds, excluded_lexical_tags) is not None:
            continue
        survivors: list[str] = []
        for token in extract_words(term.label):
            rejection = reject_token(token)
            if rejection is not None:
                stats.add(rejection.reason, f"{token} <- {term.label}")
                continue
            if (
                require_lowercase_evidence is not None
                and token.lower() not in require_lowercase_evidence
            ):
                stats.add("no_lowercase_evidence", f"{token} <- {term.label}")
                continue
            survivors.append(token)
        if not survivors:
            continue
        if len(survivors) > 1:
            phrases.add(term.label)
        for token in survivors:
            if token.lower() in reference:
                continue
            words.add(token)
    return words, phrases


def analyze(
    mesh_file: str,
    medical_dic: str,
    en_us_dic: str,
    kinds: Optional[set[str]] = None,
    excluded_lexical_tags: Optional[set[str]] = None,
    sample_size: int = 40,
    excluded_tree_branches: Optional[set[str]] = None,
    require_whole_label: bool = False,
) -> dict:
    """Measure what MeSH actually contributes over what the project already ships.

    Buckets:

    * **(a) already covered** - tokens MeSH offers that ``medical.dic`` or
      ``en_US.dic`` already accept (compared both as bare head words and after
      expanding the ``.aff`` rules, which is what Hunspell really accepts);
    * **(b) new single-word tokens** - the payoff: distinct new head words a
      word-level dictionary can use;
    * **(c) new multi-word phrases** - MeSH phrases that a Hunspell ``.dic``
      cannot represent at all;
    * **(d) rejected** - junk, by reason.

    Bucket (b) is additionally split by :func:`classify_new_token` so the
    quality risk of wiring MeSH in is visible, not just its size.
    """
    shipped = load_dictionary_words(medical_dic)
    english = load_dictionary_words(en_us_dic)
    reference = shipped | english
    inflected = expand_reference(medical_dic) | expand_reference(en_us_dic) | reference
    logger.info(
        "Reference: %d words in %s, %d in %s, %d union, %d with affix expansion",
        len(shipped), medical_dic, len(english), en_us_dic, len(reference), len(inflected),
    )

    structure = scan_mesh(mesh_file)
    label_stats = FilterStats(sample_limit=sample_size)
    token_stats = FilterStats(sample_limit=sample_size)

    all_labels = 0
    kept_labels: list[MeshTerm] = []
    seen_labels: set[str] = set()
    for term in iter_terms(mesh_file, structure=structure):
        all_labels += 1
        if term.label in seen_labels:
            continue
        seen_labels.add(term.label)
        rejection = reject_label(
            term, kinds, excluded_lexical_tags, excluded_tree_branches
        )
        if rejection is not None:
            label_stats.add(rejection.reason, term.label)
            continue
        kept_labels.append(term)
    logger.info("Parsed %d labels, kept %d after record-level filters", all_labels, len(kept_labels))

    new_tokens: dict[str, MeshTerm] = {}
    covered_bare: set[str] = set()
    covered_inflected: set[str] = set()
    new_phrases: list[str] = []
    covered_phrases: list[str] = []
    # Tokens that are themselves a whole single-token MeSH label, i.e. a curated
    # NLM term name. A token only ever seen inside a longer phrase is often a
    # Latin species epithet ("ratti"), a trailing adjective ("Radiocontrast") or
    # an eponym surname ("Jervell"). Capitalisation cannot make this distinction,
    # because MeSH labels are sentence-cased and 31,333 tokens are capitalised
    # only in position 0 as a positional artifact.
    whole_label_tokens: set[str] = set()
    for term in kept_labels:
        tokens = list(extract_words(term.label))
        survivors: list[str] = []
        for token in tokens:
            rejection = reject_token(token)
            if rejection is not None:
                token_stats.add(rejection.reason, f"{token} <- {term.label}")
                continue
            survivors.append(token)
        if not survivors:
            continue
        if len(survivors) > 1:
            # A phrase cannot be a .dic entry. It is only "lost" if some token
            # of it is not independently coverable.
            if all(t.lower() in reference or t.lower() in new_tokens for t in survivors):
                covered_phrases.append(term.label)
            else:
                new_phrases.append(term.label)
        elif len(survivors) == 1:
            whole_label_tokens.add(survivors[0])
        for token in survivors:
            if token.lower() in reference:
                covered_bare.add(token.lower())
                continue
            if token.lower() in inflected:
                covered_inflected.add(token.lower())
                continue
            existing = new_tokens.get(token)
            if existing is None or (term.is_preferred and not existing.is_preferred):
                new_tokens[token] = term

    new_single = {t: term for t, term in new_tokens.items() if not _is_compound(t)}
    new_hyphen = {t: term for t, term in new_tokens.items() if _is_compound(t)}
    fragment_only = sorted(t for t in new_tokens if t not in whole_label_tokens)
    if require_whole_label:
        new_tokens = {t: term for t, term in new_tokens.items() if t in whole_label_tokens}
        new_single = {t: term for t, term in new_tokens.items() if not _is_compound(t)}
        new_hyphen = {t: term for t, term in new_tokens.items() if _is_compound(t)}
        fragment_only = []
    risk: dict[str, list[str]] = {}
    for token, term in new_tokens.items():
        risk.setdefault(classify_new_token(token, term), []).append(token)

    def by_kind(tokens: dict[str, MeshTerm]) -> Counter[str]:
        return Counter(term.kind for term in tokens.values())

    return {
        "mesh_file": mesh_file,
        "mesh_year": MESH_YEAR,
        "mesh_url": MESH_SOURCE_URL,
        "filters": {
            "kinds": sorted(kinds) if kinds is not None else sorted(DEFAULT_KINDS),
            "excluded_lexical_tags": (
                sorted(excluded_lexical_tags)
                if excluded_lexical_tags is not None
                else sorted(DEFAULT_EXCLUDED_LEXICAL_TAGS)
            ),
            "excluded_tree_branches": (
                sorted(excluded_tree_branches)
                if excluded_tree_branches is not None
                else sorted(DEFAULT_EXCLUDED_TREE_BRANCHES)
            ),
            "require_whole_label": require_whole_label,
        },
        "reference": {
            "medical_dic": medical_dic,
            "medical_words": len(shipped),
            "en_us_dic": en_us_dic,
            "en_us_words": len(english),
            "union": len(reference),
            "union_with_affix_expansion": len(inflected),
        },
        "totals": {
            "term_labels": all_labels,
            "distinct_labels": len(kept_labels) + label_stats.total,
            "kept_labels": len(kept_labels),
            "rejected_labels": label_stats.total,
            "multi_word_kept_labels": sum(1 for t in kept_labels if is_multi_word(t)),
        },
        "a_already_covered": {
            "count": len(covered_bare),
            "also_covered_by_affix_expansion": len(covered_inflected),
            "samples": _sample(sorted(covered_bare), sample_size),
            "affix_only_samples": _sample(sorted(covered_inflected), sample_size),
        },
        "b_new_single_word_tokens": {
            "count": len(new_tokens),
            "single_word": len(new_single),
            "hyphenated_or_apostrophe": len(new_hyphen),
            "tier_whole_label_count": len(
                set(new_tokens) & whole_label_tokens
            ),
            "tier_fragment_only_count": len(fragment_only),
            "tier_fragment_only_samples": _sample(fragment_only, sample_size),
            "by_kind": dict(by_kind(new_tokens).most_common()),
            "by_risk": {k: len(v) for k, v in sorted(risk.items(), key=lambda kv: -len(kv[1]))},
            "risk_samples": {k: _sample(sorted(v), sample_size) for k, v in risk.items()},
            "samples": _sample(sorted(new_single), sample_size),
            "hyphen_samples": _sample(sorted(new_hyphen), sample_size),
            "all": sorted(new_tokens),
        },
        "c_new_multi_word_phrases": {
            "count": len(new_phrases),
            "fully_token_covered": len(covered_phrases),
            "samples": _sample(sorted(new_phrases), sample_size),
        },
        "d_rejected": {
            "labels": dict(label_stats.counts.most_common()),
            "label_samples": {k: _sample(v, sample_size) for k, v in label_stats.samples.items()},
            "tokens": dict(token_stats.counts.most_common()),
            "token_samples": {k: _sample(v, sample_size) for k, v in token_stats.samples.items()},
        },
    }


def filter_ablation(mesh_file: str, sample_size: int = 40) -> list[dict]:
    """Report how many labels each individual filter removes, on its own.

    Each row is the count of term labels removed by *that filter alone* (all
    others off), so the rows are comparable and additive-by-eye rather than a
    cascade where later rows shrink because earlier rows already fired.
    """
    terms = list(iter_terms(mesh_file))
    total = len(terms)
    rows: list[dict] = []

    def measure(name: str, predicate) -> None:
        removed = [t for t in terms if predicate(t)]
        rows.append(
            {
                "filter": name,
                "removed": len(removed),
                "pct": round(100.0 * len(removed) / total, 2),
                "samples": _sample([t.label for t in removed], sample_size),
            }
        )

    for kind in sorted({t.kind for t in terms}):
        measure(f"kind={kind}", lambda t, k=kind: t.kind == k)
    for tag in sorted({t.lexical_tag for t in terms}):
        measure(f"lexicalTag={tag}", lambda t, g=tag: t.lexical_tag == g)
    for name, pattern in REJECTED_LABEL_PATTERNS:
        measure(f"pattern={name}", lambda t, p=pattern: bool(p.search(t.label)))
    measure(
        f"label_length>{MAX_LABEL_LENGTH}",
        lambda t: len(t.label) > MAX_LABEL_LENGTH,
    )
    # Tree branches, measured the same way reject_label applies them: a term is
    # removed only when *every* one of its tree numbers is on that branch.
    for branch in sorted({b for t in terms for b in t.tree_branches}):
        measure(
            f"treeBranch={branch}",
            lambda t, b=branch: bool(t.tree_branches) and t.tree_branches <= {b},
        )
    return rows


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _default_dicts() -> tuple[str, str]:
    """Locate the shipped dictionaries relative to this module."""
    here = os.path.dirname(os.path.abspath(__file__))
    base = os.path.normpath(os.path.join(here, "..", "spell_check", "dictionaries"))
    return os.path.join(base, "medical.dic"), os.path.join(base, "en_US.dic")


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--mesh-file",
        default=MESH_FILE,
        help=(
            "MeSH RDF N-Triples release, plain or .gz "
            f"(default: {os.path.basename(MESH_FILE)} next to this module). "
            f"Download: {MESH_SOURCE_URL}"
        ),
    )
    parser.add_argument(
        "--kinds",
        default=None,
        help=(
            "Comma-separated descriptor kinds to keep. Default: the curated "
            "kinds (" + ",".join(sorted(DEFAULT_KINDS)) + "). "
            "Pass 'all' to keep every kind including SCR_Chemical/SCR_Organism."
        ),
    )
    parser.add_argument(
        "--lexical-tags-exclude",
        default=None,
        help=(
            "Comma-separated lexicalTags to drop. Default: "
            + ",".join(sorted(DEFAULT_EXCLUDED_LEXICAL_TAGS))
            + ". Pass 'none' to keep every tag."
        ),
    )
    parser.add_argument(
        "--tree-branches-exclude",
        default=None,
        help=(
            "Comma-separated MeSH tree-number branch letters to drop when a term "
            "is filed under no other branch. Default: "
            + "".join(sorted(DEFAULT_EXCLUDED_TREE_BRANCHES))
            + " (B=Organisms, Z=Geographic). Pass 'none' to keep every branch."
        ),
    )


def _parse_branches(value: Optional[str]) -> Optional[set[str]]:
    if value is None:
        return None
    value = value.strip()
    if not value or value.lower() == "none":
        return set()
    return {part.strip().upper() for part in value.split(",") if part.strip()}


def _parse_kinds(value: Optional[str]) -> Optional[set[str]]:
    if value is None:
        return None
    value = value.strip()
    if not value or value.lower() == "all":
        return set()
    return {part.strip() for part in value.split(",") if part.strip()}


def _parse_tags(value: Optional[str]) -> Optional[set[str]]:
    if value is None:
        return None
    value = value.strip()
    if not value or value.lower() == "none":
        return set()
    return {part.strip().upper() for part in value.split(",") if part.strip()}


def _parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    medical_dic, en_us_dic = _default_dicts()
    parser = argparse.ArgumentParser(
        prog="mesh_source.py",
        description=(
            "Extract dictionary words from the NLM MeSH RDF release. "
            f"Source: {MESH_SOURCE_URL} (MeSH {MESH_YEAR}). "
            f"{NLM_ATTRIBUTION}."
        ),
        epilog=(
            "Redistributing output derived from this data requires the NLM "
            "attribution notice and a statement that a static snapshot may not "
            "reflect the most current NLM data. See the module docstring."
        ),
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="Log progress to stderr."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    terms = sub.add_parser("terms", help="Print MeSH terms as JSON lines")
    _add_common(terms)
    terms.add_argument("--limit", type=int, default=20, help="Stop after N terms.")
    terms.add_argument(
        "--all-tags", action="store_true", help="Do not apply any filters."
    )

    words = sub.add_parser(
        "words", help="Print the extracted dictionary word list (one per line)"
    )
    _add_common(words)
    words.add_argument(
        "--limit", type=int, default=None, help="Stop after N input terms."
    )
    words.add_argument(
        "--exclude-dic",
        default=medical_dic,
        help="Remove words already present in this .dic (empty string disables).",
    )
    words.add_argument(
        "--multi-word",
        action="store_true",
        help="Also print whole multi-word phrases (they cannot be .dic entries).",
    )

    report = sub.add_parser(
        "analyze", help="Measure the (a)/(b)/(c)/(d) coverage buckets"
    )
    _add_common(report)
    report.add_argument("--medical-dic", default=medical_dic, help="Shipped medical.dic")
    report.add_argument("--en-us-dic", default=en_us_dic, help="Shipped en_US.dic")
    report.add_argument("--samples", type=int, default=40, help="Samples per bucket.")
    report.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON instead of text."
    )
    report.add_argument(
        "--require-whole-label",
        action="store_true",
        help=(
            "Only count a new token when it is itself a whole MeSH label, i.e. a "
            "curated NLM term name rather than one word inside a longer phrase. "
            "Highest-precision setting; drops Latin epithets and eponym surnames."
        ),
    )

    ablation = sub.add_parser(
        "filters", help="Show how much each individual filter removes"
    )
    _add_common(ablation)
    ablation.add_argument("--samples", type=int, default=10, help="Samples per filter.")
    ablation.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON instead of text."
    )
    return parser.parse_args(argv)


def _cmd_terms(args: argparse.Namespace) -> int:
    all_filters_off = getattr(args, "all_tags", False)
    kinds = set() if all_filters_off else _parse_kinds(args.kinds)
    tags = set() if all_filters_off else _parse_tags(args.lexical_tags_exclude)
    branches = set() if all_filters_off else _parse_branches(args.tree_branches_exclude)
    stats = FilterStats(sample_limit=0)
    for term in extract_terms(
        iter_terms(args.mesh_file, limit=args.limit), kinds, tags, stats, branches
    ):
        print(json.dumps(term.__dict__, ensure_ascii=False))
    return 0


def _cmd_words(args: argparse.Namespace) -> int:
    kinds = _parse_kinds(args.kinds)
    tags = _parse_tags(args.lexical_tags_exclude)
    branches = _parse_branches(args.tree_branches_exclude)
    exclude = load_dictionary_words(args.exclude_dic) if args.exclude_dic else set()
    stats = FilterStats(sample_limit=0)
    words: set[str] = set()
    for token, term in extract_words_from_terms(
        extract_terms(
            iter_terms(args.mesh_file, limit=args.limit), kinds, tags, stats, branches
        ),
        stats,
    ):
        words.add(token)
    if args.multi_word:
        for term in extract_terms(
            iter_terms(args.mesh_file, limit=args.limit),
            kinds,
            tags,
            FilterStats(0),
            branches,
        ):
            if is_multi_word(term):
                words.add(term.label)
    if exclude:
        words = {w for w in words if w.lower() not in exclude}
    for word in sorted(words, key=lambda w: (w.lower(), w)):
        print(word)
    logger.info("Emitted %d words", len(words))
    return 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    result = analyze(
        mesh_file=args.mesh_file,
        medical_dic=args.medical_dic,
        en_us_dic=args.en_us_dic,
        kinds=_parse_kinds(args.kinds),
        excluded_lexical_tags=_parse_tags(args.lexical_tags_exclude),
        sample_size=args.samples,
        excluded_tree_branches=_parse_branches(args.tree_branches_exclude),
        require_whole_label=args.require_whole_label,
    )
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    t = result["totals"]
    r = result["reference"]
    print(f"MeSH {result['mesh_year']}  ({result['mesh_url']})")
    print(f"file: {result['mesh_file']}")
    print(
        f"reference dictionaries: medical.dic={r['medical_words']} "
        f"en_US.dic={r['en_us_words']} union={r['union']}"
    )
    print()
    print(f"MeSH term labels parsed : {t['term_labels']:,}")
    print(f"kept after filters      : {t['kept_labels']:,}")
    print(f"  of which multi-word   : {t['multi_word_kept_labels']:,}")
    print(f"rejected by filters     : {t['rejected_labels']:,}")
    print()
    a = result["a_already_covered"]
    b = result["b_new_single_word_tokens"]
    c = result["c_new_multi_word_phrases"]
    print(f"(a) already covered by shipped dictionaries : {a['count']:,}")
    print(
        "      (plus "
        f"{a['also_covered_by_affix_expansion']:,} more covered only after "
        "affix expansion)"
    )
    print(f"(b) NEW tokens a word-level .dic can use    : {b['count']:,}")
    print(f"      plain single words                    : {b['single_word']:,}")
    print(f"      hyphenated / apostrophe               : {b['hyphenated_or_apostrophe']:,}")
    print(
        "      whole-MeSH-label (curated)            : "
        f"{b['tier_whole_label_count']:,}"
    )
    print(
        "      phrase-fragment only (junk-heavy)     : "
        f"{b['tier_fragment_only_count']:,}"
    )
    print(f"(c) NEW multi-word phrases (unusable today) : {c['count']:,}")
    print(f"    phrases already coverable token-by-token: {c['fully_token_covered']:,}")
    print()
    print("(b) new tokens by MeSH descriptor kind:")
    for kind, n in b["by_kind"].items():
        print(f"    {kind or '(unknown)':24s} {n:8,d}")
    print()
    print("(b) new tokens by quality risk (see classify_new_token):")
    for risk, n in b["by_risk"].items():
        print(f"    {risk:32s} {n:8,d}")
    for risk, samples in b["risk_samples"].items():
        print(f"      {risk}: " + " | ".join(samples[:10]))
    for title, samples in (
        ("(a) already covered", a["samples"]),
        ("(b) new single-word tokens", b["samples"]),
        ("(b) new hyphenated tokens", b["hyphen_samples"]),
        ("(c) new multi-word phrases", c["samples"]),
    ):
        print()
        print(f"{title} - {len(samples)} samples:")
        for s in samples:
            print(f"    {s}")
    print()
    print("(d) rejected labels, by reason:")
    for reason, n in result["d_rejected"]["labels"].items():
        print(f"    {reason:38s} {n:8,d}")
    for reason, samples in result["d_rejected"]["label_samples"].items():
        print(f"      {reason}: " + " | ".join(samples[:8]))
    print()
    print("(d) rejected tokens, by reason:")
    for reason, n in result["d_rejected"]["tokens"].items():
        print(f"    {reason:38s} {n:8,d}")
    for reason, samples in result["d_rejected"]["token_samples"].items():
        print(f"      {reason}: " + " | ".join(samples[:8]))
    return 0


def _cmd_filters(args: argparse.Namespace) -> int:
    rows = filter_ablation(mesh_file=args.mesh_file, sample_size=args.samples)
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    for row in rows:
        print(f"{row['filter']:44s} {row['removed']:9,d}  {row['pct']:6.2f}%")
        for s in row["samples"][:6]:
            print(f"      {s}")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    if not os.path.exists(args.mesh_file):
        logger.error(
            "MeSH file not found: %s\nDownload it first, e.g.\n  curl -L -o %s %s",
            args.mesh_file, os.path.basename(args.mesh_file), MESH_SOURCE_URL,
        )
        return 2
    handlers = {
        "terms": _cmd_terms,
        "words": _cmd_words,
        "analyze": _cmd_analyze,
        "filters": _cmd_filters,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
