/**
 * 肥料桶：放进去的材料合成多少氮磷钾，出哪种肥料、几袋，要发酵多久，想要一种肥料该放什么。
 *
 * 核验自客户端官方配置表 ed.obb：
 * BFertilizerTypeCfg / BFertilizerNPKCfg / BFertilizerNumScoreCfg / BFertilizerNumScoreMapCfg / BFertilizerTimeCfg
 */
import { PLANTING_LEVELS } from './cropPlantingData';


export type FertilizerId = 'PROLIFIC' | 'SUPERIOR' | 'FASTER';

export interface FertilizerTypeDef {
  id: FertilizerId;
  itemId: number;
  zhName: string;
  enName: string;
  viName: string;
  baseWeight: number;
  extraWeight: number;
  condSummaryZh: string;
  condSummaryEn: string;
  condSummaryVi: string;
  effectZh: string;
  effectEn: string;
  effectVi: string;
  pitfallZh: string;
  pitfallEn: string;
  pitfallVi: string;
  priority: number;
}

/** 核验自 BFertilizerTypeCfg & BCropGradeCfg / BCropRankCfg */
export const FERTILIZER_TYPES: readonly FertilizerTypeDef[] = [
  {
    id: 'PROLIFIC',
    itemId: 20080,
    zhName: '硕果累累肥',
    enName: 'Prolific Fertilizer',
    viName: 'Phân Năng Suất',
    baseWeight: 5000,
    extraWeight: 0,
    condSummaryZh: '基础权重 50%（不满足提质/速生条件时占比最高）',
    condSummaryEn: 'Base 50% weight (highest when neither Superior nor Fast-Grow threshold triggers)',
    condSummaryVi: 'Trọng số cơ bản 50% (cao nhất khi không kích hoạt ngưỡng Thượng Hạng hoặc Mau Lớn)',
    effectZh: '产量分 +60，提升普通与奇异作物的多果率（期望约 1.33 果/株）；品质分与果王率加成为 0',
    effectEn: '+60 quantity score for multi-fruit harvests on Normal & Alien crops (~1.33 fruits/plant); 0 quality or King bonus',
    effectVi: '+60 điểm sản lượng, tăng tỷ lệ ra nhiều quả cho cây Thường và Kỳ Dị (~1,33 quả/cây); cộng 0 điểm phẩm chất và tỷ lệ Quả Vua',
    pitfallZh: '对「丰硕作物」和「梦幻/焕彩果王」无效（锁定 1 颗），且完全不提升出紫率与果王率（无肥高紫率来自好友浇水 4.17%→12.50%）',
    pitfallEn: 'No effect on Giant or King crops (locked to 1 fruit) and adds 0 Purple/King rate (friend watering is what lifts unfertilized Purple rate from 4.17% to 12.50%)',
    pitfallVi: 'Không tác dụng với cây Tươi Tốt và Vua Mộng Ảo / Vua Rực Rỡ (luôn 1 quả), và không tăng tỷ lệ ra Tím hay Quả Vua (tưới nước của bạn bè mới đẩy tỷ lệ Tím không phân từ 4,17% lên 12,50%)',
    priority: 1,
  },
  {
    id: 'SUPERIOR',
    itemId: 20081,
    zhName: '精品提质肥',
    enName: 'Superior Fertilizer',
    viName: 'Phân Thượng Hạng',
    baseWeight: 2500,
    extraWeight: 2000,
    condSummaryZh: '隐藏门槛：氮 N ≥ 8 且 钾 K ≥ 2 → 额外 +20%（优先级最高）',
    condSummaryEn: 'Hidden threshold: N ≥ 8 & K ≥ 2 → extra +20% (highest priority)',
    condSummaryVi: 'Ngưỡng ẩn: N ≥ 8 và K ≥ 2 → cộng thêm +20% (ưu tiên cao nhất)',
    effectZh: '品质分 +100，是满浇水时把果王/金色 3 星概率从 4% 翻倍至 8% 的唯一手段（出紫率升至 16.3%）',
    effectEn: '+100 quality score—the only way to double King/Gold 3-star chance from 4% to 8% when watered (also raises Purple rate to 16.3%)',
    effectVi: '+100 điểm phẩm chất — cách duy nhất tăng gấp đôi tỷ lệ Quả Vua / 3 sao Vàng từ 4% lên 8% khi tưới đủ nước (đồng thời nâng tỷ lệ Tím lên 16,3%)',
    pitfallZh: '每茬仅可施 1 次肥；好友浇水仅拉升无肥紫率（4.17%→12.50%）而不提高果王率；另须防虫害（生虫扣 50 分会让果王率从 8% 腰斩回 4%）',
    pitfallEn: 'Only 1 fertilizer per crop cycle; friend watering boosts unfertilized Purple rate (4.17%→12.50%) but not King rate; avoid pests (-50 score halves King rate back from 8% to 4%)',
    pitfallVi: 'Mỗi lứa chỉ bón 1 lần; bạn bè tưới nước chỉ tăng tỷ lệ Tím khi không bón phân (4,17%→12,50%), không tăng tỷ lệ Quả Vua; tránh sâu bệnh (bị sâu trừ 50 điểm sẽ giảm nửa tỷ lệ Quả Vua từ 8% về 4%)',
    priority: 3,
  },
  {
    id: 'FASTER',
    itemId: 20082,
    zhName: '速生促根肥',
    enName: 'Fast-Grow Fertilizer',
    viName: 'Phân Mau Lớn',
    baseWeight: 2500,
    extraWeight: 2000,
    condSummaryZh: '隐藏门槛：磷 P ≥ 6 且 钾 K ≥ 2 → 额外 +20%（仅未触发提质时生效）',
    condSummaryEn: 'Hidden threshold: P ≥ 6 & K ≥ 2 → extra +20% (when Superior threshold is not triggered)',
    condSummaryVi: 'Ngưỡng ẩn: P ≥ 6 và K ≥ 2 → cộng thêm +20% (chỉ kích hoạt khi chưa chạm ngưỡng Thượng Hạng)',
    effectZh: '将 2 日熟作物单茬成熟周期从 2 天缩至 1 天，并自动补齐跳过那一天的 1000 品质分',
    effectEn: 'Cuts a 2-day crop round from 2 days to 1 day and compensates +1000 quality score',
    effectVi: 'Rút ngắn một lứa cây 2 ngày từ 2 ngày xuống 1 ngày và tự động bù +1000 điểm phẩm chất',
    pitfallZh: '对 5 种单日熟作物（小麦/水稻/辣椒/大蒜/火龙果）无效；冲果王切勿使用：2 日熟施用后无法再叠提质肥，品质分锁死 2000，令果王率从 8% 腰斩回 4% 并破坏错峰轮作',
    pitfallEn: 'No effect on 1-day crops (Wheat, Rice, Chili, Garlic, Pitaya). Do NOT use for King runs: on 2-day crops it blocks Superior Fertilizer, locking quality score at 2000—halving King rate from 8% to 4% and breaking staggered rotations',
    pitfallVi: 'Không tác dụng với 5 cây 1 ngày (Lúa Mì, Lúa Nước, Ớt, Tỏi, Thanh Long). Không dùng khi săn Quả Vua: trên cây 2 ngày sẽ không bón chồng Phân Thượng Hạng được, khóa điểm phẩm chất ở 2000 khiến tỷ lệ Quả Vua giảm một nửa từ 8% xuống 4% và phá nhịp luân canh lệch ngày',
    priority: 2,
  },
];

