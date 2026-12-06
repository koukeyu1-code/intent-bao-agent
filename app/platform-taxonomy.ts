export type PlatformTaxonomyStatus = "active" | "pending" | "inactive";

export interface PlatformTaxonomyValue {
  id: string;
  name: string;
  code?: string;
  status?: PlatformTaxonomyStatus;
  sortOrder?: number;
}

export interface PlatformTaxonomyLevel {
  id: string;
  level: 2 | 3;
  name: string;
  values: PlatformTaxonomyValue[];
}

export interface PlatformTaxonomyLeaf {
  id: string;
  displayName: string;
  level2ValueId: string;
  level3ValueId: string;
  status?: PlatformTaxonomyStatus;
}

export interface TechnologyPlatformTaxonomy {
  id: string;
  name: string;
  code?: string;
  status?: PlatformTaxonomyStatus;
  levels: PlatformTaxonomyLevel[];
  leaves?: PlatformTaxonomyLeaf[];
}

export interface PlatformTaxonomy {
  revision?: string | number;
  technologies: TechnologyPlatformTaxonomy[];
}

export interface PlatformCascadeSelection {
  technologyId?: string;
  level2ValueId?: string;
  level3ValueId?: string;
}

export interface PlatformCascadeOption {
  value: string;
  label: string;
}

export interface PlatformCascadeModel {
  selection: PlatformCascadeSelection;
  technology?: TechnologyPlatformTaxonomy;
  level2?: PlatformTaxonomyLevel;
  level3?: PlatformTaxonomyLevel;
  technologyOptions: PlatformCascadeOption[];
  level2Options: PlatformCascadeOption[];
  level3Options: PlatformCascadeOption[];
  matchingLeaves: PlatformTaxonomyLeaf[];
  isExactLeaf: boolean;
}

/**
 * The minimum path fields needed to apply one cascade selection to either the
 * technology view or the competition view. IDs are deliberately used instead
 * of display names so renamed menu content does not change historical matches.
 */
export interface PlatformPathRecord {
  technologyId?: string | null;
  level2ValueId?: string | null;
  level3ValueId?: string | null;
  platformLeafId?: string | null;
}

export interface PlatformMatchOptions {
  /** Excludes competitor rows that have not been mapped to a concrete leaf. */
  requireConcretePlatform?: boolean;
}

const DEFAULT_STATUS: PlatformTaxonomyStatus = "active";

export function isActivePlatformStatus(status?: PlatformTaxonomyStatus) {
  return (status ?? DEFAULT_STATUS) === "active";
}

export function defaultTechnologyId(taxonomy: PlatformTaxonomy) {
  const active = taxonomy.technologies.filter((item) => isActivePlatformStatus(item.status));
  const preferred = active.find((item) =>
    item.code === "MINI_LED_BACKLIGHT" || /^mini\s*led(背光)?$/i.test(item.name.trim()));
  return (preferred ?? active[0])?.id;
}

function compareTaxonomyItems(
  left: { name: string; sortOrder?: number },
  right: { name: string; sortOrder?: number },
) {
  const orderDifference =
    (left.sortOrder ?? Number.MAX_SAFE_INTEGER) -
    (right.sortOrder ?? Number.MAX_SAFE_INTEGER);
  return orderDifference || left.name.localeCompare(right.name, "zh-CN");
}

export function activePlatformValues(level?: PlatformTaxonomyLevel) {
  return (level?.values ?? [])
    .filter((value) => isActivePlatformStatus(value.status))
    .sort(compareTaxonomyItems);
}

export function getPlatformLevel(
  technology: TechnologyPlatformTaxonomy | undefined,
  level: 2 | 3,
) {
  return technology?.levels.find((item) => item.level === level);
}

