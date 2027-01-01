/** 图鉴资料中的一组标签。缺少这个字段表示暂时无法判断。 */
export type Tags = Readonly<Record<string, readonly string[] | undefined>>;
export interface TagChoice {
  include: readonly string[];
  exclude: readonly string[];
}

export function matchesTags(values: readonly string[] | undefined, choice: TagChoice, together: boolean) {
  if (!values) return false;
  if (choice.exclude.some(value => values.includes(value))) return false;
  return !choice.include.length || (together
    ? choice.include.every(value => values.includes(value))
    : choice.include.some(value => values.includes(value)));
}

export const flag = (value: boolean | null | undefined) => value == null ? undefined : value ? ['yes'] : [];
export const labelled = (list?: readonly string[]) => list?.length ? [...new Set(list)] : ['?'];