export type MaterialRank = 0 | 1 | 2 | 3;

export interface FertilizerMaterialDef {
  id: string;
  zhName: string;
  enName: string;
  viName: string;
  examplesZh: string;
  examplesEn: string;
  examplesVi: string;
  /** 按品质 0=普通 / 1=良 / 2=特优(紫) / 3=特等(金) 的 N, P, K 贡献 */
  nByRank: readonly [number, number, number, number];
  pByRank: readonly [number, number, number, number];
  kByRank: readonly [number, number, number, number];
  /** 按品质 0..3 的产出数量分 */
  scoreByRank: readonly [number, number, number, number];
  /** 是否推荐作为低成本边角料 */
  budgetFriendly: boolean;
}

/** 核验自 BFertilizerNPKCfg (vt=460) & BFertilizerNumScoreCfg (vt=462) */
export const FERTILIZER_MATERIALS: readonly FertilizerMaterialDef[] = [
  {
    id: 'withered',
    zhName: '枯萎苗 / 神秘菜肴',
    enName: 'Withered Seedling / Mystery Dish',
    viName: 'Cây héo / Món ăn bí ẩn',
    examplesZh: '多茬作物收 3 茬后的枯萎苗（N/P/K 全 +5 神级万能料！）',
    examplesEn: 'Withered seedlings after 3 harvests (+5 N, +5 P, +5 K each!)',
    examplesVi: 'Cây héo sau 3 lượt thu hoạch (+5 N, +5 P, +5 K mỗi cây — nguyên liệu đa năng cực hời!)',
    nByRank: [5, 5, 5, 5],
    pByRank: [5, 5, 5, 5],
    kByRank: [5, 5, 5, 5],
    scoreByRank: [3, 3, 10, 15],
    budgetFriendly: true,
  },
  {
    id: 'grass',
    zhName: '杂草 / 野草',
    enName: 'Weeds / Grass',
    viName: 'Cỏ dại',
    examplesZh: '星球杂草、缇卡除草箱每日领草（补钾 K 最便宜！）',
    examplesEn: 'Island weeds & Tika weeding box (cheapest source of K!)',
    examplesVi: 'Cỏ dại trên hành tinh & thùng nhổ cỏ của Tika mỗi ngày (nguồn K rẻ nhất!)',
    nByRank: [0, 0, 0, 0],
    pByRank: [0, 0, 0, 0],
    kByRank: [0.5, 1, 2, 5],
    scoreByRank: [0.5, 1, 2, 5],
    budgetFriendly: true,
  },
  {
    id: 'bush',
    zhName: '灌木',
    enName: 'Shrub / Bush',
    viName: 'Bụi cây',
    examplesZh: '各类灌木植株（提供钾 K，且数量分比杂草高 4 倍）',
    examplesEn: 'Bushes (provides K with 4× higher quantity score than weeds)',
    examplesVi: 'Các loại bụi cây (cung cấp K với điểm sản lượng cao gấp 4 lần cỏ dại)',
    nByRank: [0, 0, 0, 0],
    pByRank: [0, 0, 0, 0],
    kByRank: [0.5, 1, 2, 5],
    scoreByRank: [2, 3, 10, 20],
    budgetFriendly: true,
  },
  {
    id: 'tree',
    zhName: '树木',
    enName: 'Tree',
    viName: 'Cây gỗ',
    examplesZh: '普通果树/树苗（高钾 K 原料）',
    examplesEn: 'Trees / saplings (high K source)',
    examplesVi: 'Cây ăn quả / cây giống thường (nguyên liệu giàu K)',
    nByRank: [0, 0, 0, 0],
    pByRank: [0, 0, 0, 0],
    kByRank: [1, 2, 5, 10],
    scoreByRank: [2, 3, 10, 20],
    budgetFriendly: false,
  },
  {
    id: 'crop_fruit',
    zhName: '作物果实 / 水果',
    enName: 'Crop Fruit / Orchard Fruit',
    viName: 'Nông sản / Trái cây',
    examplesZh: '瘦小/普通作物、树上摇下的苹果/李子/芒果（高氮 N）',
    examplesEn: 'Crops & tree fruits like Apple/Plum/Mango (high N)',
    examplesVi: 'Nông sản nhỏ còm/thường, Táo/Mận/Xoài rung từ cây (giàu N)',
    nByRank: [1, 2, 5, 10],
    pByRank: [0, 0, 0, 0],
    kByRank: [0, 0, 0, 0],
    scoreByRank: [1, 5, 20, 30],
    budgetFriendly: true,
  },
  {
    id: 'mushroom',
    zhName: '蘑菇',
    enName: 'Mushroom',
    viName: 'Nấm',
    examplesZh: '野外采集的各类蘑菇（高氮 N）',
    examplesEn: 'Foraged mushrooms (high N)',
    examplesVi: 'Các loại nấm hái ngoài tự nhiên (giàu N)',
    nByRank: [1, 2, 5, 10],
    pByRank: [0, 0, 0, 0],
    kByRank: [0, 0, 0, 0],
    scoreByRank: [1, 2, 10, 30],
    budgetFriendly: true,
  },
  {
    id: 'wood_flower_ore',
    zhName: '木材 / 花朵 / 矿产',
    enName: 'Wood / Flower / Ore',
    viName: 'Gỗ / Hoa / Khoáng sản',
    examplesZh: '碎木、多余普通花朵、常见石料（低氮 N 凑分）',
    examplesEn: 'Wood, surplus flowers, basic ores (light N filler)',
    examplesVi: 'Gỗ vụn, hoa thường dư, đá thường (bù điểm, ít N)',
    nByRank: [0.5, 1, 2, 5],
    pByRank: [0, 0, 0, 0],
    kByRank: [0, 0, 0, 0],
    scoreByRank: [1, 2, 3, 5],
    budgetFriendly: true,
  },
  {
    id: 'resin',
    zhName: '树胶',
    enName: 'Tree Resin',
    viName: 'Nhựa cây',
    examplesZh: '敲树掉落的树胶（低氮 N 但数量分极高）',
    examplesEn: 'Resin from trees (light N, high quantity score)',
    examplesVi: 'Nhựa rơi khi chặt cây (ít N nhưng điểm sản lượng rất cao)',
    nByRank: [0.5, 1, 2, 5],
    pByRank: [0, 0, 0, 0],
    kByRank: [0, 0, 0, 0],
    scoreByRank: [3, 5, 15, 30],
    budgetFriendly: true,
  },
  {
    id: 'fish_bug_sea',
    zhName: '鱼类 / 昆虫 / 赶海生物',
    enName: 'Fish / Bug / Coastal Creature',
    viName: 'Cá / Côn trùng / Sinh vật bờ biển',
    examplesZh: '多余低星鱼、甲虫、螃蟹贝类（最高磷 P + 高数量分）',
    examplesEn: 'Surplus low-star fish, insects, coastal catches (highest P & score)',
    examplesVi: 'Cá sao thấp, côn trùng, cua sò dư (giàu P nhất + điểm sản lượng cao)',
    nByRank: [0, 0, 0, 0],
    pByRank: [2, 4, 10, 15],
    kByRank: [0, 0, 0, 0],
    scoreByRank: [3, 5, 15, 30],
    budgetFriendly: true,
  },
  {
    id: 'beach_shell',
    zhName: '沙滩拾取物（贝壳等）',
    enName: 'Beach Shells / Pickups',
    viName: 'Vật phẩm nhặt bãi biển (Vỏ sò...)',
    examplesZh: '海边随手捡的贝壳/海星（零成本补磷 P）',
    examplesEn: 'Free beach shells & pickups (zero-cost P filler)',
    examplesVi: 'Vỏ sò, sao biển nhặt miễn phí ven bờ (bù P không tốn phí)',
    nByRank: [0, 0, 0, 0],
    pByRank: [0.5, 1, 2, 5],
    kByRank: [0, 0, 0, 0],
    scoreByRank: [1, 2, 3, 5],
    budgetFriendly: true,
  },
];

