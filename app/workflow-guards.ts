import {
  getActivePlatformLeaves,
  getPlatformLevel,
  isActivePlatformStatus,
  type PlatformCascadeSelection,
  type PlatformTaxonomy,
  type PlatformTaxonomyLevel,
} from "./platform-taxonomy.ts";
import type { AdoptionStage, Evidence, IntentObservation } from "./types";

export interface SpeakerIdentityDraft {
  alias: string;
  role: string;
  organization: string;
  functionName: string;
}

export interface PlatformDraftInput extends PlatformCascadeSelection {
  level2NewValue?: string;
  level3NewValue?: string;
}

export type UploadState = "待上传" | "上传中" | "已上传" | "失败";

export function uploadProgressLabel(percent?: number): string {
  if (percent === undefined) return "上传中";
  if (percent >= 100) return "等待服务端确认";
  return `上传中 ${percent}%`;
}

const ADOPTION_STAGES = new Set<AdoptionStage>([
  "未明确／未进入",
  "初步了解",
  "内部评估",
  "样品／技术验证",
  "产品项目规划",
  "确认导入",
  "暂停／放弃",
]);

const cleanRequired = (value: string, label: string) => {
  const cleaned = value.trim();
  if (!cleaned) {
    throw new Error(`请补全${label}`);
  }
  return cleaned;
};

export function prepareSpeakerIdentity(
  input: SpeakerIdentityDraft,
): SpeakerIdentityDraft {
  return {
    alias: cleanRequired(input.alias, "姓名／脱敏称呼"),
    role: cleanRequired(input.role, "角色／职务"),
    organization: cleanRequired(input.organization, "组织"),
    functionName: cleanRequired(input.functionName, "客户职能"),
  };
}

export function assertIntentReadyForSave(input: {
  id: string;
  version?: number;
  adoptionStage: string;
}) {
  if (!input.id.trim()) {
    throw new Error("意向编号缺失，请刷新后重试");
  }
  if (!Number.isInteger(input.version) || (input.version ?? 0) < 1) {
    throw new Error("意向版本无效，请刷新后重试");
  }
  if (!ADOPTION_STAGES.has(input.adoptionStage as AdoptionStage)) {
    throw new Error("采用阶段无效，请重新选择");
  }
}

export type IntentConfirmationReview =
  | { mode: "batch" }
  | { mode: "manual"; note: string };

export function intentConfirmationRisks(
  intent: Pick<IntentObservation, "confidence" | "conflict">,
) {
  return [
    ...(intent.confidence < 0.75 ? ["AI置信度低于75%"] : []),
    ...(intent.conflict ? ["存在历史／内部意见冲突"] : []),
  ];
}

export function intentConfirmationIssue(
  intent: IntentObservation,
  evidence: Evidence | undefined,
) {
  if (!intent.identityConfirmed) {
    return { label: "待核身份", reason: "请先确认说话人身份与客户职能，再确认意向" };
  }
  if (intent.attitude === null) {
    return { label: "态度未知", reason: "当前态度未知，请先核对证据并修改态度，或标记为无法判断" };
  }
  if (
    !intent.evidenceId ||
    evidence?.id !== intent.evidenceId ||
    !evidence.quote?.trim() ||
    (intent.meetingId && evidence.meetingId !== intent.meetingId)
  ) {
    return { label: "缺少原文", reason: "缺少本会议的可追溯证据原文，请补齐证据后再确认" };
  }
  if (intent.meetingAdoptionStage && intent.meetingAdoptionStage !== intent.adoptionStage) {
    return {
      label: "阶段冲突",
      reason: `本场同一范围已确认“${intent.meetingAdoptionStage}”，请先核对并修改采用阶段`,
    };
  }
}

export function assertConsistentMeetingStages(intents: IntentObservation[]) {
  const stages = new Map<string, AdoptionStage>();
  for (const item of intents) {
    if (!item.meetingId || !item.adoptionScopeKey) continue;
    const key = JSON.stringify([item.meetingId, item.adoptionScopeKey]);
    const previous = stages.get(key);
    if (previous && previous !== item.adoptionStage) {
      throw new Error(`${item.customer} · ${item.technology} · ${item.platform} 在本场有不同采用阶段，请先核对并统一阶段`);
    }
    stages.set(key, item.adoptionStage);
  }
}

export function assertIntentConfirmationEvidence(
  intent: IntentObservation,
  evidence: Evidence | undefined,
) {
  assertIntentReadyForSave(intent);
  const issue = intentConfirmationIssue(intent, evidence);
  if (issue) throw new Error(issue.reason);
}

export function prepareIntentConfirmation(
  intent: IntentObservation,
  evidence: Evidence | undefined,
  review: IntentConfirmationReview,
): string | undefined {
  assertIntentConfirmationEvidence(intent, evidence);
  if (review.mode === "batch") {
    if (intentConfirmationRisks(intent).length) {
      throw new Error("低置信度或存在冲突的结果需点击行内“确认”，逐条人工复核");
    }
    return undefined;
  }
  const note = cleanRequired(review.note, "复核理由");
  if (note.length > 2000) {
    throw new Error("复核理由不能超过2000个字符");
  }
  return note;
}

const cleanOptional = (value?: string) => value?.trim() || undefined;

