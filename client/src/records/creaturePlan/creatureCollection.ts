import { compareAlbumSlots } from '@/catalog/creatureAlbum';
import { countMarked, type Marked } from '@/records/marks';
import { creatureCatalog, creatureSets, type Creature, type CreatureSeason } from '@/catalog/handbookCreatures';

// 详情链接与完成度使用同一组成员。独立规划可查看跨季目标。
export function creatureCollection(
  creature: Creature | undefined, owned: Marked, inAlbum: boolean, season: CreatureSeason | null,
) {
  const set = creature?.set ? creatureSets.get(creature.set) : undefined;
  const members = set ? [...creatureCatalog(season).values()].filter(item => item.set === set.id) : [];
  if (inAlbum) members.sort(compareAlbumSlots);
  const collected = countMarked(owned, members.map((item) => item.id));
  return { set, total: members.length, collected, linkedMembers: members };
}