export interface FertilizerTier {
  scoreBar: number;
  bags: number;
  minutes: number;
}

/** 根据种植等级（1~12 级，对应表内 lv=1..13）返回阶梯产出档位表（核验自 BFertilizerNumScoreMapCfg & BFertilizerTimeCfg） */
export function getFertilizerTiersForLevel(plantingLevel: number): FertilizerTier[] {
  const lv = Math.max(1, Math.min(12, Math.floor(plantingLevel)));
  const maxBags = PLANTING_LEVELS[lv - 1]?.maxFertilizerBags ?? 15;
  const tiers: FertilizerTier[] = [{ scoreBar: 0, bags: 2, minutes: 160 }];
  // Lv 1-2 首档门槛 10 分 -> 10 袋；Lv 3+ 降为 7 分 -> 10 袋（核验自 BFertilizerNumScoreMapCfg）
  tiers.push({ scoreBar: lv >= 3 ? 7 : 10, bags: 10, minutes: 160 });
  for (let bags = 15; bags <= maxBags; bags += 5) {
    tiers.push({
      scoreBar: bags,
      bags,
      minutes: bags * 16,
    });
  }
  return tiers;
}

export interface FertilizerInputItem {
  materialId: string;
  rank: MaterialRank;
  count: number;
}

/** 氮、磷、钾要到多少，才更可能出想要的那种：氮和钾够了是精品提质肥，磷和钾够了是速生促根肥 */
export const NPK_NEEDED = { N: 8, P: 6, K: 2 } as const;

