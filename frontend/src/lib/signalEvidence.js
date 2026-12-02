export const SIGNALS = [["keyboard", "Typing"], ["pointer", "Pointer"]];

export function comparedSignals(record) {
  return SIGNALS.filter(([key]) => Number.isFinite(record?.modalities?.[key]?.score))
    .map(([key, label]) => ({ key, label, score: record.modalities[key].score }));
}
