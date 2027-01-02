/**
 * 按账号的料理记录里有什么：烹饪等级、每道菜的状态、图鉴收集的菜。怎么读和存见 `cookingRecordStore.ts`。
 *
 * 存储在应用数据目录 `config/cuisine/CN/<uid>.json`，还没有识别到游戏账号时用
 * `config/cuisine/default.json`。桌面端、局域网 Web 和智能体扫描读写同一份文件。
 * 食材有几个不在这里，问 `records/inventory`。
 *
 * 这个模块只说记了什么、怎么改。照着它算出来的在上面：一道菜解锁没有、够不够做一份，在 `records/recipeStatus`。
 */
export type RecipeState = 'locked' | 'unlocked';
/** 游戏里的熟练度档位：0 待掌握（还没做过）、1 入门、2 掌握、3 熟练、4 完美（只有已解锁的菜才有） */
export type ProficiencyLevel = 0 | 1 | 2 | 3 | 4;
export type RecordSource = 'manual' | 'scan';

export interface RecipeRecordEntry {
  state: RecipeState;
  proficiency: ProficiencyLevel | null;
  source: RecordSource;
  updated_at: string | null;
}

/** 图鉴里已收集的菜（菜谱 id）：工作台手动勾选或「同步万象收藏」写入；旧记录没有这个字段 */
export interface CollectedRecipes {
  items: string[];
  /** 菜谱 id → 从什么时候起标着；以前版本存的没有 */
  since?: Record<string, string | null>;
  updated_at: string | null;
}

export interface CookingRecord {
  cooking_level: number | null;
  recipes: Record<string, RecipeRecordEntry>;
  /** null 或没有这个字段表示这个账号还没有记录过图鉴收集 */
  collected_recipes?: CollectedRecipes | null;
}

export interface RecipeStateChange {
  state: RecipeState;
  proficiency?: ProficiencyLevel | null;
}

/** 给哪几样改哪几样 */
export interface CookingChanges {
  /** 仅取消扫描开始前已有的收集标记。 */
  unmark_before?: string;
  cooking_level?: number | null;
  /** null 表示删掉这道菜的手动记录，回到按等级推算 */
  recipes?: Record<string, RecipeStateChange | null>;
  /** 勾选或取消图鉴收集：菜谱 id -> 是否已收集 */
  collected_recipes?: Record<string, boolean>;
}