/** 单次堆肥桶最多可投入的材料总数 */
export const MAX_FERTILIZER_INPUT_ITEMS = 50;

export interface FertilizerBlendEvaluation {
  totalItems: number;
  exceedsItemLimit: boolean;
  totalN: number;
  totalP: number;
  totalK: number;
  totalScore: number;
  outputBags: number;
  currentTierBar: number;
  overflowScore: number;
  nextTier: FertilizerTier | null;
  pointsToNextTier: number;
  fermentMinutes: number;
  triggeredBonus: 'SUPERIOR' | 'FASTER' | 'NONE';
  probabilities: Record<FertilizerId, number>;
}

/** 精确计算肥料桶投料的 N-P-K、产出袋数、溢出浪费分、发酵时间与 3 种肥料概率 */
export function evaluateFertilizerBlend(
  plantingLevel: number,
  inputs: ReadonlyArray<FertilizerInputItem>,
): FertilizerBlendEvaluation {
  let totalItems = 0;
  let totalN = 0;
  let totalP = 0;
  let totalK = 0;
  let totalScore = 0;

  for (const item of inputs) {
    if (item.count <= 0) continue;
    const mat = FERTILIZER_MATERIALS.find((m) => m.id === item.materialId);
    if (!mat) continue;
    const r = Math.max(0, Math.min(3, Math.floor(item.rank))) as MaterialRank;
    totalItems += item.count;
    totalN += mat.nByRank[r] * item.count;
    totalP += mat.pByRank[r] * item.count;
    totalK += mat.kByRank[r] * item.count;
    totalScore += mat.scoreByRank[r] * item.count;
  }

  const tiers = getFertilizerTiersForLevel(plantingLevel);
  let matched = tiers[0];
  let nextTier: FertilizerTier | null = null;
  for (let i = 0; i < tiers.length; i++) {
    if (totalScore >= tiers[i].scoreBar) {
      matched = tiers[i];
      nextTier = tiers[i + 1] ?? null;
    } else {
      break;
    }
  }

  // 核验自 BFertilizerTypeCfg：
  // 精品提质肥 (prio=3): N >= 8 && K >= 2 -> +2000 权重
  // 速生促根肥 (prio=2): P >= 6 && K >= 2 -> +2000 权重（优先级低于提质肥）
  const hitSuperior = totalN >= NPK_NEEDED.N && totalK >= NPK_NEEDED.K;
  const hitFaster = !hitSuperior && totalP >= NPK_NEEDED.P && totalK >= NPK_NEEDED.K;
  const triggeredBonus: 'SUPERIOR' | 'FASTER' | 'NONE' = hitSuperior
    ? 'SUPERIOR'
    : hitFaster
      ? 'FASTER'
      : 'NONE';

  const wProlific = 5000;
  const wSuperior = 2500 + (hitSuperior ? 2000 : 0);
  const wFaster = 2500 + (hitFaster ? 2000 : 0);
  const wSum = wProlific + wSuperior + wFaster;

  return {
    totalItems,
    exceedsItemLimit: totalItems > MAX_FERTILIZER_INPUT_ITEMS,
    totalN: Math.round(totalN * 10) / 10,
    totalP: Math.round(totalP * 10) / 10,
    totalK: Math.round(totalK * 10) / 10,
    totalScore: Math.round(totalScore * 10) / 10,
    outputBags: totalItems > 0 ? matched.bags : 0,
    currentTierBar: matched.scoreBar,
    overflowScore: totalItems > 0 ? Math.max(0, Math.round((totalScore - matched.scoreBar) * 10) / 10) : 0,
    nextTier,
    pointsToNextTier: nextTier
      ? Math.max(0, Math.round((nextTier.scoreBar - totalScore) * 10) / 10)
      : 0,
    fermentMinutes: totalItems > 0 ? matched.minutes : 0,
    triggeredBonus,
    probabilities: {
      PROLIFIC: wProlific / wSum,
      SUPERIOR: wSuperior / wSum,
      FASTER: wFaster / wSum,
    },
  };
}

export interface RecommendedFertilizerCombo {
  id: string;
  titleKey: string;
  noteKey: string;
  titleZh: string;
  titleEn: string;
  titleVi: string;
  noteZh: string;
  noteEn: string;
  noteVi: string;
  items: FertilizerInputItem[];
  evalResult: FertilizerBlendEvaluation;
}

