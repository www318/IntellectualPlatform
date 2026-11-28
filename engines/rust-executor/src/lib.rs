/// Reciprocal-rank fusion for independently ranked retrieval result lists.
pub fn reciprocal_rank_fusion(rankings: &[Vec<String>], k: usize, limit: usize) -> Vec<(String, f64)> {
    let mut scores = std::collections::HashMap::<String, f64>::new();
    for ranking in rankings {
        for (index, document_id) in ranking.iter().enumerate() {
            *scores.entry(document_id.clone()).or_default() += 1.0 / (k + index + 1) as f64;
        }
    }
    let mut results: Vec<_> = scores.into_iter().collect();
    results.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    results.truncate(limit);
    results
}

/// Score of one entry in a ranked list: 0.0 means "not retrieved by this list".
pub fn rrf_score(rank: u32, k: f64) -> f64 {
    if rank == 0 {
        0.0
    } else {
        1.0 / (k + rank as f64)
    }
}

/// C ABI consumed by ``services/api/native.py``.
///
/// `ranks` is a row-major matrix of `lists * entries` one-based ranks (0 when
/// the entry is absent from that list); `weights` has one factor per list and
/// `out` receives one fused score per entry.
///
/// # Safety
/// The caller must pass buffers of the documented length; the function only
/// reads `ranks`/`weights` and only writes `out`. A null pointer or zero
/// dimension is a no-op.
#[no_mangle]
pub unsafe extern "C" fn ipx_rrf_fuse(
    lists: usize,
    entries: usize,
    ranks: *const u32,
    weights: *const f64,
    k: f64,
    out: *mut f64,
) {
    if ranks.is_null() || weights.is_null() || out.is_null() || lists == 0 || entries == 0 {
        return;
    }
    for entry in 0..entries {
        let mut score = 0.0f64;
        for list in 0..lists {
            let rank = *ranks.add(list * entries + entry);
            let weight = if weights.is_null() { 1.0 } else { *weights.add(list) };
            score += weight * rrf_score(rank, k);
        }
        *out.add(entry) = score;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fuses_and_deduplicates_ranked_lists() {
        let results = reciprocal_rank_fusion(&[vec!["a".into(), "b".into()], vec!["b".into(), "c".into()]], 60, 3);
        assert_eq!(results[0].0, "b");
        assert_eq!(results.len(), 3);
    }

    #[test]
    fn missing_entries_contribute_nothing() {
        assert_eq!(rrf_score(0, 60.0), 0.0);
        assert!((rrf_score(1, 60.0) - 1.0 / 61.0).abs() < 1e-12);
    }

    #[test]
    fn ffi_matches_the_python_formula() {
        // Two lists, three entries: list A ranks [1,2,0], list B ranks [0,1,2].
        let ranks: [u32; 6] = [1, 2, 0, 0, 1, 2];
        let weights: [f64; 2] = [1.0, 1.0];
        let mut out: [f64; 3] = [0.0; 3];
        unsafe { ipx_rrf_fuse(2, 3, ranks.as_ptr(), weights.as_ptr(), 60.0, out.as_mut_ptr()) };
        assert!((out[0] - 1.0 / 61.0).abs() < 1e-12);
        assert!((out[1] - (1.0 / 62.0 + 1.0 / 61.0)).abs() < 1e-12);
        assert!((out[2] - 1.0 / 62.0).abs() < 1e-12);
    }
}
