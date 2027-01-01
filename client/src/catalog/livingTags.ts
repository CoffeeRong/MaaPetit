import { flag, labelled, type Tags } from './handbookFilters';
import { sizesOf } from './handbookGiftTags';
import { livingItemName, livingLabel, livingWays, type LivingCatalog, type LivingItem } from './livingCatalog';
import { livingWayGroup } from './livingWayGroups';
import { matchesHandbookQuery } from './gameNames';
import { shopCatalogItems } from './shopCatalog';

/** 图鉴、愿望单和制作队列用相同的名称、套组、细分和拼音搜索。 */
export function matchesLivingQuery(item: LivingItem, query: string, language: string) {
  return !query || matchesHandbookQuery(
    query, item.name, livingItemName(item, language), item.set, item.set && livingLabel(item.set, language),
    item.sub, item.sub && livingLabel(item.sub, language),
  );
}

const outfits = new Map<string, typeof shopCatalogItems[number] | null>();
for (const entry of shopCatalogItems) {
  if (entry.catalog_category === '服饰' && entry.item_name) outfits.set(entry.item_name, outfits.has(entry.item_name) ? null : entry);
}

/** 聚合站细分只用于部位一致的同名服饰。 */
function livingSubtype(item: LivingItem, kind: string, group: string) {
  const entry = outfits.get(item.name);
  if (entry?.catalog_subcategory !== (group === 'accessories' ? '饰品' : kind)) return undefined;
  return entry.catalog_item_type !== kind ? entry.catalog_item_type : undefined;
}

const cached = new WeakMap<LivingItem, Tags>();

/** 类型和来源等静态标签按图鉴条目复用。与账号有关的标记留给记录层。 */
export function livingTags(catalog: LivingCatalog, item: LivingItem): Tags {
  const stored = cached.get(item);
  if (stored) return stored;
  const clothing = catalog.id === 'clothing';
  const group = catalog.groups.find(g => g.kinds.includes(item.kind))?.id ?? '?';
  const sub = clothing ? livingSubtype(item, catalog.kindName(item.kind), group) : item.sub;
  const ways = livingWays(item);
  const tags: Tags = {
    category: [group], kind: [item.kind], sub: [sub || '?'], set: [item.set || '?'],
    quality: [String(item.quality)], color: labelled(item.colors), material: labelled(item.materials),
    way: labelled(ways), wayGroup: [...new Set(ways.map(w => livingWayGroup(catalog.id, w)))],
    ...(clothing ? {
      style: labelled(item.styles), neighbor: flag(!!item.neighbor), size: item.neighbor ? sizesOf(item) : [],
    } : { footprint: [item.size?.join('×') || '?'], dye: flag(!!item.dye), craft: flag(!!item.craft) }),
  };
  cached.set(item, tags);
  return tags;
}