/** 针对目标肥料与目标档位袋数，生成低成本配肥方案，并计算实际产量和溢出分 */
export function recommendFertilizerCombos(
  plantingLevel: number,
  targetFertilizer: FertilizerId,
  targetBags: number,
): RecommendedFertilizerCombo[] {
  const tiers = getFertilizerTiersForLevel(plantingLevel);
  const chosenTier =
    tiers.find((t) => t.bags === targetBags) ?? tiers[Math.min(2, tiers.length - 1)];
  // Keep the established inclusive tier model; add headroom only to suggested inputs.
  const bar = chosenTier.scoreBar > 0 ? chosenTier.scoreBar + 1 : 0;
  const combos: RecommendedFertilizerCombo[] = [];

  const pushCombo = (
    id: string,
    titleKey: string,
    noteKey: string,
    titleZh: string,
    titleEn: string,
    titleVi: string,
    noteZh: string,
    noteEn: string,
    noteVi: string,
    items: FertilizerInputItem[],
  ) => {
    const clean = items.filter((it) => it.count > 0);
    combos.push({
      id,
      titleKey,
      noteKey,
      titleZh,
      titleEn,
      titleVi,
      noteZh,
      noteEn,
      noteVi,
      items: clean,
      evalResult: evaluateFertilizerBlend(plantingLevel, clean),
    });
  };

  if (targetFertilizer === 'SUPERIOR') {
    // 方案 A：枯萎苗万能法（2 棵枯萎苗直接 N=10, K=10, 分=6，再用作物精准补齐分数且总数 ≤ 50）
    const witheredCnt = 2;
    const remSlotsA = MAX_FERTILIZER_INPUT_ITEMS - witheredCnt;
    const remA = Math.max(0, bar - witheredCnt * 3);
    const rank1CropsA = remA > remSlotsA ? Math.ceil((remA - remSlotsA) / 4) : 0;
    const normalCropsA = Math.max(0, Math.ceil(remA - rank1CropsA * 5));
    pushCombo(
      'sup-withered',
      'supWithered',
      rank1CropsA > 0 ? 'supWitheredNoteCapped' : 'supWitheredNote',
      '枯萎苗万能省心法',
      'Withered Seedling Combo',
      'Phối Cây héo siêu tiện',
      rank1CropsA > 0
        ? '2 棵枯萎苗直接拉满 N=10 & K=10（触发提质 +20%），高档位自动混入少量良品质果实以控制在 50 个材料上限内。'
        : '2 棵枯萎苗直接拉满 N=10 & K=10（触发提质 +20%），可用普通作物补分。',
      rank1CropsA > 0
        ? '2 Withered Seedlings give N=10 & K=10 (+20% Superior), mixing in a few Good-quality fruits to stay within the 50-item limit.'
        : '2 Withered Seedlings give N=10 & K=10 (+20% Superior), then use basic crops to raise the score.',
      rank1CropsA > 0
        ? '2 cây héo cho sẵn N=10 & K=10 (+20% Phân Thượng Hạng), mốc cao tự động thêm ít nông sản phẩm chất Tốt để giữ trong giới hạn 50 nguyên liệu.'
        : '2 cây héo cho sẵn N=10 & K=10 (kích hoạt +20% Phân Thượng Hạng), sau đó bù điểm bằng nông sản thường.',
      [
        { materialId: 'withered', rank: 0, count: witheredCnt },
        { materialId: 'crop_fruit', rank: 1, count: rank1CropsA },
        { materialId: 'crop_fruit', rank: 0, count: normalCropsA },
      ],
    );

    // 方案 B：纯普通品质零稀有料（8 普通作物 N=8 + 4 杂草 K=2 -> 总分 10，剩余优先普通作物，超 50 格时用普通树胶 3 分/个压件数）
    const baseCrops = 8;
    const baseWeeds = 4;
    const remSlotsB = MAX_FERTILIZER_INPUT_ITEMS - baseCrops - baseWeeds;
    const remB = Math.max(0, bar - (baseCrops * 1 + baseWeeds * 0.5));
    const resinB = remB > remSlotsB ? Math.ceil((remB - remSlotsB) / 2) : 0;
    const extraCropsB = Math.max(0, Math.ceil(remB - resinB * 3));
    pushCombo(
      'sup-crop-weed',
      resinB > 0 ? 'supCropWeedResin' : 'supCropWeed',
      resinB > 0 ? 'supCropWeedResinNote' : 'supCropWeedNote',
      resinB > 0 ? '普通果实 + 树胶 + 杂草零稀有料' : '普通果实 + 杂草零稀有料',
      resinB > 0 ? 'Basic Fruit + Resin + Weeds' : 'Basic Fruit + Weeds',
      resinB > 0 ? 'Nông sản thường + Nhựa cây + Cỏ dại' : 'Nông sản thường + Cỏ dại',
      resinB > 0
        ? '8 个普通果实（N=8）配 4 棵杂草（K=2）起手，高档位改用普通树胶（3 分/个）补分，零稀有且严守 50 个投料上限。'
        : '8 个普通作物/果树水果凑齐 N=8，配 4 棵杂草（缇卡除草箱白嫖）凑齐 K=2，刚好 10 分起手！',
      resinB > 0
        ? '8 basic fruits (N=8) + 4 weeds (K=2), topped up with basic tree resin (3 pts each) to stay within the 50-item cap.'
        : '8 basic fruits (N=8) + 4 weeds (K=2) hit the exact +20% threshold at 10 score.',
      resinB > 0
        ? '8 nông sản thường (N=8) + 4 cỏ dại (K=2) khởi đầu, mốc cao bổ sung nhựa cây thường (3 điểm/cái), không tốn đồ hiếm và giữ trong giới hạn 50 nguyên liệu.'
        : '8 nông sản/trái cây thường (N=8) + 4 cỏ dại từ thùng nhổ cỏ của Tika (K=2), chạm đúng ngưỡng +20% ở mốc 10 điểm.',
      [
        { materialId: 'crop_fruit', rank: 0, count: baseCrops + extraCropsB },
        { materialId: 'resin', rank: 0, count: resinB },
        { materialId: 'grass', rank: 0, count: baseWeeds },
      ],
    );

    // 方案 C：良品质作物提速凑大档（适合 25~75 袋高档位，减少点击次数）
    if (bar >= 15) {
      const rank1Crops = Math.max(4, Math.floor((bar - 2) / 5)); // 4 个良作物 N=8, 分=20
      const remC = Math.max(0, bar - (rank1Crops * 5 + 4 * 0.5));
      pushCombo(
        'sup-rank1',
        'supRank1',
        'supRank1Note',
        '良品质果实少次大档法',
        'Good-Quality Bulk Combo',
        'Nông sản Tốt ủ nhanh mốc lớn',
        '良品质果实每颗给 N=2 且计 5 分，4 颗即可达标 N=8，搭配 4 棵杂草迅速凑齐大档位。',
        'Rank-1 fruits give N=2 and 5 score each; 4 fruits + 4 weeds quickly fill high tiers.',
        'Mỗi nông sản phẩm chất Tốt cho N=2 và 5 điểm; 4 quả + 4 cỏ dại giúp đạt nhanh các mốc sản lượng lớn.',
        [
          { materialId: 'crop_fruit', rank: 1, count: rank1Crops },
          { materialId: 'grass', rank: 0, count: 4 },
          { materialId: 'wood_flower_ore', rank: 0, count: Math.ceil(remC) },
        ],
      );
    }
  } else if (targetFertilizer === 'FASTER') {
    // 方案 A：低星鱼/昆虫/赶海 + 杂草（3 条普通鱼 P=6, 分=9 + 4 杂草 K=2, 分=2 -> 11 分）
    const fishNeed = 3;
    const weedNeed = 4;
    const remA = Math.max(0, bar - (fishNeed * 3 + weedNeed * 0.5));
    const extraFish = Math.floor(remA / 3);
    const tailShell = Math.ceil(remA - extraFish * 3);
    pushCombo(
      'fast-fish-weed',
      'fastFish',
      'fastFishNote',
      '普通鱼/虫 + 杂草（钓鱼顺手产肥）',
      'Basic Fish/Bugs + Weeds',
      'Cá/Côn trùng thường + Cỏ dại',
      '3 条普通鱼/昆虫/赶海生物凑齐 P=6，配 4 棵杂草凑齐 K=2（不放高氮果实，防止抢走提质优先级）。',
      '3 basic fish/bugs (P=6) + 4 weeds (K=2), avoiding high-N items so Fast-Grow +20% triggers.',
      '3 cá/côn trùng/sinh vật bờ biển thường (P=6) + 4 cỏ dại (K=2); tránh bỏ nguyên liệu giàu N để kích hoạt +20% Phân Mau Lớn.',
      [
        { materialId: 'fish_bug_sea', rank: 0, count: fishNeed + extraFish },
        { materialId: 'grass', rank: 0, count: weedNeed },
        { materialId: 'beach_shell', rank: 0, count: tailShell },
      ],
    );

    // 方案 B：1 棵枯萎苗（N=5,P=5,K=5，不会触发 N>=8！）+ 1 条普通鱼（P=2）-> P=7, K=5, N=5！
    const remB = Math.max(0, bar - (3 + 3));
    const extraFishB = Math.floor(remB / 3);
    const tailShellB = Math.ceil(remB - extraFishB * 3);
    pushCombo(
      'fast-withered-fish',
      'fastWithered',
      'fastWitheredNote',
      '1 枯萎苗 + 普通鱼精准卡阈法',
      '1 Withered + Basic Fish',
      '1 Cây héo + Cá thường căn ngưỡng chuẩn',
      '巧用 1 棵枯萎苗给 N=5/P=5/K=5（卡在 N<8 不误触提质），再补 1 条普通鱼即可 P=7 触发速生 +20%！',
      '1 Withered Seedling (N=5/P=5/K=5, safely below N=8) + 1 basic fish reaches P=7 for +20% Fast-Grow.',
      'Dùng 1 cây héo lấy N=5/P=5/K=5 (giữ N<8 để không kích hoạt nhầm Thượng Hạng), thêm 1 cá thường đạt P=7 cho +20% Phân Mau Lớn.',
      [
        { materialId: 'withered', rank: 0, count: 1 },
        { materialId: 'fish_bug_sea', rank: 0, count: 1 + extraFishB },
        { materialId: 'beach_shell', rank: 0, count: tailShellB },
      ],
    );

    // 方案 C：零成本海滩贝壳 + 杂草（超 50 个材料时以最少量良品质贝壳替代普通贝壳）
    const weedC = 4;
    const maxShellSlots = MAX_FERTILIZER_INPUT_ITEMS - weedC;
    const shellScoreNeed = Math.max(12, Math.ceil(bar - weedC * 0.5));
    const rank1Shells = shellScoreNeed > maxShellSlots ? shellScoreNeed - maxShellSlots : 0;
    const normalShells = Math.max(0, shellScoreNeed - rank1Shells * 2);
    pushCombo(
      'fast-beach',
      'fastBeach',
      rank1Shells > 0 ? 'fastBeachNoteCapped' : 'fastBeachNote',
      '海边拾取贝壳 + 杂草零成本',
      'Free Beach Shells + Weeds',
      'Vỏ sò bãi biển + Cỏ dại (0 chi phí)',
      rank1Shells > 0
        ? '海滩贝壳（P≥6）配 4 棵杂草（K=2），高档位自动以少量良品质贝壳替代以控制在 50 个投料上限内。'
        : '12 个海滩贝壳（P=6）配 4 棵杂草（K=2），全程免费捡垃圾即可触发速生 +20%。',
      rank1Shells > 0
        ? 'Beach shells (P≥6) + 4 weeds (K=2), substituting a few Good-quality shells to stay within the 50-item cap.'
        : '12 beach shells (P=6) + 4 weeds (K=2) trigger +20% Fast-Grow at zero cost.',
      rank1Shells > 0
        ? 'Vỏ sò bãi biển (P≥6) + 4 cỏ dại (K=2), mốc cao tự động thay một ít vỏ sò phẩm chất Tốt để giữ trong giới hạn 50 nguyên liệu.'
        : '12 vỏ sò bãi biển (P=6) + 4 cỏ dại (K=2), kích hoạt +20% Phân Mau Lớn hoàn toàn miễn phí.',
      [
        { materialId: 'beach_shell', rank: 1, count: rank1Shells },
        { materialId: 'beach_shell', rank: 0, count: normalShells },
        { materialId: 'grass', rank: 0, count: weedC },
      ],
    );
  } else {
    // 硕果累累肥：避免触发提质(N>=8&K>=2)和速生(P>=6&K>=2)，即可稳拿 50% 最高基础占比
    const scoreNeed = Math.max(1, Math.ceil(bar));
    const rank1Wood = scoreNeed > MAX_FERTILIZER_INPUT_ITEMS ? scoreNeed - MAX_FERTILIZER_INPUT_ITEMS : 0;
    const normalWood = Math.max(0, scoreNeed - rank1Wood * 2);
    pushCombo(
      'prolific-wood',
      'prolificWood',
      rank1Wood > 0 ? 'prolificWoodNoteCapped' : 'prolificWoodNote',
      '碎木/普通花朵纯凑分法',
      'Wood / Flowers Only (Zero K)',
      'Chỉ dùng Gỗ / Hoa (không thêm K)',
      rank1Wood > 0
        ? '不混入 K≥2 的草木，稳享 50% 硕果基础占比；超过 50 分时自动以少量良品质木材/花朵替换以严守 50 个材料上限。'
        : '不混入 K≥2 的草木，直接用普通碎木、多余花朵或普通作物凑满分数，稳享 50% 硕果基础占比。',
      rank1Wood > 0
        ? 'Keep K=0 for Prolific’s 50% base share, swapping in Good-quality wood/flowers above 50 score to stay within the 50-item cap.'
        : 'Avoid adding K≥2 so neither bonus dilutes Prolific’s 50% base share; use wood or flowers to raise the score.',
      rank1Wood > 0
        ? 'Giữ K=0 để bảo toàn 50% tỷ lệ Phân Năng Suất; khi vượt 50 điểm tự động thay một ít gỗ/hoa phẩm chất Tốt để giữ trong giới hạn 50 nguyên liệu.'
        : 'Tránh thêm K≥2 để không làm loãng tỷ lệ cơ bản 50% của Phân Năng Suất; dùng gỗ vụn hoặc hoa dư để đủ điểm.',
      [
        { materialId: 'wood_flower_ore', rank: 1, count: rank1Wood },
        { materialId: 'wood_flower_ore', rank: 0, count: normalWood },
      ],
    );

    if (bar >= 15) {
      const resinCnt = Math.floor(bar / 3);
      const tailWood = Math.max(0, Math.ceil(bar - resinCnt * 3));
      pushCombo(
        'prolific-resin',
        'prolificResin',
        'prolificResinNote',
        '普通树胶 + 碎木少件省心法',
        'Basic Resin + Wood (Low Count)',
        'Nhựa cây thường + Gỗ vụn (ít nguyên liệu)',
        '普通树胶每份计 3 分且 K=0，全程纯普通料即可用不到 30 个材料轻松凑满高档位，稳享 50% 硕果占比。',
        'Basic tree resin gives 3 score with K=0, reaching high tiers in under 30 normal items while keeping 50% Prolific share.',
        'Nhựa cây thường cho 3 điểm/cái và K=0, chỉ dùng nguyên liệu thường dưới 30 món vẫn đạt mốc cao và giữ trọn 50% Phân Năng Suất.',
        [
          { materialId: 'resin', rank: 0, count: resinCnt },
          { materialId: 'wood_flower_ore', rank: 0, count: tailWood },
        ],
      );
    }

    // 纯草木法：N=0 & P=0 绝不触发提质或速生；50 棵普通杂草最多 25 分，超过时自动混入普通灌木（2 分/棵）控在 50 件内
    const maxWeedOnlyScore = MAX_FERTILIZER_INPUT_ITEMS * 0.5;
    if (bar <= maxWeedOnlyScore) {
      const weedsOnly = Math.max(2, Math.ceil(bar / 0.5));
      pushCombo(
        'prolific-weed-only',
        'prolificWeed',
        'prolificWeedNote',
        '纯杂草清空除草箱法',
        'Pure Weeds (Clear Weeding Box)',
        'Thuần Cỏ dại (xả thùng nhổ cỏ)',
        '纯投入杂草（N=0, P=0）绝不触发另外两种肥的加权，顺手消化缇卡除草箱存货。',
        'Pure weeds keep N=0 and P=0 so Prolific stays at 50% while draining Tika’s weeding box.',
        'Chỉ bỏ cỏ dại (N=0, P=0) để giữ trọn 50% Phân Năng Suất, tiện dọn tồn kho thùng nhổ cỏ của Tika.',
        [{ materialId: 'grass', rank: 0, count: weedsOnly }],
      );
    } else {
      const bushCnt = Math.ceil((2 * bar - MAX_FERTILIZER_INPUT_ITEMS) / 3);
      const weedCnt = Math.max(0, Math.ceil((bar - bushCnt * 2) / 0.5));
      pushCombo(
        'prolific-weed-only',
        'prolificBush',
        'prolificBushNote',
        '灌木 + 杂草纯草木凑档法',
        'Bushes + Weeds (N=0, P=0)',
        'Bụi cây + Cỏ dại (N=0, P=0)',
        '50 棵普通杂草最多凑 25 分；高档位搭配普通灌木（2 分/棵）消化除草箱存货，同样 N=0/P=0 且严守 50 个上限。',
        '50 basic weeds cap at 25 score; pairing them with basic bushes (2 pts each) keeps N=0/P=0 within the 50-item cap.',
        '50 cỏ dại thường tối đa đạt 25 điểm; mốc cao phối thêm bụi cây thường (2 điểm/cây) vẫn giữ N=0/P=0 và không vượt giới hạn 50 nguyên liệu.',
        [
          { materialId: 'bush', rank: 0, count: bushCnt },
          { materialId: 'grass', rank: 0, count: weedCnt },
        ],
      );
    }
  }

  return combos.sort((a, b) => {
    const distance = (result: FertilizerBlendEvaluation) =>
      Math.abs(result.outputBags - chosenTier.bags);
    return Number(a.evalResult.exceedsItemLimit) - Number(b.evalResult.exceedsItemLimit)
      || distance(a.evalResult) - distance(b.evalResult)
      || a.evalResult.overflowScore - b.evalResult.overflowScore;
  });
}

