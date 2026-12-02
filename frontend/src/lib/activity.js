export function activityPath({ range, session, outcome }, before = null) {
  const params = new URLSearchParams({ range, session });
  if (outcome) params.set("outcome", outcome);
  if (before) params.set("before", before);
  return "/activity/history?" + params;
}
