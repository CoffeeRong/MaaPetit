import data from '@resource-data/footprints.json';

/** Stable keys come from the journal catalog. Order is presentation only. */
export const footprints = data.achievements;
export type Footprint = typeof footprints[number];
export const footprintGroups = [...new Map(footprints.map(item => [item.group_no, item])).values()];
export const stageCount = footprints.reduce((sum, item) => sum + item.tiers.length, 0);
export const isSecret = (item: Footprint) => item.visibility === '隐藏';
export const isGated = (item: Footprint) => item.visibility === '条件解锁';
