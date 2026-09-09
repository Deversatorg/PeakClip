/* Shared shape with graded review. Invalid has no numeric relevance. */
function emptyTrainingRating() {
  return {relevance: null, review_status: 'graded', moment_types: [], issue_tags: [],
    known_viral: false, external_url: '', start_delta: 0, end_delta: 0, note: ''};
}

function trainingRatingValue(rating) {
  if (rating.review_status === 'invalid') return 'invalid';
  return Number.isInteger(rating.relevance) && rating.relevance >= 0 && rating.relevance <= 3
    ? String(rating.relevance) : '';
}

function setTrainingRating(rating, value) {
  if (!['0', '1', '2', '3', 'invalid'].includes(value)) throw new Error('Нужна оценка 0–3 или Invalid');
  rating.review_status = value === 'invalid' ? 'invalid' : 'graded';
  rating.relevance = value === 'invalid' ? null : Number(value);
  // Keep editorial issue tags, but clear a technical diagnosis when explicitly regraded.
  rating.issue_tags = (rating.issue_tags || []).filter(tag => !['technical_error', 'no_audio'].includes(tag));
  if (value === 'invalid') rating.issue_tags.push('technical_error');
}

function serializeTrainingRating(candidateId, rating) {
  if (!trainingRatingValue(rating)) throw new Error('Оцени каждый момент');
  // Never send DB metadata, legacy verdicts, source, schema, or weights back as user input.
  return {candidate_id: candidateId, relevance: rating.relevance, review_status: rating.review_status,
    moment_types: rating.moment_types || [], issue_tags: rating.issue_tags || [],
    known_viral: !!rating.known_viral, external_url: rating.external_url || '',
    start_delta: rating.start_delta || 0, end_delta: rating.end_delta || 0, note: rating.note || ''};
}

if (typeof module !== 'undefined') module.exports = {
  emptyTrainingRating, trainingRatingValue, setTrainingRating, serializeTrainingRating,
};
