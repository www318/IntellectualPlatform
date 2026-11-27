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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fuses_and_deduplicates_ranked_lists() {
        let results = reciprocal_rank_fusion(&[vec!["a".into(), "b".into()], vec!["b".into(), "c".into()]], 60, 3);
        assert_eq!(results[0].0, "b");
        assert_eq!(results.len(), 3);
    }
}