export interface FertilizerDeadlineStatus {
  /** 距离截止时间还有多少分钟（已过期则为 0） */
  availableMinutes: number;
  /** 预计完成时刻（当天分钟数 0-1439） */
  finishMinuteOfDay: number;
  /** 预计完成时刻 HH:MM */
  finishClock: string;
  finishDay: 'today' | 'tomorrow';
  /** 是否能赶在截止时间前完成 */
  fits: boolean;
  /** 超过截止时间多少分钟（能按时完成时为 0） */
  overMinutes: number;
}

/** 解析 HH:MM 为当天分钟数，非法输入返回 null */
export function parseClockMinutes(value: string): number | null {
  const match = /^(\d{1,2}):(\d{2})$/.exec(value.trim());
  if (!match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours < 0 || hours > 23 || minutes < 0 || minutes > 59) return null;
  return hours * 60 + minutes;
}

/** 把当天分钟数格式化为 HH:MM（跨天自动回绕） */
export function formatClockMinutes(minutes: number): string {
  const normalized = ((Math.round(minutes) % 1440) + 1440) % 1440;
  return `${String(Math.floor(normalized / 60)).padStart(2, '0')}:${String(normalized % 60).padStart(2, '0')}`;
}

/** 仅传时分时取下一次；明确选择日期后，截止时刻不再随当前时间向后滚动。 */
export function minutesUntilDeadline(now: Date, deadline: string | Date): number | null {
  if (deadline instanceof Date) {
    if (!Number.isFinite(deadline.getTime())) return null;
    const start = new Date(now);
    start.setSeconds(0, 0);
    return Math.max(0, Math.floor((deadline.getTime() - start.getTime()) / 60000));
  }
  const deadlineMinutes = parseClockMinutes(deadline);
  if (deadlineMinutes === null) return null;
  const nowMinutes = now.getHours() * 60 + now.getMinutes();
  const diff = deadlineMinutes - nowMinutes;
  return diff > 0 ? diff : diff + 1440;
}

