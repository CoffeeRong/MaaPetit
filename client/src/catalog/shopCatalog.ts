import type { AggregatorItem } from '@/catalog/listing';
import { extractShopItemMetadata } from './shopTags';
import { resolveLocalizedSearch } from './itemNames';
import catalog from '@/data/aggregator/shopCatalog.json';

// CN listings vary in whitespace and Latin case (e.g. 翻袖 T 恤).
const keyOf = (name: string) => name.replace(/\s+/g, '').toLowerCase();
const tagsByName = new Map(Object.entries(catalog).map(([name, tags]) => [keyOf(name), tags]));

/** 只有家具和服饰占用访客的每日件数。旧清单可能没有分类或只存了子类，按图鉴原名补全。 */
export function usesVisitAllowance(name: string, category: string | undefined, language: string): boolean {
  const kind = category?.trim();
  const limited = (value: string | undefined) => value === '家具' || value === '服饰' || value === '服装' || value === '服飾' || value === '服裝';
  if (limited(kind)) return true;
  if (kind === '种子' || kind === '種子' || kind === '杂货' || kind === '雜貨') return false;
  const known = tagsByName.get(keyOf(name));
  if (known) return limited(known[0]);
  // A partial search hit does not establish the type of a shopping-list entry.
  const { exact } = resolveLocalizedSearch(name, language);
  return exact.length > 0 && exact.every(label => limited(tagsByName.get(keyOf(label))?.[0]));
}

/** Enrich the page view only. Never write to the response cache or replace an upstream tag group. */
export function fillShopCatalogTags(item: AggregatorItem): AggregatorItem {
  if (typeof item.item_name !== 'string') return item;
  const tags = tagsByName.get(keyOf(item.item_name));
  if (!tags) return item;

  const [category, subcategory, type, colors, materials, style, quality] = tags;
  const meta = extractShopItemMetadata(item);
  const patch: Partial<AggregatorItem> = {};
  if (!meta.category) patch.catalog_category = category;
  if (!meta.subcategory) patch.catalog_subcategory = subcategory;
  if (!meta.itemType && type) patch.catalog_item_type = type;
  if (!meta.colors.length && colors) patch.catalog_colors = colors;
  if (!meta.materials.length && materials) patch.catalog_materials = materials;
  if (!meta.styles.length && style) patch.catalog_style = style;
  if (!meta.quality && quality) patch.catalog_quality = quality;
  return Object.keys(patch).length ? { ...item, ...patch } : item;
}

// The grouped endpoint only includes tags for the current batch. Use the bundled
// catalog to offer and prune choices without fetching every seller preview.
export const shopCatalogItems = Object.keys(catalog).map(item_name =>
  fillShopCatalogTags({ id: item_name, item_name }));
