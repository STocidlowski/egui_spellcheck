//! Are the per-frame costs in `show()` actually worth fixing?
//!
//! The brief flags two suspects: `CheckContext::signature()` re-hashing the
//! personal+ignored sets every frame, and the repeated `cache.clone()` of
//! `SpellCache` (which owns the per-word memo and the grammar spans). This
//! measures both at realistic and worst-case sizes so the fix can be sized to
//! the problem instead of guessed at.
#![expect(clippy::print_stdout, reason = "a measurement tool: its report is the stdout output")]
#![expect(
    clippy::arithmetic_side_effects,
    reason = "synthetic sizes and checksums bounded by small loop counts, far below usize::MAX"
)]

use std::{
    collections::{
        BTreeSet,
        HashMap,
        HashSet,
    },
    hash::{
        Hash as _,
        Hasher as _,
    },
    time::Instant,
};

/// Mirror of `CheckContext::signature` in `src/spell_check.rs`.
fn signature(personal: &BTreeSet<String>, ignored: &HashSet<String>) -> u64 {
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    for w in personal {
        w.hash(&mut hasher);
    }
    let mut ignored: Vec<&String> = ignored.iter().collect();
    ignored.sort();
    for w in ignored {
        w.hash(&mut hasher);
    }
    hasher.finish()
}

/// Mirror of the `SpellCache` shape (grammar spans omitted; the memo and span
/// vectors dominate).
///
/// The scalar fields are never read here on purpose: they exist so the cloned
/// struct has the same size and allocation profile as the real one, which is the
/// whole point of measuring the clone.
#[derive(Clone, Default)]
#[expect(
    dead_code,
    reason = "the fields only give the clone its real size; they are never read"
)]
struct SpellCache {
    key: u64,
    spans: Vec<(usize, usize)>,
    pending_key: u64,
    pending_since: f64,
    memo_signature: u64,
    memo: HashMap<String, bool>,
    needs_dispatch: bool,
}

fn make_cache(n_words: usize) -> SpellCache {
    let mut c = SpellCache::default();
    for i in 0..n_words {
        c.memo.insert(format!("word{i}"), i % 3 == 0);
        c.spans.push((i * 8, i * 8 + 5));
    }
    c
}

fn make_sets(n: usize) -> (BTreeSet<String>, HashSet<String>) {
    let mut p = BTreeSet::new();
    let mut i = HashSet::new();
    for k in 0..n {
        p.insert(format!("personal{k}"));
        i.insert(format!("ignored{k}"));
    }
    (p, i)
}

fn main() {
    println!("=== CheckContext::signature(), per call ===");
    for n in [0usize, 5, 50, 500] {
        let (p, i) = make_sets(n);
        let iters = 20_000;
        let t = Instant::now();
        let mut acc = 0u64;
        for _ in 0..iters {
            acc = acc.wrapping_add(signature(&p, &i));
        }
        let us = t.elapsed().as_secs_f64() * 1e6 / f64::from(iters);
        println!("  {n:>4} words: {us:>8.3} µs/call   (checksum {acc:x})");
    }

    println!("\n=== SpellCache clone, per call ===");
    for n in [0usize, 100, 1000, 5000] {
        let c = make_cache(n);
        let iters = 20_000;
        let t = Instant::now();
        let mut acc = 0usize;
        for _ in 0..iters {
            let c2 = c.clone();
            acc += c2.memo.len() + c2.spans.len();
        }
        let us = t.elapsed().as_secs_f64() * 1e6 / f64::from(iters);
        println!("  {n:>4} memo entries: {us:>8.3} µs/clone   (checksum {acc})");
    }

    // The realistic per-frame budget: 60 fps = 16.7 ms. Report what fraction the
    // above would consume if paid once per frame, and note that the clone is
    // currently paid up to 5 times per frame (4 insert_temp sites + the get).
    println!("\n=== context: 60 fps frame budget is 16,667 µs ===");
    let (p, i) = make_sets(50);
    let c = make_cache(1000);
    let t = Instant::now();
    for _ in 0..1000 {
        let _ = signature(&p, &i);
        let _ = c.clone();
    }
    println!(
        "  signature() + one SpellCache clone = {:.1} µs",
        t.elapsed().as_secs_f64() * 1000.0
    );
}
