/** Form completion and ordinary planting marks count different things. */
export function cropSummary(rows: readonly {
  crop: { singleDay: boolean; fruits: readonly unknown[] };
  formsOwned: number | null;
}[]) {
  const daily = rows.filter(row => row.crop.singleDay).length;
  const complete = rows.filter(({ crop, formsOwned }) => crop.fruits.length && formsOwned === crop.fruits.length).length;
  return { daily, multiple: rows.length - daily, complete };
}