function menuValueKey(value: string) {
  const text = value.normalize("NFKC").trim().replace(/\s+/gu, " ").toLowerCase();
  const decimal = /^([+-]?)(0|[1-9]\d*)(?:\.(\d+))?$/.exec(text);
  if (!decimal) return text;
  const [, sign, integer, fraction = ""] = decimal;
  const decimals = fraction.replace(/0+$/, "");
  const magnitude = decimals ? `${integer}.${decimals}` : integer;
  return sign === "-" && magnitude !== "0" ? `-${magnitude}` : magnitude;
}

function resolveDraftValue(level: PlatformTaxonomyLevel, id?: string, newName?: string) {
  if (id) {
    const value = level.values.find((item) => item.id === id);
    if (!value || !isActivePlatformStatus(value.status)) {
      throw new Error("所选平台内容尚未启用或不存在，请重新选择");
    }
    return value;
  }
  const key = menuValueKey(newName!);
  const existing = level.values.find((item) => menuValueKey(item.name) === key);
  if (existing?.status === "inactive") {
    throw new Error("同名平台内容已停用，请重新选择");
  }
  // A pending name can be proposed in a draft, but never selected by ID.
  return existing;
}

export function preparePlatformDraftForSave(
  taxonomy: PlatformTaxonomy,
  input: PlatformDraftInput,
): PlatformDraftInput {
  const technologyId = cleanOptional(input.technologyId);
  const level2ValueId = cleanOptional(input.level2ValueId);
  const level3ValueId = cleanOptional(input.level3ValueId);
  const level2NewValue = cleanOptional(input.level2NewValue);
  const level3NewValue = cleanOptional(input.level3NewValue);

  if (!technologyId) {
    throw new Error("产品平台路径必须选择技术");
  }
  if (Boolean(level2ValueId) === Boolean(level2NewValue)) {
    throw new Error("二级内容必须且只能选择现有值或新增一个值");
  }
  if (Boolean(level3ValueId) === Boolean(level3NewValue)) {
    throw new Error("三级内容必须且只能选择现有值或新增一个值");
  }
  if ((level2NewValue?.length ?? 0) > 200 || (level3NewValue?.length ?? 0) > 200) {
    throw new Error("新增平台内容不能超过200个字符");
  }

  const technology = taxonomy.technologies.find(
    (item) => item.id === technologyId && isActivePlatformStatus(item.status),
  );
  if (!technology) {
    throw new Error("所选技术尚未启用或不存在，请重新选择");
  }

  const level2 = getPlatformLevel(technology, 2);
  const level3 = getPlatformLevel(technology, 3);
  if (!level2 || !level3) {
    throw new Error("当前技术尚未配置完整的二、三级平台菜单");
  }
  const chosen2 = resolveDraftValue(level2, level2ValueId, level2NewValue);
  const chosen3 = resolveDraftValue(level3, level3ValueId, level3NewValue);
  if (chosen2 && chosen3) {
    const samePair = (leaf: { level2ValueId: string; level3ValueId: string }) =>
      leaf.level2ValueId === chosen2.id && leaf.level3ValueId === chosen3.id;
    const existingValues = isActivePlatformStatus(chosen2.status) && isActivePlatformStatus(chosen3.status);
    const unavailable = existingValues
      ? !getActivePlatformLeaves(technology).some(samePair)
      : technology.leaves?.some((leaf) => samePair(leaf) && leaf.status === "inactive");
    if (unavailable) throw new Error("所选二级与三级内容不能形成有效产品平台");
  }

  return {
    technologyId,
    ...(chosen2 && isActivePlatformStatus(chosen2.status)
      ? { level2ValueId: chosen2.id }
      : { level2NewValue }),
    ...(chosen3 && isActivePlatformStatus(chosen3.status)
      ? { level3ValueId: chosen3.id }
      : { level3NewValue }),
  };
}

export function resolveRequestedItems<T extends { id: string }>(
  items: T[],
  requestedIds: string[],
) {
  const uniqueIds = Array.from(new Set(requestedIds));
  const itemById = new Map(items.map((item) => [item.id, item]));
  const targets = uniqueIds.flatMap((id) => {
    const item = itemById.get(id);
    return item ? [item] : [];
  });
  const targetIds = new Set(targets.map((item) => item.id));
  return {
    targets,
    missingIds: uniqueIds.filter((id) => !targetIds.has(id)),
  };
}

export function summarizeSettledWrites(
  results: PromiseSettledResult<unknown>[],
) {
  const failedCount = results.filter(
    (result) => result.status === "rejected",
  ).length;
  return {
    attemptedCount: results.length,
    failedCount,
    successCount: results.length - failedCount,
  };
}

export function pendingUploadIds(
  fileIds: string[],
  statuses: Record<string, UploadState>,
) {
  return fileIds.filter((id) => statuses[id] !== "已上传");
}

// Every caller receives the newest outstanding refresh, including callers
// that use its return value to update an open detail panel.
export function latestRefresh<T>(load: () => Promise<T>, publish: (value: T) => void) {
  let latest: Promise<T>;
  return (): Promise<T> => {
    const current: Promise<T> = load().then(
      (value) => {
        if (current !== latest) return latest;
        publish(value);
        return value;
      },
      (error: unknown) => {
        if (current !== latest) return latest;
        throw error;
      },
    );
    latest = current;
    return current;
  };
}