/** Only legacy menus that omit leaves derive combinations from their values. */
export function getActivePlatformLeaves(
  technology: TechnologyPlatformTaxonomy | undefined,
): PlatformTaxonomyLeaf[] {
  if (!technology || !isActivePlatformStatus(technology.status)) return [];

  const level2Values = activePlatformValues(getPlatformLevel(technology, 2));
  const level3Values = activePlatformValues(getPlatformLevel(technology, 3));
  if (technology.leaves !== undefined) {
    const level2Ids = new Set(level2Values.map((value) => value.id));
    const level3Ids = new Set(level3Values.map((value) => value.id));
    return (technology.leaves ?? []).filter((leaf) =>
      isActivePlatformStatus(leaf.status) &&
      level2Ids.has(leaf.level2ValueId) &&
      level3Ids.has(leaf.level3ValueId),
    );
  }
  return level2Values.flatMap((level2Value) =>
    level3Values.map((level3Value) => ({
      id: `${technology.id}:${level2Value.id}:${level3Value.id}`,
      displayName: `${level2Value.name} ${level3Value.name}`,
      level2ValueId: level2Value.id,
      level3ValueId: level3Value.id,
      status: "active" as const,
    })),
  );
}

const toOption = (item: { id: string; name: string }) =>
  ({ value: item.id, label: item.name });

export function getPlatformCascadeModel(
  taxonomy: PlatformTaxonomy,
  requestedSelection: PlatformCascadeSelection,
  { allowNewContent = false } = {},
): PlatformCascadeModel {
  const technologies = taxonomy.technologies.filter((item) =>
    isActivePlatformStatus(item.status),
  );
  const technology = technologies.find(
    (item) => item.id === requestedSelection.technologyId,
  );
  const level2 = getPlatformLevel(technology, 2);
  const level3 = getPlatformLevel(technology, 3);
  const leaves = getActivePlatformLeaves(technology);

  const level2Ids = new Set(leaves.map((leaf) => leaf.level2ValueId));
  // An active value with no current leaf can still parent a new level-3 proposal.
  const level2Options = activePlatformValues(level2)
    .filter((item) => allowNewContent || level2Ids.has(item.id))
    .map(toOption);
  const level2Id = level2Options.find(
    (item) => item.value === requestedSelection.level2ValueId,
  )?.value;
  const branchLeaves = level2Id
    ? leaves.filter((leaf) => leaf.level2ValueId === level2Id)
    : leaves;
  const level3Ids = new Set(branchLeaves.map((leaf) => leaf.level3ValueId));
  const level3Options = level2Id
    ? activePlatformValues(level3).filter((item) => level3Ids.has(item.id)).map(toOption)
    : [];
  const level3Id = level3Options.find(
    (item) => item.value === requestedSelection.level3ValueId,
  )?.value;
  const matchingLeaves = level3Id
    ? branchLeaves.filter((leaf) => leaf.level3ValueId === level3Id)
    : branchLeaves;

  return {
    selection: {
      ...(technology && { technologyId: technology.id }),
      ...(level2Id && { level2ValueId: level2Id }),
      ...(level3Id && { level3ValueId: level3Id }),
    },
    technology,
    level2,
    level3,
    technologyOptions: technologies.map(toOption),
    level2Options,
    level3Options,
    matchingLeaves,
    isExactLeaf: Boolean(level3Id) && matchingLeaves.length === 1,
  };
}

export function normalizePlatformSelection(
  taxonomy: PlatformTaxonomy,
  selection: PlatformCascadeSelection,
): PlatformCascadeSelection {
  return getPlatformCascadeModel(taxonomy, selection).selection;
}

export function matchesPlatformSelection(
  record: PlatformPathRecord,
  taxonomy: PlatformTaxonomy,
  requestedSelection: PlatformCascadeSelection,
  options: PlatformMatchOptions = {},
) {
  const model = getPlatformCascadeModel(taxonomy, requestedSelection);
  const { selection } = model;
  if (!selection.technologyId) return false;
  if (record.technologyId !== selection.technologyId) return false;

  const leafIds = new Set(model.matchingLeaves.map((leaf) => leaf.id));
  const hasConcreteMapping = Boolean(
    record.platformLeafId && leafIds.has(record.platformLeafId),
  );
  if (options.requireConcretePlatform && !hasConcreteMapping) return false;

  if (
    selection.level2ValueId &&
    record.level2ValueId !== selection.level2ValueId
  ) {
    return false;
  }
  if (
    selection.level3ValueId &&
    record.level3ValueId !== selection.level3ValueId
  ) {
    return false;
  }
  return true;
}