/** 评估从 now 开始发酵 fermentMinutes 分钟能否在 deadline 前完成 */
export function evaluateFertilizerDeadline(
  now: Date,
  deadline: string | Date,
  fermentMinutes: number,
): FertilizerDeadlineStatus | null {
  const availableMinutes = minutesUntilDeadline(now, deadline);
  if (availableMinutes === null) return null;
  const finish = new Date(now.getTime() + Math.max(0, fermentMinutes) * 60_000);
  const finishMinuteOfDay = finish.getHours() * 60 + finish.getMinutes();
  return {
    availableMinutes,
    finishDay: finish.toDateString() === now.toDateString() ? 'today' : 'tomorrow',
    finishMinuteOfDay,
    finishClock: formatClockMinutes(finishMinuteOfDay),
    fits: fermentMinutes <= availableMinutes,
    overMinutes: Math.max(0, fermentMinutes - availableMinutes),
  };
}

export interface FertilizerTierDeadline extends FertilizerTier {
  status: FertilizerDeadlineStatus;
}

/** 返回当前种植等级全部档位，并附带按 now/deadline 计算的完成时间与是否超时 */
export function getFertilizerTiersWithDeadline(
  plantingLevel: number,
  now: Date,
  deadline: string | Date,
): FertilizerTierDeadline[] {
  return getFertilizerTiersForLevel(plantingLevel)
    .map((tier) => {
      const status = evaluateFertilizerDeadline(now, deadline, tier.minutes);
      return status ? { ...tier, status } : null;
    })
    .filter((tier): tier is FertilizerTierDeadline => tier !== null);
}

/** 在截止前能完成的最高档位；一个都赶不上时返回 null */
export function pickTierForDeadline(tiers: readonly FertilizerTierDeadline[]): FertilizerTierDeadline | null {
  return tiers.reduce<FertilizerTierDeadline | null>((best, tier) =>
    tier.status.fits && (!best || tier.bags > best.bags) ? tier : best, null);
}
