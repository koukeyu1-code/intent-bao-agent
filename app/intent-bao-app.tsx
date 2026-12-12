"use client";

import {
  ApiOutlined,
  AppstoreOutlined,
  ApartmentOutlined,
  ArrowRightOutlined,
  AuditOutlined,
  CheckCircleFilled,
  CheckCircleOutlined,
  ClockCircleOutlined,
  CloudUploadOutlined,
  DatabaseOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FilterOutlined,
  HistoryOutlined,
  InboxOutlined,
  LogoutOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  MergeOutlined,
  PlayCircleOutlined,
  StopOutlined,
  PlusOutlined,
  RadarChartOutlined,
  SafetyCertificateOutlined,
  SearchOutlined,
  ScissorOutlined,
  SettingOutlined,
  UserSwitchOutlined,
  WarningOutlined,
} from "@ant-design/icons";
import {
  App as AntApp,
  Badge,
  Button,
  Card,
  Checkbox,
  ConfigProvider,
  Descriptions,
  Divider,
  Drawer,
  Empty,
  Form,
  Input,
  Layout,
  Menu,
  Modal,
  Progress,
  Select,
  Space,
  Statistic,
  Table,
  Tabs,
  Tag,
  Timeline,
  Tooltip,
  Typography,
  Upload,
  message,
} from "antd";
import type { MenuProps, TableColumnsType, UploadProps } from "antd";
import type { UploadFile } from "antd";
import { SpeakerClips, useSpeakerSegments } from "./speaker-clips";
import type { ECharts, EChartsOption } from "echarts";
import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  API_BASE,
  ApiClientError,
  WriteOutcomeUnknownError,
  analyzeMeetingPackage,
  cancelMeetingPackageAnalysis,
  confirmSpeakerIdentity,
  commitTaxonomyImport,
  createMeetingPackage,
  exportMeetingPackage,
  loadBootstrapDataset,
  loadMeetingPackage,
  loadPackageTasks,
  materialTypeForFile,
  mergeSpeakers,
  needsPdfException,
  preflightTaxonomyExcel,
  runEvaluation,
  savePdfExceptionReason,
  splitSpeaker,
  updateIntentReviewDraft,
  updateIntentStatus,
  uploadMeetingMaterial,
  type EvaluationReport,
  type TaxonomyImportPreview,
} from "./api-client";
import {
  ADOPTION_STAGE_ORDER,
  computeOverviewMetrics,
  groupFormalIntentsByScope,
  intentBottlenecks,
  latestFormalStatus,
  resolveEvidenceDecision,
  type EvidenceSelection,
} from "./intent-view-models";
import { formatGoldenRecord, parseGoldenRecords } from "./evaluation-tsv";
import ModelSettingsPage from "./model-settings-page";
import { useAuth } from "./login-gate";
import {
  PlatformCascadeSelect,
  type PlatformContentRequest,
} from "./platform-cascade-select";
import {
  activePlatformValues,
  getActivePlatformLeaves,
  getPlatformCascadeModel,
  getPlatformLevel,
  defaultTechnologyId,
  isActivePlatformStatus,
  matchesPlatformSelection,
  type PlatformCascadeSelection,
  type PlatformPathRecord,
  type PlatformTaxonomy,
} from "./platform-taxonomy";
import { canAccessView, resolveAuthorizedView } from "./view-permissions";
import { EvidenceSourceReview } from "./evidence-source-review";
import { EvidencePreview } from "./evidence-preview";
import {
  assertConsistentMeetingStages,
  assertIntentConfirmationEvidence,
  assertIntentReadyForSave,
  intentConfirmationIssue,
  intentConfirmationRisks,
  pendingUploadIds,
  uploadProgressLabel,
  latestRefresh,
  prepareIntentConfirmation,
  preparePlatformDraftForSave,
  prepareSpeakerIdentity,
  resolveRequestedItems,
  summarizeSettledWrites,
  type UploadState,
} from "./workflow-guards";
import {
  adoptionStageColor,
  attitudeMeta,
  type AttitudeLevel,
  type CompetitiveIntentStatus,
  type DataSourceMode,
  type DictionaryCollection,
  type DictionaryItem,
  type Evidence,
  type FormalIntentStatus,
  type HistoryEvent,
  type IntentObservation,
  type IntentStatus,
  type MeetingPackage,
  type MvpDataset,
  type ProcessingTask,
  type SpeakerSegment,
  type ViewKey,
} from "./types";

const { Sider, Content } = Layout;
const { Title, Paragraph } = Typography;
const FUNCTION_ORDER = ["产品", "PM", "开发", "采购", "品质"];
const ATTITUDE_LEVELS: AttitudeLevel[] = [5, 4, 3, 2, 1, null];
type ReloadDataset = () => Promise<MvpDataset>;

function showWriteError(error: unknown, operation: string) {
  if (error instanceof WriteOutcomeUnknownError) {
    message.warning(error.message, 6);
  } else {
    message.error(`${operation}：${error instanceof Error ? error.message : "本地API暂不可用"}`);
  }
}

type NavigateTo = (key: ViewKey, packageId?: string) => void;
type OpenEvidence = (id: string, statusKey?: string, historyId?: string) => void;
type NavigationItem = {
  key: ViewKey;
  icon: React.ReactNode;
  label: string;
};
type NavigationSection = {
  key: string;
  label: string;
  items: NavigationItem[];
};

import {
  analysisOutcome,
  analysisCompletionWarning,
  analysisRunStatusLabel,
  describeProcessingTask,
  hasUnalignedMaterials,
  processingTaskStatusLabel,
  unalignedMaterialBatches,
  unrecognizedAsrSegments,
  formatTaskTime,
  selectAnalysisRunTasks,
  watchAnalysisRun,
  withAnalysisProgress,
} from "./analysis-progress";

type CompetitorProductGroup = {
  key: string;
  competitor: string;
  product: string;
  byFunction: Map<string, CompetitiveIntentStatus>;
};
type CompetitionComparisonRow = {
  key: string;
  customer: string;
  platform: string;
  customerProject: string;
  ownByFunction: Map<string, FormalIntentStatus>;
  competitorProducts: CompetitorProductGroup[];
  functionNames: string[];
  competitorLeadFunctions: string[];
  ownLeadFunctions: string[];
  equalFunctions: string[];
  belowThresholdFunctions: string[];
  missingFunctions: string[];
};
type DictionaryKey = keyof DictionaryCollection;
type DictionaryFormValues = {
  name: string;
  code: string;
  aliases?: string;
  note?: string;
  parentIds?: string | string[];
};
type DictionaryParentConfig = {
  source: "technologies" | "customers";
  label: "所属技术" | "所属客户";
  multiple: boolean;
};

const DICTIONARY_LABELS: Record<DictionaryKey, string> = {
  technologies: "技术",
  platforms: "产品平台",
  customers: "客户",
  projects: "项目",
  functions: "职能",
};
const DICTIONARY_TABS: DictionaryKey[] = [
  "technologies",
  "platforms",
  "customers",
  "projects",
  "functions",
];
const DICTIONARY_PARENT_CONFIG: Partial<
  Record<DictionaryKey, DictionaryParentConfig>
> = {
  platforms: { source: "technologies", label: "所属技术", multiple: true },
  projects: { source: "customers", label: "所属客户", multiple: false },
  functions: { source: "customers", label: "所属客户", multiple: false },
};

const compactDateTime = (value?: string) => {
  if (!value) return "暂无正式状态";
  const normalized = value.replace("T", " ");
  return normalized.length >= 16 ? normalized.slice(5, 16) : normalized;
};

const todayForDateInput = () => {
  const now = new Date();
  const localTime = new Date(now.getTime() - now.getTimezoneOffset() * 60_000);
  return localTime.toISOString().slice(0, 10);
};

const unknownComparisonNames = new Set([
  "", "—", "-", "未知", "待确认", "未明确", "未指定", "客户待确认", "职能待确认",
  "客户项目待确认", "项目待确认", "未知项目", "未指定项目", "尚无客户项目状态",
]);

const platformPathFor = (
  item: {
    technologyId?: string;
    technology?: string;
    mappedTechnology?: string;
    level2ValueId?: string;
    level3ValueId?: string;
    platformLeafId?: string;
  },
  taxonomy: PlatformTaxonomy,
): PlatformPathRecord => ({
  technologyId:
    item.technologyId ??
    taxonomy.technologies.find(
      (technology) =>
        technology.name === (item.technology ?? item.mappedTechnology),
    )?.id,
  level2ValueId: item.level2ValueId,
  level3ValueId: item.level3ValueId,
  platformLeafId: item.platformLeafId,
});

const formatFileSize = (sizeBytes: number) =>
  sizeBytes >= 1024 * 1024
    ? `${(sizeBytes / 1024 / 1024).toFixed(1)} MB`
    : `${Math.max(1, Math.round(sizeBytes / 1024))} KB`;

const navigationSections: NavigationSection[] = [
  {
    key: "workflow",
    label: "业务流程",
    items: [
      { key: "overview", icon: <RadarChartOutlined />, label: "客情总览" },
      { key: "meetings", icon: <InboxOutlined />, label: "资料上传" },
      { key: "speakers", icon: <UserSwitchOutlined />, label: "身份校验" },
      { key: "insights", icon: <AuditOutlined />, label: "意向确认" },
    ],
  },
  {
    key: "perspectives",
    label: "视角模块",
    items: [
      { key: "customer", icon: <ApartmentOutlined />, label: "客户视角" },
      { key: "technology", icon: <AppstoreOutlined />, label: "技术视角" },
      { key: "competition", icon: <AppstoreOutlined />, label: "竞争视角" },
    ],
  },
  {
    key: "configuration",
    label: "基础配置",
    items: [
      { key: "history", icon: <HistoryOutlined />, label: "历史证据" },
      { key: "dictionary", icon: <DatabaseOutlined />, label: "数据字典" },
      { key: "settings", icon: <SettingOutlined />, label: "模型设置" },
      { key: "evaluation", icon: <AuditOutlined />, label: "模型评测" },
    ],
  },
];

const pageMeta: Record<
  ViewKey,
  { eyebrow: string; title: string; description: string }
> = {
  overview: {
    eyebrow: "CUSTOMER INTENT CONTROL ROOM",
    title: "让客户声音照进产品规划",
    description:
      "从会议证据出发，看清不同职能的支持、阻力、卡点与变化。",
  },
  meetings: {
    eyebrow: "MEETING PACKAGE",
    title: "资料上传",
    description:
      "把录音、录屏、转写稿、人工纪要与PDF组织成一次可追溯的客户交流。",
  },
  speakers: {
    eyebrow: "SPEAKER VERIFICATION",
    title: "身份校验",
    description:
      "AI先分离与推荐，人工再确认姓名、角色、组织和客户职能。",
  },
  insights: {
    eyebrow: "HUMAN-IN-THE-LOOP",
    title: "意向确认",
    description:
      "逐条核对原文、证据和建议；正式结论始终由产品规划负责人确认。",
  },
  technology: {
    eyebrow: "TECHNOLOGY VIEW",
    title: "技术视角",
    description:
      "以技术为入口，横向比较客户、产品平台与客户职能的真实态度。",
  },
  customer: {
    eyebrow: "CUSTOMER VIEW",
    title: "客户视角",
    description:
      "以客户为入口，识别不同技术的内部支持者、阻力方和推进卡点。",
  },
  competition: {
    eyebrow: "COMPETITIVE VIEW",
    title: "竞争视角",
    description:
      "按客户、平台与职能观察竞品产品意向，并与我方技术正式状态逐项对照。",
  },
  history: {
    eyebrow: "EVIDENCE & VERSION",
    title: "历史证据",
    description:
      "从最新状态回到每一次会议、每一段原话和每一次人工确认。",
  },
  dictionary: {
    eyebrow: "MASTER DATA",
    title: "数据字典",
    description:
      "统一技术、产品平台、客户、项目、职能内容与别名，减少语义抽取结果歧义。",
  },
  settings: {
    eyebrow: "MODEL SETTINGS",
    title: "模型设置",
    description:
      "连接本地Ollama或保留模拟适配器，测试服务并选择当前活动模型。",
  },
  evaluation: {
    eyebrow: "MODEL EVALUATION",
    title: "模型评测",
    description:
      "逐条核对模型预测的技术、职能、态度和采用阶段，查看缺失或无法定位的证据。",
  },
};

function AttitudeBadge({
  value,
  compact = false,
}: {
  value: AttitudeLevel;
  compact?: boolean;
}) {
  const meta = value === null ? attitudeMeta.unknown : attitudeMeta[value];
  return (
    <span
      className={`attitude-badge ${compact ? "attitude-badge--compact" : ""}`}
      style={{ color: meta.color, background: meta.background }}
    >
      {compact ? meta.shortLabel : meta.label}
    </span>
  );
}

function ConfidenceMark({ value }: { value: number }) {
  const percent = Math.round(value * 100);
  const tone =
    percent >= 90 ? "high" : percent >= 75 ? "medium" : "low";
  return (
    <Tooltip title="模型字段置信度，不代表客户意向强弱">
      <span className={`confidence confidence--${tone}`}>
        模型置信度 {percent}%
      </span>
    </Tooltip>
  );
}

function DataScopeBanner({ source, label }: { source: DataSourceMode; label: string }) {
  const loading = source === "loading";
  return (
    <div className="data-scope-banner" role="status">
      <div className="data-scope-banner__main">
        <span className="simulation-flag">
          {label}
        </span>
        <span>
          {loading
            ? "正在读取本地API；连接结果明确前不展示内置演示业务数据。"
            : label === "模拟数据" ? "当前资料包用于演示。" : "可在资料包和证据详情中查看数据属性。"}
        </span>
      </div>
      <Tooltip title={`接口地址：${API_BASE}`}>
        <span className="connection-state">
          <Badge status={source === "api" ? "success" : source === "loading" ? "processing" : "warning"} />
          {source === "api"
            ? "本地API已连接"
            : source === "loading"
              ? "正在连接本地API"
              : "API未连接 · 使用前端回退"}
        </span>
      </Tooltip>
    </div>
  );
}

function EChartPanel({
  option,
  height = 280,
  ariaLabel,
}: {
  option: EChartsOption;
  height?: number;
  ariaLabel: string;
}) {
  const ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let chart: ECharts | undefined;
    let cancelled = false;
    const node = ref.current;
    if (!node) return;

    void import("echarts").then((echarts) => {
      if (cancelled || !ref.current) return;
      chart = echarts.init(ref.current);
      chart.setOption(option);
      const onResize = () => chart?.resize();
      window.addEventListener("resize", onResize);
      chart.on("finished", () => {
        ref.current?.setAttribute("data-chart-ready", "true");
      });
      (chart as ECharts & { __resizeHandler?: () => void }).__resizeHandler =
        onResize;
    });

    return () => {
      cancelled = true;
      const resizeHandler = (
        chart as (ECharts & { __resizeHandler?: () => void }) | undefined
      )?.__resizeHandler;
      if (resizeHandler) window.removeEventListener("resize", resizeHandler);
      chart?.dispose();
    };
  }, [option]);

  return (
    <div
      ref={ref}
      className="echart-panel"
      style={{ height }}
      role="img"
      aria-label={ariaLabel}
    />
  );
}

function SectionHeading({
  eyebrow,
  title,
  action,
}: {
  eyebrow?: string;
  title: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="section-heading">
      <div>
        {eyebrow ? <span className="section-eyebrow">{eyebrow}</span> : null}
        <Title level={3}>{title}</Title>
      </div>
      {action}
    </div>
  );
}

function StatusTag({ value }: { value: string }) {
  const colorMap: Record<string, string> = {
    已确认: "success",
    待意向确认: "processing",
    待确认: "processing",
    待身份校验: "gold",
    分析中: "blue",
    待补资料: "orange",
    处理失败: "error",
    已取消: "default",
    AI草稿: "purple",
    退回补充: "warning",
    无法判断: "default",
  };
  return <Tag color={colorMap[value] ?? "default"}>{value}</Tag>;
}

function EvidenceDrawer({
  open,
  evidence,
  canPreview,
  decision,
  history,
  onClose,
}: {
  open: boolean;
  evidence?: Evidence;
  canPreview: boolean;
  decision?: IntentObservation | FormalIntentStatus | HistoryEvent;
  history: HistoryEvent[];
  onClose: () => void;
}) {
  return (
    <Drawer
      open={open}
      onClose={onClose}
      size={560}
      title={
        <div className="drawer-title">
          <FileSearchOutlined />
          <span>证据下钻</span>
          {evidence && <Tag color="cyan">{evidence.dataClass ?? "来源未标注"}</Tag>}
        </div>
      }
    >
      {!evidence ? (
        <Empty description="未找到证据" />
      ) : (
        <div className="evidence-drawer">
          <div className="source-label">原始事实</div>
          <blockquote>“{evidence.quote}”</blockquote>
          <Descriptions
            column={1}
            size="small"
            items={[
              {
                key: "meeting",
                label: "会议",
                children: evidence.meetingTitle,
              },
              {
                key: "speaker",
                label: "表述人",
                children: `${evidence.speaker} · ${evidence.speakerFunction}`,
              },
              {
                key: "location",
                label: "证据位置",
                children: (
                  <Space wrap>
                    <Tag style={{ whiteSpace: "normal", overflowWrap: "anywhere" }}>{evidence.timecode}</Tag>
                    {evidence.pdfPage && !evidence.timecode.includes(`第${evidence.pdfPage}页`) ? (
                      <Tag icon={<FileTextOutlined />}>
                        PDF 第 {evidence.pdfPage} 页
                      </Tag>
                    ) : null}
                    {evidence.frameLabel ? <Tag>{evidence.frameLabel}</Tag> : null}
                  </Space>
                ),
              },
              {
                key: "date",
                label: "会议日期",
                children: evidence.meetingDate,
              },
              {
                key: "source",
                label: "证据类型",
                children: evidence.sourceType === "原始录音" ? "转写片段" : evidence.sourceType,
              },
            ]}
          />

          {open && <section aria-label="原件核对" style={{ display: "grid", gap: 10, marginTop: 14, justifyItems: "start" }}>
            {!canPreview
              ? <p role="note">只读账户仅可查看证据摘录。</p>
              : evidence.sourceType === "原始录音" || evidence.pdfPage
                ? <EvidencePreview key={evidence.id} evidence={evidence} />
                : <p role="note">此证据没有可回看的录音时间段或 PDF 页码。</p>}
          </section>}

          <div className="source-label source-label--ai">AI建议</div>
          <Paragraph className="ai-reason">{evidence.aiReason}</Paragraph>
          {decision ? (
            <div className="evidence-result-grid">
              <div>
                <span>职能态度</span>
                <AttitudeBadge value={decision.attitude} compact />
              </div>
              <div>
                <span>采用阶段</span>
                <Tag color={adoptionStageColor[decision.adoptionStage]}>
                  {decision.adoptionStage}
                </Tag>
              </div>
              <div>
                <span>卡点</span>
                <strong>{decision.blocker ?? "未记录"}</strong>
              </div>
              <div>
                <span>当前状态</span>
                {"status" in decision ? <StatusTag value={decision.status} /> : (
                  <Tag color="success">{"intentId" in decision ? decision.version : `正式状态 V${decision.version}`}</Tag>
                )}
              </div>
            </div>
          ) : null}

          <div className="source-label source-label--human">人工确认历史</div>
          {history.length ? (
            <Timeline
              items={history.map((item) => ({
                color: item.actor.includes("AI") ? "blue" : "green",
                children: (
                  <div className="timeline-entry">
                    <div>
                      <strong>{item.title}</strong>
                      <Tag>{item.version}</Tag>
                    </div>
                    <span>{item.date} · {item.actor}</span>
                    <p>{item.description}</p>
                  </div>
                ),
              }))}
            />
          ) : (
            <div className="empty-history">尚无正式状态变更记录</div>
          )}
        </div>
      )}
    </Drawer>
  );
}

function OverviewPage({
  data,
  onNavigate,
  onEvidence,
}: {
  data: MvpDataset;
  onNavigate: NavigateTo;
  onEvidence: OpenEvidence;
}) {
  const metrics = useMemo(() => computeOverviewMetrics(data), [data]);
  const {
    pendingCount,
    evidenceCount,
    confirmedCount,
    activeTechnologyCount,
    riskCount,
    stageCounts,
  } = metrics;

  const attitudeOption = useMemo<EChartsOption>(() => {
    const labels = ["主动推动", "明确支持", "有条件", "暂不支持", "反对／阻断", "未知"];
    const values = [5, 4, 3, 2, 1, null].map(
      (level) =>
        data.formalIntents.filter((item) => item.attitude === level).length,
    );
    const chartMax = Math.max(3, Math.max(...values) + 1);
    return {
      animationDuration: 700,
      grid: { left: 12, right: 28, top: 18, bottom: 6, containLabel: true },
      xAxis: {
        type: "value",
        max: chartMax,
        minInterval: 1,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: "#eef1f5" } },
      },
      yAxis: {
        type: "category",
        data: labels,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: "#475467", fontSize: 12 },
      },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      series: [
        {
          type: "bar",
          data: values.map((value, index) => ({
            value,
            itemStyle: {
              color: ["#0c8066", "#2780b9", "#e5a423", "#df7422", "#c4493c", "#98a2b3"][index],
              borderRadius: [0, 4, 4, 0],
            },
          })),
          barWidth: 14,
          label: { show: true, position: "right", color: "#344054" },
        },
      ],
    };
  }, [data.formalIntents]);

  const stageOption = useMemo<EChartsOption>(() => {
    return {
      tooltip: { trigger: "item" },
      legend: {
        bottom: 0,
        left: "center",
        itemWidth: 9,
        itemHeight: 9,
        textStyle: { color: "#667085", fontSize: 11 },
      },
      series: [
        {
          type: "pie",
          radius: ["48%", "72%"],
          center: ["50%", "42%"],
          avoidLabelOverlap: true,
          label: { show: false },
          data: ADOPTION_STAGE_ORDER.map((stage, index) => ({
            name: stage,
            value: stageCounts[stage],
            itemStyle: {
              color: [
                "#98a2b3",
                "#92d6c5",
                "#6db7dc",
                "#8f91d8",
                "#335ea8",
                "#45a477",
                "#c4493c",
              ][index],
            },
          })),
        },
      ],
    };
  }, [stageCounts]);

  const latestIntents = data.formalIntents
    .slice()
    .sort((a, b) => b.confirmedAt.localeCompare(a.confirmedAt))
    .slice(0, 4);

  return (
    <div className="page-stack">
      <section className="hero-panel">
        <div className="hero-panel__copy">
          <div className="hero-kicker">
            <span className="hero-kicker__mark" />
            意向宝 · 客户意向智能体
          </div>
          <h1>让客户声音照进产品规划</h1>
          <p>
            把客户会议自动整理成
            <strong>“客户 × 技术 × 产品 × 职能”</strong>
            的证据化意向地图，助力业务突破与产品规划。
          </p>
          <Space wrap size={12} className="hero-actions">
            <Button
              type="primary"
              size="large"
              icon={<AuditOutlined />}
              onClick={() => onNavigate("insights")}
            >
              待确认意向{pendingCount}条
            </Button>
            <Button
              size="large"
              icon={<RadarChartOutlined />}
              onClick={() => onNavigate("customer")}
            >
              查看意向地图
            </Button>
          </Space>
        </div>
        <div className="hero-panel__signal" aria-label="意向证据链概览">
          <div className="signal-core">
            <span>证据</span>
            <strong>{evidenceCount}</strong>
            <small>可下钻片段</small>
          </div>
          <div className="signal-node signal-node--one">
            <span>技术</span>
            <strong>{activeTechnologyCount}</strong>
          </div>
          <div className="signal-node signal-node--two">
            <span>客户</span>
            <strong>
              {
                data.dictionaries.customers.filter(
                  (item) => item.status === "启用",
                ).length
              }
            </strong>
          </div>
          <div className="signal-node signal-node--three">
            <span>职能</span>
            <strong>
              {
                data.dictionaries.functions.filter(
                  (item) => item.status === "启用",
                ).length
              }
            </strong>
          </div>
          <div className="signal-node signal-node--four">
            <span>正式状态</span>
            <strong>{confirmedCount}</strong>
          </div>
        </div>
      </section>

      <div className="metric-grid">
        <Card className="metric-card metric-card--blue">
          <Statistic
            title="待产品规划确认"
            value={pendingCount}
            suffix="条"
            prefix={<AuditOutlined />}
          />
          <button type="button" onClick={() => onNavigate("insights")}>
            进入确认台 <ArrowRightOutlined />
          </button>
        </Card>
        <Card className="metric-card metric-card--teal">
          <Statistic
            title="进行中资料包"
            value={data.meetings.filter((item) => item.progress < 100).length}
            suffix="个"
            prefix={<InboxOutlined />}
          />
          <button type="button" onClick={() => onNavigate("meetings")}>
            查看处理进度 <ArrowRightOutlined />
          </button>
        </Card>
        <Card className="metric-card metric-card--amber">
          <Statistic
            title="需关注的阻力／未知"
            value={riskCount}
            suffix="项"
            prefix={<WarningOutlined />}
          />
          <span>未知不会被算作中立或不支持</span>
        </Card>
        <Card className="metric-card metric-card--violet">
          <Statistic
            title="纳入分析的技术"
            value={activeTechnologyCount}
            suffix="项"
            prefix={<AppstoreOutlined />}
          />
          <span>Mini LED、三模、AGLR 等</span>
        </Card>
      </div>

      <div className="dashboard-grid">
        <Card className="content-card dashboard-grid__wide">
          <SectionHeading
            eyebrow="LATEST SIGNALS"
            title="最新客户意向"
            action={
              <Button type="link" onClick={() => onNavigate("technology")}>
                查看全部
              </Button>
            }
          />
          <div className="signal-list">
            {latestIntents.map((item) => (
              <button
                className="signal-row"
                type="button"
                key={item.id}
                disabled={!item.evidenceId}
                onClick={() => onEvidence(item.evidenceId, item.statusKey)}
                title={
                  item.evidenceId
                    ? "查看正式状态证据"
                    : "当前正式状态暂无可下钻证据"
                }
              >
                <div className="signal-row__identity">
                  <strong>{item.customer}</strong>
                  <span>{item.technology} · {item.platform}</span>
                </div>
                <div className="signal-row__function">
                  <span>{item.functionName}</span>
                  <small>正式状态 V{item.version}</small>
                </div>
                <AttitudeBadge value={item.attitude} compact />
                <Tag color={adoptionStageColor[item.adoptionStage]}>
                  {item.adoptionStage}
                </Tag>
                <div className="signal-row__blocker">
                  <span>当前卡点</span>
                  <strong>{item.blocker}</strong>
                </div>
                <ArrowRightOutlined />
              </button>
            ))}
          </div>
        </Card>

        <Card className="content-card">
          <SectionHeading eyebrow="ATTITUDE" title="职能态度分布" />
          <EChartPanel
            option={attitudeOption}
            height={260}
            ariaLabel="五档职能态度及未知分布"
          />
        </Card>

        <Card className="content-card dashboard-grid__wide">
          <SectionHeading
            eyebrow="PROCESSING"
            title="会议资料包进度"
            action={
              <Button type="link" onClick={() => onNavigate("meetings")}>
                管理资料包
              </Button>
            }
          />
          <div className="package-progress-list">
            {data.meetings.slice(0, 4).map((meeting) => (
              <div className="package-progress-item" key={meeting.id}>
                <div>
                  <strong>{meeting.title}</strong>
                  <span>{meeting.date} · {meeting.materials.join(" / ")}</span>
                </div>
                <StatusTag value={meeting.status} />
                <div className="package-progress-item__bar">
                  <Progress
                    percent={meeting.progress}
                    showInfo={false}
                    strokeColor={meeting.progress === 100 ? "#128269" : "#245fb3"}
                  />
                  <span>{meeting.currentStep}</span>
                </div>
              </div>
            ))}
          </div>
        </Card>

        <Card className="content-card">
          <SectionHeading eyebrow="ADOPTION" title="客户技术采用阶段" />
          <EChartPanel
            option={stageOption}
            height={260}
            ariaLabel="客户技术采用阶段分布"
          />
        </Card>
      </div>

      <Card className="evidence-principle-card">
        <div className="principle-icon"><SafetyCertificateOutlined /></div>
        <div>
          <strong>AI给出建议，业务负责人确认结论</strong>
          <p>
            五档态度、采用阶段、模型置信度各自独立；每一条正式状态都要能回到会议、日期与原始证据。
          </p>
        </div>
        <Tag>证据可追溯目标 100%</Tag>
      </Card>
    </div>
  );
}

function useAnalysisMonitor(meetings: MeetingPackage[], reloadDataset: ReloadDataset) {
  const watchingRef = useRef(new Map<string, { meetingId: string; controller: AbortController }>());
  const notifiedRuns = useRef(new Set<string>());
  const pendingReads = useRef(new Map<string, ReturnType<typeof loadPackageTasks>>());
  const readTasks = useCallback((meetingId: string, runId?: string) => {
    const key = JSON.stringify([meetingId, runId]);
    const current = pendingReads.current.get(key);
    if (current) return current;
    const reading = loadPackageTasks(meetingId, runId ? { runId } : { latest: true })
      .finally(() => pendingReads.current.delete(key));
    pendingReads.current.set(key, reading);
    return reading;
  }, []);
  const [taskSnapshots, setTaskSnapshots] = useState<Record<string, ProcessingTask[]>>({});
  const [pollingErrors, setPollingErrors] = useState<Record<string, string | undefined>>({});
  const [refreshError, setRefreshError] = useState<string>();

  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    const watchers = watchingRef.current;
    return () => {
      mounted.current = false;
      for (const { controller } of watchers.values()) controller.abort();
      watchers.clear();
    };
  }, []);

  const watchAnalysis = useCallback(
    async (meetingId: string, runId: string) => {
      if (!mounted.current || watchingRef.current.has(runId) || notifiedRuns.current.has(runId)) return;
      const controller = new AbortController();
      watchingRef.current.set(runId, { meetingId, controller });
      try {
        const outcome = await watchAnalysisRun({
          runId,
          signal: controller.signal,
          load: () => readTasks(meetingId, runId),
          onTasks: (items) => setTaskSnapshots((current) => {
            const previous = current[meetingId]?.[0];
            if (previous && (previous.analysisRunCreatedAt ?? "") > (items[0]?.analysisRunCreatedAt ?? "")) return current;
            return { ...current, [meetingId]: items };
          }),
          onConnectionError: (reason) => setPollingErrors((current) => ({ ...current, [meetingId]: reason })),
        });
        if (!outcome || controller.signal.aborted) return;
        notifiedRuns.current.add(runId);
        const key = `analysis-${meetingId}`;
        if (outcome.status === "cancelled") {
          message.warning({ key, content: "分析已取消" });
        } else if (outcome.status === "failed") {
          const failed = outcome.tasks.find((item) => item.status === "处理失败");
          message.error({ key, content: `${failed?.stage ?? "分析"}失败，请查看资料包详情` });
        } else {
          const warning = analysisCompletionWarning(outcome.tasks);
          if (warning) message.warning({ key, content: `分析完成，${warning}` });
          else message.success({ key, content: "分析完成，可查看结果", duration: 2 });
        }
        await reloadDataset().then(() => setRefreshError(undefined)).catch((error) => {
          setRefreshError(error instanceof Error ? error.message : "列表刷新失败");
        });
      } finally {
        watchingRef.current.delete(runId);
      }
    },
    [readTasks, reloadDataset],
  );

  useEffect(() => {
    // 正常轮询只读当前批次的阶段。全量刷新失败时才在后台重试。
    if (!refreshError) return;
    let busy = false;
    const timer = window.setInterval(() => {
      if (busy) return;
      busy = true;
      void reloadDataset().then(() => setRefreshError(undefined)).catch((error) => {
        setRefreshError(error instanceof Error ? error.message : "列表刷新失败");
      }).finally(() => { busy = false; });
    }, 4_000);
    return () => window.clearInterval(timer);
  }, [refreshError, reloadDataset]);

  useEffect(() => {
    let alive = true;
    const timers: ReturnType<typeof setTimeout>[] = [];
    const discover = async (meetingId: string) => {
      if ([...watchingRef.current.values()].some((watcher) => watcher.meetingId === meetingId)) return;
      try {
        const { items } = await readTasks(meetingId);
        if (!alive) return;
        const tasks = selectAnalysisRunTasks(items);
        if (tasks.length) {
          setTaskSnapshots((current) => ({ ...current, [meetingId]: tasks }));
          void watchAnalysis(meetingId, tasks[0].analysisRunId);
          return;
        }
      } catch (error) {
        if (alive) setPollingErrors((current) => ({ ...current, [meetingId]: error instanceof Error ? error.message : "无法读取分析状态" }));
      }
      if (alive) timers.push(setTimeout(() => void discover(meetingId), 2_000));
    };
    for (const meeting of meetings) {
      if (meeting.status === "分析中") void discover(meeting.id);
    }
    return () => { alive = false; timers.forEach(clearTimeout); };
  }, [meetings, readTasks, watchAnalysis]);

  return { watchAnalysis, readTasks, taskSnapshots, setTaskSnapshots, pollingErrors, setPollingErrors, refreshError, setRefreshError };
}

function MeetingsPage({
  meetings,
  analysisMonitor,
  dictionaries,
  packageProjects,
  onNavigate,
  source,
  reloadDataset,
}: {
  meetings: MeetingPackage[];
  dictionaries: DictionaryCollection;
  packageProjects: NonNullable<MvpDataset["packageProjects"]>;
  analysisMonitor: ReturnType<typeof useAnalysisMonitor>;
  onNavigate: NavigateTo;
  source: DataSourceMode;
  reloadDataset: ReloadDataset;
}) {
  const [createOpen, setCreateOpen] = useState(false);
  const [detailId, setDetailId] = useState<string>();
  const [exceptionDraft, setExceptionDraft] = useState<{ meetingId: string; version: number; text: string }>();
  const detail = meetings.find((item) => item.id === detailId);
  const setDetail = (meeting?: MeetingPackage) => {
    setExceptionDraft(undefined);
    setDetailId(meeting?.id);
  };
  const [fileList, setFileList] = useState<UploadFile[]>([]);
  const createNeedsException = needsPdfException(fileList.map((file) => materialTypeForFile(file.name)));
  const detailNeedsException = detail && needsPdfException(detail.materials) && !detail.pdfExceptionReason?.trim();
  const [uploadStatuses, setUploadStatuses] = useState<
    Record<string, UploadState>
  >({});
  const [createdPackageId, setCreatedPackageId] = useState<string>();
  const [createdExceptionReason, setCreatedExceptionReason] = useState("");
  // 同一创建弹窗会话的幂等键：超时重试复用，服务端去重防重复建包。
  const [createRequestId, setCreateRequestId] = useState<string>();
  const [createUncertain, setCreateUncertain] = useState(false);
  const createInFlight = useRef(false);
  const [submitting, setSubmitting] = useState(false);
  const packageDetailsLocked = submitting || createUncertain || Boolean(createdPackageId);
  const [submitStage, setSubmitStage] = useState("");
  const [analysisBusyId, setAnalysisBusyId] = useState<string>();
  const [stopBusyId, setStopBusyId] = useState<string>();
  const [supplementBusyId, setSupplementBusyId] = useState<string>();
  const [supplementPercent, setSupplementPercent] = useState<number>();
  const [uploadPercent, setUploadPercent] = useState<Record<string, number | undefined>>({});
  const [form] = Form.useForm();
  const { watchAnalysis, readTasks, taskSnapshots, setTaskSnapshots, pollingErrors, setPollingErrors, refreshError, setRefreshError } = analysisMonitor;
  useEffect(() => {
    if (!detailId || detail?.status === "分析中") return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const { items } = await readTasks(detailId);
        if (!alive) return;
        setTaskSnapshots((current) => ({ ...current, [detailId]: items }));
        setPollingErrors((current) => ({ ...current, [detailId]: undefined }));
        if (items.length && !analysisOutcome(items)) {
          void watchAnalysis(detailId, items[0].analysisRunId);
          void reloadDataset().catch((error) => setRefreshError(error instanceof Error ? error.message : "资料包刷新失败"));
        }
      } catch (error) {
        if (alive) setPollingErrors((current) => ({ ...current, [detailId]: error instanceof Error ? error.message : "无法读取分析状态" }));
        if (alive) timer = setTimeout(() => void tick(), 2_000);
      }
    };
    void tick();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [detailId, detail?.status, detail?.version, readTasks, setPollingErrors, setTaskSnapshots, watchAnalysis, reloadDataset, setRefreshError]);

  const liveRunTasks = detailId ? selectAnalysisRunTasks(taskSnapshots[detailId] ?? []) : [];

  const resetCreateDialog = () => {
    setCreateOpen(false);
    setCreatedPackageId(undefined);
    setCreatedExceptionReason("");
    setCreateRequestId(undefined);
    setCreateUncertain(false);
    setFileList([]);
    setUploadStatuses({});
    setUploadPercent({});
    setSubmitStage("");
    form.resetFields();
  };

  const handleCreate = async (values: {
    projectId: string;
    title: string;
    customer: string;
    date: string;
    dataClass: MeetingPackage["dataClass"];
    pdfExceptionReason?: string;
    attendeeName?: string;
    attendeeRole?: string;
    attendeeOrganization?: string;
    attendeeFunction?: string;
  }) => {
    if (createInFlight.current) return;
    if (!fileList.length) {
      message.error("请至少选择一份会议材料后再创建资料包");
      return;
    }
    createInFlight.current = true;
    setSubmitting(true);
    let createdId = createdPackageId ?? "";
    try {
      if (!createdId) {
        setSubmitStage("正在创建资料包…");
        // 每个逻辑提交一个幂等键；同弹窗内重试（如超时后）复用同一个键。
        const requestId =
          createRequestId ??
          (globalThis.crypto?.randomUUID?.() ??
            `pkg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`);
        setCreateRequestId(requestId);
        const created = await createMeetingPackage({
          ...values, pdfExceptionReason: createNeedsException ? values.pdfExceptionReason : undefined,
        }, requestId);
        createdId = created.id;
        setCreatedPackageId(created.id);
        setCreatedExceptionReason(created.pdf_exception_reason?.trim() ?? "");
      }

      const pendingIds = new Set(
        pendingUploadIds(
          fileList.map((item) => item.uid),
          uploadStatuses,
        ),
      );
      const pendingFiles = fileList.filter((item) => pendingIds.has(item.uid));
      for (let index = 0; index < pendingFiles.length; index += 1) {
        const currentFile = pendingFiles[index];
        const selected = currentFile.originFileObj;
        if (!selected) {
          throw new Error(`无法读取文件：${currentFile.name}`);
        }
        setUploadStatuses((current) => ({
          ...current,
          [currentFile.uid]: "上传中",
        }));
        setSubmitStage(`正在上传待处理材料 ${index + 1}/${pendingFiles.length}…`);
        try {
          setUploadPercent((current) => ({ ...current, [currentFile.uid]: undefined }));
          await uploadMeetingMaterial(createdId, selected as File, (percent) => {
            setUploadPercent((current) => ({ ...current, [currentFile.uid]: percent }));
          });
          setUploadStatuses((current) => ({
            ...current,
            [currentFile.uid]: "已上传",
          }));
        } catch (error) {
          setUploadStatuses((current) => ({
            ...current,
            [currentFile.uid]: "失败",
          }));
          throw error;
        }
      }

      // A retry can change the remaining uploads, e.g. removing a failed PDF.
      if (createdPackageId && createNeedsException && !createdExceptionReason && values.pdfExceptionReason?.trim()) {
        const latest = await loadMeetingPackage(createdId);
        if (!latest.pdf_exception_reason?.trim()) {
          await savePdfExceptionReason(createdId, latest.version, values.pdfExceptionReason);
        }
        setCreatedExceptionReason(latest.pdf_exception_reason?.trim() || values.pdfExceptionReason.trim());
      }
      setSubmitStage("资料已上传，正在提交分析…");
      const analysis = await analyzeMeetingPackage(createdId);
      resetCreateDialog();
      message.success({ key: `analysis-${createdId}`, content: "分析已提交，完成后会自动提示" });
      void watchAnalysis(createdId, analysis.analysis_run.id);
      void reloadDataset().catch((error) => {
        setRefreshError(error instanceof Error ? error.message : "列表刷新失败");
      });
    } catch (error) {
      const reason =
        error instanceof Error ? error.message : "本地API暂不可用";
      if (error instanceof WriteOutcomeUnknownError) {
        if (!createdId) setCreateUncertain(true);
        message.warning(createdId ? `资料包 ${createdId} 已创建。${reason}` : reason, 6);
      } else {
        message.error(createdId ? `资料包 ${createdId} 已创建，后续处理遇到错误：${reason}` : reason, 6);
      }
      void reloadDataset().catch((refreshError) => {
        setRefreshError(refreshError instanceof Error ? refreshError.message : "列表刷新失败");
      });
    } finally {
      createInFlight.current = false;
      setSubmitting(false);
      setSubmitStage("");
    }
  };

  const columns: TableColumnsType<MeetingPackage> = [
    {
      title: "会议资料包",
      dataIndex: "title",
      width: 290,
      render: (_, record) => (
        <button
          type="button"
          className="table-title-button"
          onClick={() => setDetail(record)}
        >
          <strong>{record.title}</strong>
          <span>{record.id}</span>
        </button>
      ),
    },
    {
      title: "客户／日期",
      width: 130,
      render: (_, record) => (
        <div className="table-stack">
          <strong>{record.customer}</strong>
          <span>{record.date}</span>
        </div>
      ),
    },
    {
      title: "材料",
      width: 200,
      render: (_, record) => (
        <Space size={[4, 4]} wrap>
          {record.materials.length
            ? record.materials.map((item) => <Tag key={item}>{item}</Tag>)
            : <span className="muted">尚未上传</span>}
        </Space>
      ),
    },
    {
      title: "处理状态",
      width: 150,
      render: (_, record) => (
        <div className="table-stack">
          <StatusTag value={record.status} />
          <Progress percent={record.progress} size="small" />
        </div>
      ),
    },
    {
      title: "当前步骤／风险",
      render: (_, record) => (
        <div className="table-stack">
          <strong>{record.currentStep}</strong>
          {record.warning ? (
            <span className="warning-copy">
              <WarningOutlined /> {record.warning}
            </span>
          ) : (
            <span>更新于 {record.updatedAt}</span>
          )}
        </div>
      ),
    },
    {
      title: "操作",
      fixed: "right",
      width: 108,
      render: (_, record) => (
        <Button
          type="link"
          onClick={() => {
            if (record.status === "待身份校验") {
              onNavigate("speakers", record.id);
            } else if (record.status === "待意向确认") {
              onNavigate("insights", record.id);
            } else {
              setDetail(record);
            }
          }}
        >
          {record.status === "待身份校验"
            ? "去校验"
            : record.status === "待意向确认"
              ? "去确认"
              : "查看"}
        </Button>
      ),
    },
  ];

  const uploadProps: UploadProps = {
    multiple: true,
    beforeUpload: () => false,
    fileList,
    onChange: ({ fileList: nextFileList }) => {
      setFileList(nextFileList);
      setUploadStatuses((current) => {
        const next = { ...current };
        nextFileList.forEach((item) => {
          next[item.uid] ??= "待上传";
        });
        Object.keys(next).forEach((uid) => {
          if (!nextFileList.some((item) => item.uid === uid)) delete next[uid];
        });
        return next;
      });
    },
    onRemove: (file) => {
      if (uploadStatuses[file.uid] === "已上传") {
        message.warning("该材料已写入资料包，不能从重试列表移除");
        return false;
      }
      setFileList((current) => current.filter((item) => item.uid !== file.uid));
      return true;
    },
    accept: ".mp3,.wav,.m4a,.mp4,.txt,.md,.docx,.srt,.vtt,.pdf",
    itemRender: (_originNode, file, _files, actions) => {
      const rawSize = file.size ?? file.originFileObj?.size ?? 0;
      const sizeLabel =
        rawSize >= 1024 * 1024
          ? `${(rawSize / 1024 / 1024).toFixed(1)} MB`
          : `${Math.max(1, Math.round(rawSize / 1024))} KB`;
      const status = uploadStatuses[file.uid] ?? "待上传";
      return (
        <div className="upload-file-row">
          <FileTextOutlined />
          <div>
            <strong>{file.name}</strong>
            <span>{materialTypeForFile(file.name)} · {sizeLabel}</span>
          </div>
          <Tag
            color={
              status === "已上传"
                ? "success"
                : status === "失败"
                  ? "error"
                  : status === "上传中"
                    ? "processing"
                    : "default"
            }
          >
            {status === "上传中" ? uploadProgressLabel(uploadPercent[file.uid]) : status}
          </Tag>
          <Button
            type="text"
            size="small"
            disabled={submitting || status === "已上传"}
            onClick={actions.remove}
          >
            移除
          </Button>
        </div>
      );
    },
  };

  const triggerAnalysis = async (meeting: MeetingPackage) => {
    if (analysisBusyId || meeting.status === "分析中") return;
    const meetingId = meeting.id;
    setAnalysisBusyId(meetingId);
    try {
      if (detailNeedsException) {
        if (!exceptionDraft?.text.trim()) return;
        await savePdfExceptionReason(meetingId, exceptionDraft.version, exceptionDraft.text);
      }
      const result = await analyzeMeetingPackage(meetingId, !detailNeedsException);
      setDetail(undefined);
      message.success({
        key: `analysis-${meetingId}`,
        content: result.cancelled_runs ? "已停止旧任务，重新分析中" : "分析已提交，完成后会自动提示",
      });
      void watchAnalysis(meetingId, result.analysis_run.id);
      void reloadDataset().catch((error) => {
        setRefreshError(error instanceof Error ? error.message : "列表刷新失败");
      });
    } catch (error) {
      showWriteError(error, "启动分析任务");
      if (detailNeedsException) {
        try {
          const fresh = (await reloadDataset()).meetings.find((item) => item.id === meetingId);
          const version = fresh?.version;
          if (version != null) {
            setExceptionDraft((draft) => draft?.meetingId === meetingId ? { ...draft, version } : draft);
          }
        } catch (refreshError) {
          setRefreshError(refreshError instanceof Error ? refreshError.message : "资料包刷新失败");
        }
      }
    } finally {
      setAnalysisBusyId(undefined);
    }
  };

  const stopAnalysis = async (meetingId: string) => {
    setStopBusyId(meetingId);
    try {
      const result = await cancelMeetingPackageAnalysis(meetingId);
      const refreshed = await reloadDataset();
      setDetail(refreshed.meetings.find((item) => item.id === meetingId));
      if (result.cancelled_runs) {
        message.success("已请求停止分析任务，正在运行的阶段将在数秒内退出", 4);
      } else {
        message.info("当前没有排队或运行中的分析任务");
      }
    } catch (error) {
      showWriteError(error, "停止分析");
    } finally {
      setStopBusyId(undefined);
    }
  };

  const supplementMaterial = async (meetingId: string, file: File) => {
    setSupplementBusyId(meetingId);
    setSupplementPercent(undefined);
    try {
      await uploadMeetingMaterial(meetingId, file, setSupplementPercent);
      message.success(`${file.name} 已补充到资料包`);
      await reloadDataset().catch((error) => {
        setRefreshError(error instanceof Error ? error.message : "材料列表刷新失败");
      });
    } catch (error) {
      showWriteError(error, "补充会议材料");
    } finally {
      setSupplementBusyId(undefined);
    }
  };

  const [exportBusyFormat, setExportBusyFormat] = useState<
    "csv" | "xlsx" | "md" | undefined
  >();

  const exportDetail = async (format: "csv" | "xlsx" | "md") => {
    if (!detail || exportBusyFormat) return;
    setExportBusyFormat(format);
    try {
      const blob = await exportMeetingPackage(detail.id, format);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      const suffix =
        format === "xlsx" ? "xlsx" : format === "md" ? "md" : "csv";
      link.href = url;
      link.download = `意向宝-${detail.title}-${Date.now()}.${suffix}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      message.success(`已导出 ${suffix.toUpperCase()} 文件`);
    } catch (error) {
      const reason =
        error instanceof Error ? error.message : "本地API暂不可用";
      message.error(`导出失败：${reason}`);
    } finally {
      setExportBusyFormat(undefined);
    }
  };

  return (
    <div className="page-stack">
      <div className="page-toolbar">
        <div>
          <Tag color="blue">{meetings.length} 个资料包</Tag>
          <span>单场材料共同形成一个可追溯分析单元</span>
        </div>
        <Button
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => setCreateOpen(true)}
        >
          新建会议资料包
        </Button>
      </div>

      {refreshError ? (
        <p className="warning-copy" role="status">资料包状态刷新失败：{refreshError}。正在自动重试，当前显示上次成功读取的状态。</p>
      ) : null}

      <div className="workflow-strip">
        {[
          ["01", "创建与上传", "录音／录屏／纪要／PDF"],
          ["02", "AI分阶段处理", "转写、说话人、资料对齐"],
          ["03", "人工校验", "身份与意向逐条确认"],
          ["04", "进入规划看板", "正式状态与历史版本"],
        ].map(([index, title, copy], position) => (
          <React.Fragment key={index}>
            <div className="workflow-step">
              <span>{index}</span>
              <div><strong>{title}</strong><small>{copy}</small></div>
            </div>
            {position < 3 ? <ArrowRightOutlined /> : null}
          </React.Fragment>
        ))}
      </div>

      <Card className="content-card table-card">
        <Table
          rowKey="id"
          columns={columns}
          dataSource={meetings}
          pagination={{ pageSize: 6, hideOnSinglePage: true }}
          scroll={{ x: 1080 }}
        />
      </Card>

      <div className="rule-grid">
        <Card className="rule-card">
          <FileTextOutlined />
          <div>
            <strong>PDF配套规则</strong>
            <p>纯录音或转写稿原则上同步上传会议PDF；无PDF需人工确认后继续。</p>
          </div>
        </Card>
        <Card className="rule-card">
          <CloudUploadOutlined />
          <div>
            <strong>首期容量建议</strong>
            <p>会议不超过120分钟，单个音视频不超过2GB，PDF不超过100页。</p>
          </div>
        </Card>
        <Card className="rule-card">
          <SafetyCertificateOutlined />
          <div>
            <strong>数据属性先行</strong>
            <p>模拟、授权脱敏、真实敏感三类数据决定可使用的模型与导出边界。</p>
          </div>
        </Card>
      </div>

      <Modal
        open={createOpen}
        title="创建会议资料包"
        okText={
          submitting
            ? submitStage
            : createdPackageId
              ? "继续上传并处理"
              : createUncertain ? "核对创建结果并继续" : "创建并处理资料包"
        }
        cancelText="取消"
        width={680}
        confirmLoading={submitting}
        okButtonProps={{ disabled: !fileList.length || submitting }}
        closable={!submitting}
        maskClosable={!submitting}
        onCancel={() => {
          if (!submitting) resetCreateDialog();
        }}
        onOk={() => form.submit()}
      >
        <Form
          form={form}
          layout="vertical"
          initialValues={{ dataClass: "模拟数据", date: todayForDateInput(), projectId: packageProjects.length === 1 ? packageProjects[0].id : undefined }}
          onFinish={(values) => void handleCreate(values)}
        >
          <div className="form-grid">
            <Form.Item
              name="title"
              label="会议名称"
              rules={[{ required: true, message: "请输入会议名称" }]}
            >
              <Input
                disabled={packageDetailsLocked}
                placeholder="例如：客户A 27英寸新技术规划交流"
              />
            </Form.Item>
            <Form.Item name="projectId" label="所属项目" rules={[{ required: true, message: "请选择所属项目" }]}>
              <Select disabled={packageDetailsLocked} options={packageProjects.map((item) => ({ value: item.id, label: item.name }))} />
            </Form.Item>
            <Form.Item
              name="customer"
              label="客户"
              rules={[{ required: true, message: "请选择客户" }]}
            >
              <Select
                disabled={packageDetailsLocked}
                options={dictionaries.customers.filter((item) => item.status === "启用").map((item) => ({ value: item.id, label: item.name }))}
              />
            </Form.Item>
            <Form.Item
              name="date"
              label="会议日期"
              rules={[{ required: true }]}
            >
              <Input disabled={packageDetailsLocked} type="date" />
            </Form.Item>
            <Form.Item
              name="dataClass"
              label="数据属性"
              rules={[{ required: true }]}
            >
              <Select
                disabled={packageDetailsLocked}
                options={[
                  "模拟数据",
                  "授权脱敏数据",
                  "企业真实敏感数据",
                ].map((item) => ({ value: item, label: item }))}
              />
            </Form.Item>
          </div>
          <div className="form-subheading">
            <div>
              <strong>参会人信息</strong>
              <span>可选填一人，后续可继续补充与校验</span>
            </div>
          </div>
          <div className="form-grid">
            <Form.Item name="attendeeName" label="姓名／脱敏称呼">
              <Input
                disabled={packageDetailsLocked}
                placeholder="例如：赵总"
              />
            </Form.Item>
            <Form.Item name="attendeeRole" label="角色／职务">
              <Input
                disabled={packageDetailsLocked}
                placeholder="例如：产品规划负责人"
              />
            </Form.Item>
            <Form.Item name="attendeeOrganization" label="组织">
              <Input
                disabled={packageDetailsLocked}
                placeholder="例如：客户A 产品中心"
              />
            </Form.Item>
            <Form.Item name="attendeeFunction" label="客户职能">
              <Select
                allowClear
                disabled={packageDetailsLocked}
                placeholder="请选择"
                options={dictionaries.functions.filter((item) => item.status === "启用").map((item) => ({ value: item.id, label: item.name }))}
              />
            </Form.Item>
          </div>
          <Form.Item
            label="会议材料"
            required
            help="使用服务端返回的真实资料包编号逐个上传；模型调用范围由后端按照数据属性和活动模型策略校验"
          >
            <Upload.Dragger {...uploadProps} disabled={submitting || createUncertain}>
              <p className="ant-upload-drag-icon"><InboxOutlined /></p>
              <p className="ant-upload-text">拖拽或点击选择会议材料</p>
              <p className="ant-upload-hint">
                支持录音、MP4录屏、转写稿、人工纪要和PDF
              </p>
            </Upload.Dragger>
          </Form.Item>
          {createNeedsException && createdExceptionReason ? <p>已确认无 PDF 原因：{createdExceptionReason}</p> : createNeedsException ? (
            <Form.Item name="pdfExceptionReason" label="负责人确认无会议 PDF 的原因" preserve={false}
              rules={[{ required: true, whitespace: true, message: "请填写无 PDF 原因，或补充会议 PDF" }]}>
              <Input.TextArea disabled={submitting || createUncertain} maxLength={1000} rows={2}
                placeholder="例如：本次为电话交流，未使用演示材料" />
            </Form.Item>
          ) : null}
          <div className="modal-note">
            <SafetyCertificateOutlined />
            {createdPackageId
              ? `资料包 ${createdPackageId} 已创建；再次提交只重试失败或待上传材料，不会重复建包。`
              : createUncertain
                ? "创建结果待核对。点击“核对创建结果并继续”可使用原请求编号获取资料包并继续上传。"
                : `当前为${source === "api" ? "本地API连接" : "前端演示"}模式。企业真实敏感数据只能在本地或企业内网处理。`}
          </div>
        </Form>
      </Modal>

      <Drawer
        title="会议资料包详情"
        open={Boolean(detail)}
        onClose={() => setDetail(undefined)}
        size={520}
      >
        {detail ? (
          <div className="meeting-detail">
            <span className="simulation-flag">{detail.dataClass}</span>
            <Title level={3}>{detail.title}</Title>
            <Descriptions
              column={1}
              items={[
                { key: "id", label: "资料包编号", children: detail.id },
                { key: "customer", label: "客户", children: detail.customer },
                { key: "date", label: "会议日期", children: detail.date },
                { key: "duration", label: "时长", children: detail.duration },
                ...(detail.pdfExceptionReason?.trim()
                  ? [{ key: "pdfException", label: "无会议 PDF 原因", children: detail.pdfExceptionReason }] : []),
                {
                  key: "materials",
                  label: "材料",
                  children: detail.materials.join("、") || "尚未上传",
                },
                {
                  key: "technology",
                  label: "技术候选",
                  children: detail.technologies.join("、") || "待解析",
                },
                {
                  key: "platform",
                  label: "平台候选",
                  children: detail.platforms.join("、") || "待解析",
                },
              ]}
            />
            <div className="material-detail-list">
              <div className="material-detail-list__head">
                <strong>材料预检</strong>
                <Tag
                  color={
                    detail.materialCompleteness === "完整"
                      ? "success"
                      : detail.materialCompleteness === "资料不完整"
                        ? "warning"
                        : "default"
                  }
                >
                  {detail.materialCompleteness ?? "待检查"}
                </Tag>
              </div>
              {detail.materialFiles?.length ? (
                detail.materialFiles.map((file) => (
                  <div className="material-detail-item" key={file.id}>
                    <FileTextOutlined />
                    <div>
                      <strong>{file.name}</strong>
                      <span>
                        {file.type} · {formatFileSize(file.sizeBytes)}
                      </span>
                    </div>
                    <Tag>{file.parseStatus}</Tag>
                  </div>
                ))
              ) : (
                <p>尚无服务端材料明细；请补充材料后刷新。</p>
              )}
              {detail.warning ? (
                <p className="warning-copy">
                  <WarningOutlined /> {detail.warning}
                </p>
              ) : null}
            </div>
            <div className="detail-progress">
              <strong>{detail.currentStep}</strong>
              {liveRunTasks.some(hasUnalignedMaterials) ? (
                <p className="warning-copy" role="status">
                  {analysisOutcome(liveRunTasks) === "completed" ? "已完成，有未对齐项。" : "部分资料未对齐。"}
                  已成功的对齐结果保留，未完成的对齐不作为证据；详情见“资料对齐”阶段。
                </p>
              ) : null}
              <Progress percent={detail.progress} />
              <p className="analysis-status-meta">资料包更新：{formatTaskTime(detail.updatedAt)}</p>
              {pollingErrors[detail.id] || refreshError ? (
                <p className="warning-copy" role="status">
                  状态暂时无法刷新：{pollingErrors[detail.id] || refreshError}。保留上次结果并自动重试；当前无法据此判断后台任务是否已结束。
                </p>
              ) : null}
              {liveRunTasks.length ? (
                <div className="stage-progress-list">
                  <p className="analysis-status-meta">分析批次：{liveRunTasks[0].analysisRunId} · {analysisRunStatusLabel(liveRunTasks)}</p>
                  {liveRunTasks.map((task) => {
                    const subText = describeProcessingTask(task);
                    const unrecognized = unrecognizedAsrSegments(task);
                    const unaligned = unalignedMaterialBatches(task);
                    return (
                      <div className="stage-progress-item" key={task.id}>
                        <div className="stage-progress-row">
                        <span className="stage-progress-row__name">
                          {task.stage}
                        </span>
                        <Progress
                          percent={task.progress}
                          size="small"
                          style={{ flex: 1, margin: "0 6px" }}
                        />
                        <Tag
                          color={
                            task.status === "已完成"
                              ? hasUnalignedMaterials(task) ? "warning" : "success"
                              : task.status === "不适用"
                                ? "default"
                                : task.status === "处理失败"
                                  ? "error"
                                  : task.status === "处理中"
                                    ? "processing"
                                    : "default"
                          }
                        >
                          {processingTaskStatusLabel(task)}
                        </Tag>
                        </div>
                        {subText ? <p className="analysis-status-meta">{subText}</p> : null}
                        {task.stage === "意向抽取" && analysisOutcome(liveRunTasks) === "completed" &&
                          Number(task.result?.evidence_source_review_count) > 0 ? (
                          <EvidenceSourceReview key={task.analysisRunId} runId={task.analysisRunId} packageVersion={detail.version} dictionaries={dictionaries}
                            onSaved={() => { void reloadDataset().catch((error) =>
                              setRefreshError(error instanceof Error ? error.message : "资料包刷新失败")); }} />
                        ) : null}
                        {unrecognized.length ? (
                          <details className="analysis-status-meta">
                            <summary>查看 {unrecognized.length} 个未识别片段</summary>
                            <p>这些片段的转写内容已留空，不用于提取意向，其余材料继续分析。</p>
                            <ul>
                              {unrecognized.map((segment, index) => (
                                <li key={`${segment.location}-${index}`}>{segment.location}：{segment.reason}</li>
                              ))}
                            </ul>
                          </details>
                        ) : null}
                        {unaligned.length ? (
                          <details className="analysis-status-meta">
                            <summary>查看 {unaligned.length} 个未完成对齐的子批</summary>
                            <p>以下片段与部分资料的对齐未完成；已成功的对齐保留，后续分析继续。未完成的对齐不作为证据。</p>
                            <ul>
                              {unaligned.map((batch, index) => (
                                <li key={`${batch.location}-${index}`}>{batch.location}：{batch.reason}</li>
                              ))}
                            </ul>
                          </details>
                        ) : null}
                        <p className="analysis-status-meta">
                          最近更新：{formatTaskTime(task.updatedAt)}
                          {task.finishedAt ? ` · ${task.status === "处理失败" ? "失败" : task.status === "已取消" ? "取消" : "结束"}时间：${formatTaskTime(task.finishedAt)}` : ""}
                        </p>
                        {task.errorMessage ? (
                          <p className={task.status === "处理失败" ? "analysis-stage-error" : "warning-copy"} role={task.status === "处理失败" ? "alert" : "note"}>
                            {task.stage}：{task.errorMessage}
                          </p>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              ) : null}
              <Upload
                accept=".mp3,.wav,.m4a,.mp4,.txt,.md,.docx,.srt,.vtt,.pdf"
                showUploadList={false}
                beforeUpload={(file) => {
                  void supplementMaterial(detail.id, file as File);
                  return Upload.LIST_IGNORE;
                }}
              >
                <Button
                  block
                  icon={<CloudUploadOutlined />}
                  loading={supplementBusyId === detail.id}
                >
                  {supplementBusyId === detail.id ? uploadProgressLabel(supplementPercent) : "补充会议材料"}
                </Button>
              </Upload>
              {detailNeedsException ? (
                <div>
                  <label htmlFor="meeting-pdf-exception">负责人确认无会议 PDF 的原因</label>
                  <Input.TextArea id="meeting-pdf-exception" maxLength={1000} rows={2}
                    disabled={Boolean(analysisBusyId) || detail.version == null}
                    value={exceptionDraft?.text ?? ""}
                    placeholder="填写原因后可直接使用已上传的录音或转写稿"
                    onChange={(event) => {
                      if (detail.version != null) setExceptionDraft({
                        meetingId: detail.id, version: exceptionDraft?.version ?? detail.version, text: event.target.value,
                      });
                    }} />
                </div>
              ) : null}
              <Button
                type="primary"
                icon={<PlayCircleOutlined />}
                loading={analysisBusyId === detail.id}
                disabled={!detail.materials.length || detail.status === "分析中" || Boolean(supplementBusyId) || Boolean(detailNeedsException && !exceptionDraft?.text.trim())}
                onClick={() => void triggerAnalysis(detail)}
              >
                {detail.status === "分析中" ? "分析进行中" : detailNeedsException ? "确认无 PDF 并启动分析" :
                  liveRunTasks.length ? "重新分析" : "启动 AI 分析"}
              </Button>
              {detail.status === "待身份校验" || detail.status === "待意向确认" ? (
                <Button onClick={() => onNavigate(detail.status === "待身份校验" ? "speakers" : "insights", detail.id)}>
                  {detail.status === "待身份校验" ? "核对本次说话人" : "核对本次意向"}
                </Button>
              ) : null}
              {detail.status === "分析中" ? (
                <Button
                  danger
                  icon={<StopOutlined />}
                  loading={stopBusyId === detail.id}
                  onClick={() => void stopAnalysis(detail.id)}
                >
                  停止分析
                </Button>
              ) : null}
              <div className="detail-export-row">
                <span>结果导出</span>
                <Space wrap>
                  <Button
                    size="small"
                    loading={exportBusyFormat === "csv"}
                    disabled={Boolean(exportBusyFormat)}
                    onClick={() => void exportDetail("csv")}
                  >
                    CSV
                  </Button>
                  <Button
                    size="small"
                    loading={exportBusyFormat === "xlsx"}
                    disabled={Boolean(exportBusyFormat)}
                    onClick={() => void exportDetail("xlsx")}
                  >
                    Excel
                  </Button>
                  <Button
                    size="small"
                    loading={exportBusyFormat === "md"}
                    disabled={Boolean(exportBusyFormat)}
                    onClick={() => void exportDetail("md")}
                  >
                    Markdown
                  </Button>
                </Space>
              </div>
              <p className="identity-boundary">
                后端将根据资料数据属性与当前活动模型决定是否允许处理；不满足安全策略时会明确拒绝，不会自动降级或外发。
              </p>
            </div>
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}

function SpeakersPage({
  speakers,
  meetings,
  meetingId,
  canPlayAudio,
  functions,
  onNavigate,
  onMeetingChange,
  reloadDataset,
}: {
  speakers: SpeakerSegment[];
  meetings: MeetingPackage[];
  meetingId?: string;
  canPlayAudio: boolean;
  functions: DictionaryCollection["functions"];
  onNavigate: NavigateTo;
  onMeetingChange: (packageId: string) => void;
  reloadDataset: ReloadDataset;
}) {
  const scopedSpeakers = useMemo(
    () => speakers.filter((item) => item.meetingId === meetingId),
    [meetingId, speakers],
  );
  const availableMeetings = useMemo(
    () =>
      meetings.filter((meeting) =>
        speakers.some((speaker) => speaker.meetingId === meeting.id),
      ),
    [meetings, speakers],
  );
  const [activeSpeakerId, setActiveSpeakerId] = useState<string>();
  const [confirmBusyId, setConfirmBusyId] = useState<string>();
  const [drafts, setDrafts] = useState<Record<string, Partial<Pick<SpeakerSegment, "alias" | "role" | "organization" | "functionName">>>>({});
  const [reviewedSpeakerIds, setReviewedSpeakerIds] = useState(() => new Map<string, number>());
  const persistedSpeaker =
    scopedSpeakers.find((item) => item.id === activeSpeakerId) ??
    scopedSpeakers.find((item) => !item.confirmed) ??
    scopedSpeakers[0];
  const activeSpeaker = persistedSpeaker && !persistedSpeaker.confirmed
    ? { ...persistedSpeaker, ...drafts[persistedSpeaker.id] }
    : persistedSpeaker;
  const activeMeeting = meetings.find((meeting) => meeting.id === meetingId);
  const { details, retry: retrySegments } = useSpeakerSegments(activeSpeaker?.id, activeSpeaker?.version);

  const updateField = (
    id: string,
    field: "alias" | "role" | "organization" | "functionName",
    value: string,
  ) => {
    setReviewedSpeakerIds((current) => {
      if (!current.has(id)) return current;
      const next = new Map(current);
      next.delete(id);
      return next;
    });
    setDrafts((current) => ({ ...current, [id]: { ...current[id], [field]: value } }));
  };

  const confirmIdentity = async (speaker: SpeakerSegment) => {
    if (confirmBusyId) return;
    try {
      if (reviewedSpeakerIds.get(speaker.id) !== speaker.version) {
        throw new Error("请先勾选已核对参会名单、称呼与发言内容");
      }
      const selectedFunction = functions.find((item) => item.status === "启用" && item.name === speaker.functionName);
      if (!selectedFunction) throw new Error("请选择已启用的客户职能");
      const identity = {
        ...prepareSpeakerIdentity(speaker),
        functionId: selectedFunction.id,
      };
      if (!Number.isInteger(speaker.version) || speaker.version < 1) {
        throw new Error("说话人版本无效，请刷新后重试");
      }
      setConfirmBusyId(speaker.id);
      await confirmSpeakerIdentity(speaker.id, speaker.version, identity);
      setDrafts((current) => {
        const next = { ...current };
        delete next[speaker.id];
        return next;
      });
      setReviewedSpeakerIds((current) => {
        const next = new Map(current);
        next.delete(speaker.id);
        return next;
      });
      const refreshed = await reloadDataset().catch(() => undefined);
      if (!refreshed?.speakers.some((entry) => entry.id === speaker.id && entry.confirmed)) {
        message.warning("身份已提交，请刷新页面核对最新状态");
        return;
      }
      const next = refreshed.speakers.find((entry) => entry.meetingId === speaker.meetingId && !entry.confirmed);
      setActiveSpeakerId((current) => current === activeSpeakerId ? next?.id ?? speaker.id : current);
      message.success({ key: "speaker-confirm", content: `${speaker.alias} 身份已确认`, duration: 1.5 });
    } catch (error) {
      showWriteError(error, "确认说话人身份");
    } finally {
      setConfirmBusyId(undefined);
    }
  };

  const pending = scopedSpeakers.filter((item) => !item.confirmed).length;
  const [mergeMode, setMergeMode] = useState(false);
  const [selectedMergeIds, setSelectedMergeIds] = useState<Set<string>>(
    () => new Set(),
  );
  const [splitSpeakerId, setSplitSpeakerId] = useState<string>();
  const splitOpen = Boolean(splitSpeakerId && splitSpeakerId === activeSpeaker?.id);
  const [splitSelectedIds, setSplitSelectedIds] = useState<Set<string>>(
    () => new Set(),
  );
  const [speakerBusyId, setSpeakerBusyId] = useState<
    string | "merge" | "split"
  >();
  const writing = Boolean(confirmBusyId || speakerBusyId);
  const mergeIds = scopedSpeakers
    .filter((item) => selectedMergeIds.has(item.id) && !item.confirmed && item.id !== activeSpeaker?.id)
    .map((item) => item.id);

  const toggleMergeSelect = (id: string) => {
    setSelectedMergeIds((current) => {
      const next = new Set(current);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const handleMerge = async () => {
    if (!activeSpeaker || !meetingId || writing || !mergeIds.length) return;
    setSpeakerBusyId("merge");
    try {
      await mergeSpeakers({
        packageId: meetingId,
        keepSpeakerId: activeSpeaker.id,
        mergeSpeakerIds: mergeIds,
      });
      setMergeMode(false);
      setSelectedMergeIds(new Set());
      await reloadDataset();
      message.success("说话人已合并到当前片段");
    } catch (error) {
      showWriteError(error, "合并说话人");
    } finally {
      setSpeakerBusyId(undefined);
    }
  };

  const openSplit = (speakerId: string) => {
    setSplitSpeakerId(speakerId);
    setSplitSelectedIds(new Set());
  };

  const confirmSplit = async () => {
    if (!splitOpen || !splitSpeakerId || !meetingId || !splitSelectedIds.size) return;
    setSpeakerBusyId("split");
    try {
      await splitSpeaker({
        packageId: meetingId,
        speakerId: splitSpeakerId,
        segmentIds: [...splitSelectedIds],
      });
      setSplitSpeakerId(undefined);
      await reloadDataset();
      message.success("所选片段已拆分为新的说话人");
    } catch (error) {
      showWriteError(error, "拆分说话人");
    } finally {
      setSpeakerBusyId(undefined);
    }
  };

  return (
    <div className="page-stack">
      <div className="page-toolbar">
        <div>
          <Tag color={pending ? "gold" : "success"}>
            {pending ? `${pending} 个身份待校验` : "身份校验已完成"}
          </Tag>
          <span>
            {activeMeeting?.title ?? "请选择会议资料包"} · 本场会议内识别，不建立跨会议声纹库
          </span>
        </div>
        <Space wrap>
          <Button
            icon={<MergeOutlined />}
            disabled={writing || scopedSpeakers.length < 2 || splitOpen}
            onClick={() => {
              setMergeMode((current) => !current);
              setSelectedMergeIds(new Set());
            }}
          >
            {mergeMode ? "退出合并" : "合并说话人"}
          </Button>
          {mergeMode ? (
            <Button
              type="primary"
              danger
              loading={speakerBusyId === "merge"}
              disabled={
                writing || !activeSpeaker || !mergeIds.length
              }
              onClick={() => void handleMerge()}
            >
              合并 {mergeIds.length} 个到「{activeSpeaker?.speakerCode ?? ""}」
            </Button>
          ) : null}
          <Select
            value={meetingId}
            placeholder="选择会议资料包"
            disabled={writing}
            onChange={(id) => {
              setSplitSpeakerId(undefined);
              setActiveSpeakerId(undefined);
              setMergeMode(false);
              setSelectedMergeIds(new Set());
              onMeetingChange(id);
            }}
            options={availableMeetings.map((meeting) => ({
              value: meeting.id,
              label: meeting.title,
            }))}
            style={{ minWidth: 240 }}
          />
          <Button
            type="primary"
            disabled={writing || !meetingId || pending > 0 || !scopedSpeakers.length}
            onClick={() => onNavigate("insights", meetingId)}
          >
            进入意向确认 <ArrowRightOutlined />
          </Button>
        </Space>
      </div>

      <div className="speaker-workbench">
        <Card className="content-card speaker-list-panel">
          <SectionHeading eyebrow="DIARIZATION" title="说话人片段" />
          <div className="speaker-list">
            {scopedSpeakers.map((speaker, index) => (
              <button
                type="button"
                key={speaker.id}
                className={`speaker-list-item ${
                  activeSpeaker?.id === speaker.id ? "is-active" : ""
                } ${mergeMode ? "is-merging" : ""}`}
                aria-label={`选择${speaker.speakerCode}片段`}
                aria-pressed={mergeMode ? mergeIds.includes(speaker.id) : activeSpeaker?.id === speaker.id}
                disabled={writing || (mergeMode && (speaker.id === activeSpeaker?.id || speaker.confirmed))}
                title={speaker.speakerCode}
                onClick={() =>
                  mergeMode
                    ? toggleMergeSelect(speaker.id)
                    : setActiveSpeakerId(speaker.id)
                }
              >
                {mergeMode ? (
                  <span aria-hidden="true">{mergeIds.includes(speaker.id) ? "☑" : "☐"}</span>
                ) : null}
                <div className="speaker-avatar">
                  {speaker.speakerCode.length > 11 ? index + 1 : speaker.speakerCode.replace("Speaker ", "")}
                </div>
                <div className="speaker-list-item__meta">
                  <strong>{speaker.confirmed ? speaker.alias : speaker.speakerCode}</strong>
                  <span>{speaker.timeRange}</span>
                </div>
                {speaker.confirmed ? (
                  <CheckCircleFilled className="speaker-confirmed" />
                ) : (
                  <Badge status="warning" />
                )}
              </button>
            ))}
            {!scopedSpeakers.length ? (
              <Empty description="当前资料包暂无说话人片段" />
            ) : null}
            {mergeMode ? (
              <p className="merge-hint">
                勾选要合并的说话人，点击顶部按钮合并到当前片段；保留片段会自动合并其转写。
              </p>
            ) : null}
          </div>
        </Card>

        <Card className="content-card transcript-panel">
          {activeSpeaker ? (
            <>
              <div className="transcript-quote">
                <span>转写片段</span>
                {!details?.segments?.length && activeSpeaker.excerpt ? <blockquote>“{activeSpeaker.excerpt}”</blockquote> : null}
                {!splitOpen ? <SpeakerClips key={`${activeSpeaker.id}:${activeSpeaker.version}`}
                  speakerId={activeSpeaker.id} details={details} canPlay={canPlayAudio} retry={retrySegments} /> : null}
              </div>
              <div className="speaker-basis">
                <ApiOutlined />
                <div>
                  <strong>AI推荐依据</strong>
                  <p>{activeSpeaker.recommendationBasis}</p>
                </div>
                <ConfidenceMark value={activeSpeaker.confidence} />
              </div>
              <Button
                size="small"
                icon={<ScissorOutlined />}
                loading={speakerBusyId === "split"}
                disabled={writing || mergeMode || !details?.segments?.length}
                onClick={() => openSplit(activeSpeaker.id)}
              >
                拆分此说话人
              </Button>
            </>
          ) : (
            <Empty description="暂无说话人片段" />
          )}
        </Card>

        <Card className="content-card identity-panel">
          {activeSpeaker ? (
            <>
              <SectionHeading
                eyebrow="HUMAN CHECK"
                title="身份与职能"
                action={
                  activeSpeaker.confirmed ? (
                    <Tag icon={<CheckCircleOutlined />} color="success">
                      已人工确认
                    </Tag>
                  ) : null
                }
              />
              <div className="identity-form">
                <label>
                  姓名／脱敏称呼
                  <Input
                    disabled={activeSpeaker.confirmed || confirmBusyId === activeSpeaker.id}
                    value={activeSpeaker.alias}
                    onChange={(event) =>
                      updateField(activeSpeaker.id, "alias", event.target.value)
                    }
                  />
                </label>
                <label>
                  角色／职务
                  <Input
                    disabled={activeSpeaker.confirmed || confirmBusyId === activeSpeaker.id}
                    value={activeSpeaker.role}
                    onChange={(event) =>
                      updateField(activeSpeaker.id, "role", event.target.value)
                    }
                  />
                </label>
                <label>
                  组织
                  <Input
                    disabled={activeSpeaker.confirmed || confirmBusyId === activeSpeaker.id}
                    value={activeSpeaker.organization}
                    onChange={(event) =>
                      updateField(
                        activeSpeaker.id,
                        "organization",
                        event.target.value,
                      )
                    }
                  />
                </label>
                <label>
                  客户职能
                  <Select
                    disabled={activeSpeaker.confirmed || confirmBusyId === activeSpeaker.id}
                    value={activeSpeaker.functionName}
                    onChange={(value) =>
                      updateField(activeSpeaker.id, "functionName", value)
                    }
                    options={functions.filter((item) => item.status === "启用").map((item) => ({ value: item.name, label: item.name }))}
                  />
                </label>
              </div>
              <Checkbox
                className="identity-checkbox"
                checked={(reviewedSpeakerIds.get(activeSpeaker.id) === activeSpeaker.version)}
                disabled={activeSpeaker.confirmed || confirmBusyId === activeSpeaker.id}
                onChange={(event) => {
                  setReviewedSpeakerIds((current) => {
                    const next = new Map(current);
                    if (event.target.checked) next.set(activeSpeaker.id, activeSpeaker.version);
                    else next.delete(activeSpeaker.id);
                    return next;
                  });
                }}
              >
                已核对参会名单、称呼与发言内容
              </Checkbox>
              <Button
                type="primary"
                block
                size="large"
                icon={<CheckCircleOutlined />}
                loading={confirmBusyId === activeSpeaker.id}
                disabled={
                  activeSpeaker.confirmed ||
                  writing || mergeMode ||
                  !(reviewedSpeakerIds.get(activeSpeaker.id) === activeSpeaker.version)
                }
                onClick={() => void confirmIdentity(activeSpeaker)}
              >
                {activeSpeaker.confirmed ? "身份已确认" : "确认本场身份"}
              </Button>
              <p className="identity-boundary">
                职能无法确认的片段可以保留，但不会进入正式职能意向统计。
              </p>
            </>
          ) : null}
        </Card>
      </div>

      {splitOpen && activeSpeaker ? <Modal
        title="拆分说话人片段"
        open
        onCancel={() => setSplitSpeakerId(undefined)}
        onOk={() => void confirmSplit()}
        okText="拆分所选片段"
        cancelText="取消"
        okButtonProps={{
          disabled: !splitSelectedIds.size || speakerBusyId === "split",
          loading: speakerBusyId === "split",
        }}
        width={640}
      >
        <p className="identity-boundary">
          选择要移出的转写片段；确认后这些片段将归入一个新的待确认说话人。
        </p>
        <SpeakerClips key={`${activeSpeaker.id}:${activeSpeaker.version}`}
          speakerId={activeSpeaker.id} details={details} canPlay={canPlayAudio} retry={retrySegments}
          selected={splitSelectedIds} onSelect={(id, checked) => setSplitSelectedIds((current) => {
            const next = new Set(current);
            if (checked) next.add(id);
            else next.delete(id);
            return next;
          })} />
      </Modal> : null}
    </div>
  );
}

function EvaluationPage({
  meetings,
  intents,
  evidence,
  dictionaries,
}: {
  meetings: MeetingPackage[];
  intents: IntentObservation[];
  evidence: Evidence[];
  dictionaries: DictionaryCollection;
}) {
  const [selectedMeetingId, setSelectedMeetingId] = useState<string>();
  const [goldenText, setGoldenText] = useState("");
  const [report, setReport] = useState<EvaluationReport>();
  const [busy, setBusy] = useState(false);

  const meetingObservations = useMemo(
    () =>
      selectedMeetingId
        ? intents.filter((item) => item.meetingId === selectedMeetingId)
        : [],
    [selectedMeetingId, intents],
  );

  const fillFromAiDraft = () => {
    if (!meetingObservations.length) return;
    setReport(undefined);
    setGoldenText(
      meetingObservations
        .map((item) => {
          const quote =
            evidence.find((entry) => entry.id === item.evidenceId)?.quote ??
            "";
          const functionId =
            dictionaries.functions.find(
              (entry) => entry.name === item.functionName,
            )?.id ?? "";
          return formatGoldenRecord({ quote, technology_id: item.technologyId, function_id: functionId,
            attitude_level: item.attitude, adoption_stage: item.adoptionStage });
        })
        .join("\n"),
    );
  };

  const handleRun = async () => {
    if (!selectedMeetingId) return;
    try {
      const golden = parseGoldenRecords(goldenText);
      if (!golden.length) {
        message.warning("请先填写至少一条金标准记录");
        return;
      }
      setBusy(true);
      setReport(undefined);
      const result = await runEvaluation(selectedMeetingId, golden);
      setReport(result.evaluation);
      message.success("评测完成");
    } catch (error) {
      showWriteError(error, "运行评测");
    } finally {
      setBusy(false);
    }
  };

  const rate = (value: number | null | undefined) =>
    value === null || value === undefined
      ? "—"
      : `${(value * 100).toFixed(1)}%`;
  const evaluationFields = {
    technology_id: "技术", function_id: "职能", attitude_level: "态度", adoption_stage: "采用阶段",
  } as const;
  const displayField = (field: keyof typeof evaluationFields, value?: string | number | null) => {
    if (value == null) return field === "attitude_level" ? "未知" : "未填写";
    if (field === "technology_id" || field === "function_id") {
      const entries = field === "technology_id" ? dictionaries.technologies : dictionaries.functions;
      return entries.find((entry) => entry.id === value)?.name ?? value;
    }
    return value;
  };

  return (
    <div className="page-stack">
      <div className="page-toolbar">
        <div>
          <Tag color="blue">金标准评测</Tag>
          <span>按引文逐条比对 AI 原始预测与人工金标准</span>
        </div>
        <Space wrap>
          <Select
            style={{ minWidth: 280 }}
            placeholder="选择会议资料包"
            value={selectedMeetingId}
            disabled={busy}
            onChange={(value) => {
              setSelectedMeetingId(value);
              setReport(undefined);
              setGoldenText("");
            }}
            options={meetings.map((meeting) => ({
              value: meeting.id,
              label: meeting.title,
            }))}
          />
        </Space>
      </div>

      <div className="evaluation-grid">
        <Card className="content-card" title="金标准输入">
          <Paragraph type="secondary">
            每行依次填写引文、技术 ID、职能 ID、态度档位和采用阶段，用 Tab 分隔。职能和阶段可留空，态度填 1–5 或留空表示未知。含 Tab 或换行的引文用双引号括起，内部双引号写两次。使用模板时，请先对照会议材料独立核对。
          </Paragraph>
          <Button
            size="small"
            icon={<FileSearchOutlined />}
            disabled={busy || !meetingObservations.length}
            onClick={fillFromAiDraft}
          >
            从当前意向生成待标注模板
          </Button>
          <Input.TextArea
            value={goldenText}
            disabled={busy}
            onChange={(event) => {
              setGoldenText(event.target.value);
              setReport(undefined);
            }}
            rows={10}
            placeholder={
              "原文引用\ttech-mini-led\tfunction-product\t5\t样品／技术验证"
            }
            style={{ marginTop: 12 }}
          />
          <Button
            type="primary"
            block
            loading={busy}
            disabled={!selectedMeetingId}
            onClick={() => void handleRun()}
            style={{ marginTop: 12 }}
          >
            运行评测
          </Button>
        </Card>

        <Card className="content-card" title="评测结果">
          {report ? (
            <>
              <Paragraph type="secondary">
                每条预测最多匹配一条金标准。四字段准确率按技术、职能、态度和采用阶段全部一致的金标占比计算。
              </Paragraph>
              <Descriptions column={2} size="small" bordered>
                <Descriptions.Item label="分析批次" span={2}>
                  {report.analysis_run_id ?? "历史无批次记录"}
                </Descriptions.Item>
                <Descriptions.Item label="金标准总数">
                  {report.total}
                </Descriptions.Item>
                <Descriptions.Item label="可评测预测数">
                  {report.predicted_total}
                </Descriptions.Item>
                <Descriptions.Item label="已匹配金标">
                  {report.matched}
                </Descriptions.Item>
                <Descriptions.Item label="四项字段全对">
                  {report.correct}
                </Descriptions.Item>
                <Descriptions.Item label="四字段准确率">
                  {rate(report.structured_accuracy)}
                </Descriptions.Item>
                <Descriptions.Item label="已匹配但字段有误">
                  {report.mismatched}
                </Descriptions.Item>
                <Descriptions.Item label="漏检金标">
                  {report.missed}
                </Descriptions.Item>
                <Descriptions.Item label="多抽预测">
                  {report.extra}（其中 {report.extra_duplicates} 条引文及四字段重复）
                </Descriptions.Item>
                <Descriptions.Item label="自动证据链覆盖率" span={2}>
                  {rate(report.traceable_rate)}（{report.traceable} / {report.total} 条金标）
                </Descriptions.Item>
                <Descriptions.Item label="人工选源后可追溯">
                  {report.manual_traceable}
                </Descriptions.Item>
                <Descriptions.Item label="待人工选择来源">
                  {report.pending_source_review}
                </Descriptions.Item>
                <Descriptions.Item label="已匹配但证据无效">
                  {report.untraceable}
                </Descriptions.Item>
                {report.unscorable_outputs > 0 ? (
                  <Descriptions.Item label="缺少字段，无法评测的模型输出">
                    {report.unscorable_outputs}
                  </Descriptions.Item>
                ) : null}
                <Descriptions.Item label="未知样本数">
                  {report.unknown_total}
                </Descriptions.Item>
                <Descriptions.Item label="未知样本漏检数">
                  {report.unknown_missed}
                </Descriptions.Item>
                <Descriptions.Item label="未知误判率">
                  {rate(report.unknown_misjudge_rate)}
                </Descriptions.Item>
                <Descriptions.Item label="技术字段准确率">
                  {rate(report.field_accuracy.technology)}
                </Descriptions.Item>
                <Descriptions.Item label="职能字段准确率">
                  {rate(report.field_accuracy.function)}
                </Descriptions.Item>
                <Descriptions.Item label="态度字段准确率">
                  {rate(report.field_accuracy.attitude)}
                </Descriptions.Item>
                <Descriptions.Item label="阶段字段准确率">
                  {rate(report.field_accuracy.stage)}
                </Descriptions.Item>
              </Descriptions>
              <Paragraph type="secondary" style={{ marginTop: 12 }}>
                {report.notice}
              </Paragraph>
              {report.error_count > 0 ? (
                <>
                  <Divider plain>差异明细（显示 {Math.min(report.errors.length, 20)} / {report.error_count}）</Divider>
                  {report.errors.slice(0, 20).map((error, index) => (
                    <div className="eval-error-item" key={index}>
                      <strong>{error.quote}</strong>
                      <span>{error.error}</span>
                      {error.model && (Object.keys(evaluationFields) as Array<keyof typeof evaluationFields>)
                        .filter((field) => error[field] !== error.model?.[field])
                        .map((field) => <small key={field}>
                          {evaluationFields[field]}　金标「{displayField(field, error[field])}」 · 预测「{displayField(field, error.model?.[field])}」
                        </small>)}
                      {error.evidence_reason && error.evidence_reason !== error.error
                        ? <span>{String(error.evidence_reason)}</span> : null}
                    </div>
                  ))}
                </>
              ) : (
                <Empty description="本次评测未发现差异" />
              )}
            </>
          ) : (
            <Empty description="运行评测后在此展示指标" />
          )}
        </Card>
      </div>
    </div>
  );
}

type ReviewFilter = "全部" | IntentStatus | "需逐条复核" | "待补齐" | "可批量复核";

function isPendingReview(item: IntentObservation) {
  return item.status === "AI草稿" || item.status === "待确认";
}

function reviewCategory(item: IntentObservation, source: Evidence | undefined) {
  if (!isPendingReview(item)) return undefined;
  if (intentConfirmationIssue(item, source)) return "待补齐";
  return intentConfirmationRisks(item).length ? "需逐条复核" : "可批量复核";
}

function matchesReviewFilter(
  item: IntentObservation,
  source: Evidence | undefined,
  status: ReviewFilter,
  query: string,
) {
  if (status !== "全部" && item.status !== status && reviewCategory(item, source) !== status) {
    return false;
  }
  return !query || [
    item.customer, item.technology, item.platform, item.functionName, item.blocker,
    item.customerProject, item.person, source?.quote, source?.meetingTitle,
  ].join(" ").toLowerCase().includes(query);
}

export function InsightsPage({
  intents,
  evidence,
  taxonomy,
  meetingId,
  meetings,
  onNavigate,
  onEvidence,
  reloadDataset,
}: {
  intents: IntentObservation[];
  evidence: Evidence[];
  taxonomy: PlatformTaxonomy;
  meetingId?: string;
  meetings: MeetingPackage[];
  onNavigate: NavigateTo;
  onEvidence: OpenEvidence;
  reloadDataset: ReloadDataset;
}) {
  const [selectedRowKeys, setSelectedRowKeys] = useState<string[]>([]);
  const [statusFilter, setStatusFilter] = useState<ReviewFilter>("全部");
  const [query, setQuery] = useState("");
  const searchTerm = query.trim().toLowerCase();
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<IntentObservation | undefined>();
  const [savingEdit, setSavingEdit] = useState(false);
  const [activeWriteAction, setActiveWriteAction] = useState<
    "confirm" | "return" | "unknown"
  >();
  const writeInFlight = useRef(false);
  const [reviewing, setReviewing] = useState<IntentObservation>();
  const [reviewNote, setReviewNote] = useState("");
  const [reviewError, setReviewError] = useState("");
  const [batchError, setBatchError] = useState("");
  const [platformDraft, setPlatformDraft] = useState<
    PlatformCascadeSelection & {
      level2NewValue?: string;
      level3NewValue?: string;
    }
  >({});
  const [platformDraftDirty, setPlatformDraftDirty] = useState(false);
  const [newPlatformRequest, setNewPlatformRequest] =
    useState<PlatformContentRequest>();
  const [newPlatformValue, setNewPlatformValue] = useState("");
  const [newPlatformLevel3Id, setNewPlatformLevel3Id] = useState<string>();
  const proposalTechnology = taxonomy.technologies.find(
    (item) => item.id === newPlatformRequest?.technology.id,
  );
  const proposalLevel3Values = activePlatformValues(getPlatformLevel(proposalTechnology, 3));
  const platformDraftSummary = useMemo(() => {
    const technology = taxonomy.technologies.find(
      (item) => item.id === platformDraft.technologyId,
    );
    if (!technology) return "";
    const level2 =
      platformDraft.level2NewValue ??
      technology.levels
        .find((item) => item.level === 2)
        ?.values.find((item) => item.id === platformDraft.level2ValueId)?.name;
    const level3 =
      platformDraft.level3NewValue ??
      technology.levels
        .find((item) => item.level === 3)
        ?.values.find((item) => item.id === platformDraft.level3ValueId)?.name;
    return [technology.name, level2, level3].filter(Boolean).join(" / ");
  }, [platformDraft, taxonomy]);
  const evidenceById = useMemo(
    () => new Map(evidence.map((item) => [item.id, item])),
    [evidence],
  );
  const scopedIntents = useMemo(
    () =>
      meetingId
        ? intents.filter(
            (item) =>
              (item.meetingId ?? evidenceById.get(item.evidenceId)?.meetingId) ===
              meetingId,
          )
        : intents,
    [intents, evidenceById, meetingId],
  );
  const meeting = meetings?.find((item) => item.id === meetingId);
  const filtered = useMemo(() => scopedIntents.filter(
    (item) => matchesReviewFilter(item, evidenceById.get(item.evidenceId), statusFilter, searchTerm),
  ), [scopedIntents, evidenceById, searchTerm, statusFilter]);
  const pendingCount = useMemo(() => filtered.filter(isPendingReview).length, [filtered]);
  const nextReviewIds = useMemo(() => {
    if (!reviewing) return [];
    const scope = reviewing.meetingId ?? evidenceById.get(reviewing.evidenceId)?.meetingId;
    if (!scope) return [];
    const index = filtered.findIndex((item) => item.id === reviewing.id);
    if (index < 0) return [];
    return [...filtered.slice(index + 1), ...filtered.slice(0, index)].filter((item) => {
      const source = evidenceById.get(item.evidenceId);
      if (reviewing.adoptionScopeKey && reviewing.adoptionScopeKey === item.adoptionScopeKey
        && reviewing.adoptionStage !== item.adoptionStage) return false;
      return isPendingReview(item) && source?.meetingId === scope && !intentConfirmationIssue(item, source);
    }).map((item) => item.id);
  }, [reviewing, filtered, evidenceById]);
  const selectableIntents = useMemo(
    () => filtered.filter((item) => item.status !== "已确认"),
    [filtered],
  );
  const selectableIds = useMemo(
    () => new Set(selectableIntents.map((item) => item.id)),
    [selectableIntents],
  );
  // Keep selections across pages of the same results. Once hidden or confirmed,
  // a row must be selected again even if a later filter brings it back.
  const selectedFilteredIds = selectedRowKeys.filter((id) => selectableIds.has(id));
  if (selectedFilteredIds.length < selectedRowKeys.length) {
    setSelectedRowKeys(selectedFilteredIds);
    setBatchError("");
  }

  const applyAction = useCallback(
    async (
      ids: string[],
      action: "confirm" | "return" | "unknown",
      manualReview?: { version: number; note: string; nextIds?: string[] },
    ) => {
      if (writeInFlight.current) return;
      const { targets, missingIds } = resolveRequestedItems(
        manualReview ? scopedIntents : selectableIntents, ids,
      );
      if (!targets.length) {
        setSelectedRowKeys([]);
        message.warning("所选意向已不在当前可操作范围内，请重新选择");
        return;
      }
      let preparedNote: string | undefined;
      if (action === "confirm") {
        try {
          if (
            manualReview &&
            (targets.length !== 1 || targets[0].version !== manualReview.version)
          ) {
            throw new Error("意向内容已更新，请关闭复核窗口后重新核对");
          }
          if (!manualReview) assertConsistentMeetingStages(targets);
          for (const item of targets) {
            preparedNote = prepareIntentConfirmation(
              item,
              evidenceById.get(item.evidenceId),
              manualReview
                ? { mode: "manual", note: manualReview.note }
                : { mode: "batch" },
            );
          }
        } catch (error) {
          const reason = error instanceof Error ? error.message : "意向确认校验失败";
          if (manualReview) setReviewError(reason);
          else setBatchError(reason);
          return;
        }
      }

      writeInFlight.current = true;
      setBatchError("");
      setActiveWriteAction(action);
      try {
        const persistenceResults = await Promise.allSettled(
          targets.map((item) => updateIntentStatus(item, action, preparedNote)),
        );
        const { failedCount: failedWrites, successCount } =
          summarizeSettledWrites(persistenceResults);
        const unknownWrites = persistenceResults.filter(
          (result) => result.status === "rejected" && result.reason instanceof WriteOutcomeUnknownError,
        ).length;
        const continueReview = manualReview?.nextIds && successCount > 0 && !failedWrites;
        if (manualReview && !continueReview && (successCount || unknownWrites)) setReviewing(undefined);
        if (manualReview && failedWrites && !unknownWrites) {
          const failed = persistenceResults.find((result) => result.status === "rejected");
          setReviewError(
            failed?.status === "rejected" && failed.reason instanceof Error
              ? failed.reason.message
              : "确认未写入，请核对最新数据后重试",
          );
        }
        if (unknownWrites) {
          const outcomes = [`${unknownWrites} 条操作结果未知，请核对刷新后的意向状态`];
          if (successCount) outcomes.push(`${successCount} 条已写入`);
          if (failedWrites > unknownWrites) outcomes.push(`${failedWrites - unknownWrites} 条返回错误`);
          message.warning(outcomes.join("。"), 6);
        }
        setSelectedRowKeys([]);
        const refreshed = await reloadDataset();
        if (unknownWrites) return;
        if (continueReview && manualReview?.nextIds) {
          const updated = new Map(refreshed.intents.map((item) => [item.id, item]));
          const sources = new Map(refreshed.evidence.map((item) => [item.id, item]));
          const current = targets[0];
          if (updated.get(current.id)?.status !== "已确认") {
            setReviewing(undefined);
            message.warning("已收到确认回执，请刷新后核对该条状态");
            return;
          }
          const scope = current.meetingId ?? evidenceById.get(current.evidenceId)?.meetingId;
          const next = manualReview.nextIds.map((id) => updated.get(id)).find((item) => {
            if (!item || !isPendingReview(item)) return false;
            const source = sources.get(item.evidenceId);
            return source?.meetingId === scope && !intentConfirmationIssue(item, source)
              && matchesReviewFilter(item, source, statusFilter, searchTerm);
          });
          setReviewNote("");
          setReviewError("");
          setReviewing(next);
          if (next) return;
        }
        const actionMessage =
          action === "confirm"
            ? `已确认 ${successCount} 条意向`
            : action === "return"
              ? `已为 ${successCount} 条结果记录退回补充要求`
              : `已将 ${successCount} 条标记为无法判断`;
        if (!successCount) {
          message.error("操作未写入服务端，已恢复服务端最新数据");
        } else if (failedWrites) {
          message.warning(
            `${actionMessage}；${failedWrites} 条写入失败，已按服务端最新数据刷新`,
          );
        } else if (missingIds.length) {
          message.warning(
            `${actionMessage}；另有 ${missingIds.length} 条已不在当前可操作范围内，未执行写入`,
          );
        } else {
          message.success(actionMessage);
        }
      } catch (error) {
        if (manualReview) setReviewing(undefined);
        const reason =
          error instanceof Error ? error.message : "本地API暂不可用";
        message.error(`操作后刷新失败：${reason}。请重新加载页面核对`);
      } finally {
        writeInFlight.current = false;
        setActiveWriteAction(undefined);
      }
    },
    [evidenceById, reloadDataset, scopedIntents, selectableIntents, searchTerm, statusFilter],
  );

  const openConfirmationReview = (item: IntentObservation) => {
    if (writeInFlight.current) return;
    try {
      assertIntentConfirmationEvidence(item, evidenceById.get(item.evidenceId));
      setReviewNote("");
      setReviewError("");
      setReviewing(item);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "意向确认校验失败");
    }
  };

  const saveEditing = async () => {
    if (!editing) return;
    setSavingEdit(true);
    try {
      assertIntentReadyForSave(editing);
      const preparedPlatformDraft = platformDraftDirty
        ? preparePlatformDraftForSave(taxonomy, platformDraft)
        : undefined;
      const expectedStage = editing.adoptionStage;
      await updateIntentReviewDraft(editing, preparedPlatformDraft);
      const refreshed = await reloadDataset();
      const persisted = refreshed.intents.find(
        (item) => item.id === editing.id,
      );
      if (!persisted || persisted.adoptionStage !== expectedStage) {
        throw new Error(
          `采用阶段保存校验失败：期望“${expectedStage}”，刷新后为“${
            persisted?.adoptionStage ?? "未找到该观察"
          }”`,
        );
      }
      setEditing(undefined);
      setPlatformDraftDirty(false);
      message.success({
        key: "intent-edit",
        content: platformDraftDirty
          ? "修改与平台路径已保存；新增内容将在本条意向正式确认后生效"
          : "修改已写入服务端并校验，等待正式确认",
      });
    } catch (error) {
      showWriteError(error, "保存意向修改");
    } finally {
      setSavingEdit(false);
    }
  };

  const openEditing = (item: IntentObservation) => {
    const path = platformPathFor(item, taxonomy);
    setEditing(item);
    setPlatformDraft(
      item.platformDraft
        ? {
            technologyId: item.platformDraft.technologyId,
            ...(item.platformDraft.level2IsNew
              ? { level2NewValue: item.platformDraft.level2Value }
              : { level2ValueId: item.platformDraft.level2ValueId }),
            ...(item.platformDraft.level3IsNew
              ? { level3NewValue: item.platformDraft.level3Value }
              : { level3ValueId: item.platformDraft.level3ValueId }),
          }
        : {
            technologyId: path.technologyId ?? undefined,
            level2ValueId: path.level2ValueId ?? undefined,
            level3ValueId: path.level3ValueId ?? undefined,
          },
    );
    setPlatformDraftDirty(false);
    setNewPlatformRequest(undefined);
    setNewPlatformValue("");
    setNewPlatformLevel3Id(undefined);
  };

  const requestNewPlatformContent = (request: PlatformContentRequest) => {
    setNewPlatformRequest(request);
    setNewPlatformValue("");
    setNewPlatformLevel3Id(
      request.menu.level === 2 ? platformDraft.level3ValueId : undefined,
    );
  };

  const acceptNewPlatformContent = () => {
    if (!newPlatformRequest) return;
    const value = newPlatformValue.trim();
    if (!value) {
      message.error("请输入要新增的平台内容");
      return;
    }
    try {
      const path = newPlatformRequest.menu.level === 2
        ? { level2NewValue: value, level3ValueId: newPlatformLevel3Id }
        : { level2ValueId: newPlatformRequest.parentLevel2ValueId, level3NewValue: value };
      setPlatformDraft(preparePlatformDraftForSave(taxonomy, {
        technologyId: newPlatformRequest.technology.id,
        ...path,
      }));
    } catch (error) {
      message.error(error instanceof Error ? error.message : "平台路径无效");
      return;
    }
    setPlatformDraftDirty(true);
    setNewPlatformRequest(undefined);
  };

  const columns: TableColumnsType<IntentObservation> = [
    {
      title: "对象范围",
      width: 220,
      render: (_, item) => (
        <div className="table-stack">
          <strong>{item.customer} · {item.technology}</strong>
          <span>{item.platform}</span>
          <small>{item.customerProject}</small>
        </div>
      ),
    },
    {
      title: "职能／人员",
      width: 118,
      render: (_, item) => (
        <div className="table-stack">
          <strong>{item.functionName}</strong>
          <span>{item.person}</span>
        </div>
      ),
    },
    {
      title: "AI态度建议",
      width: 142,
      render: (_, item) => (
        <div className="table-stack">
          <AttitudeBadge value={item.attitude} compact />
          <ConfidenceMark value={item.confidence} />
        </div>
      ),
    },
    {
      title: "采用阶段",
      width: 128,
      render: (_, item) => (
        <Tag color={adoptionStageColor[item.adoptionStage]}>
          {item.adoptionStage}
        </Tag>
      ),
    },
    {
      title: "支持／卡点",
      width: 280,
      render: (_, item) => (
        <div className="reason-cell">
          <span><CheckCircleOutlined /> {item.supportReason}</span>
          <strong><WarningOutlined /> {item.blocker}</strong>
          {item.conflict ? <Tag color="red">历史／内部意见冲突</Tag> : null}
        </div>
      ),
    },
    {
      title: "确认状态",
      fixed: "right",
      width: 104,
      render: (_, item) => {
        const source = evidenceById.get(item.evidenceId);
        const issue = isPendingReview(item) ? intentConfirmationIssue(item, source) : undefined;
        const scope = item.meetingId ?? source?.meetingId;
        return (
          <div className="table-stack">
            <StatusTag value={item.status} />
            {issue && !item.identityConfirmed && scope ? (
              <Button size="small" type="link" disabled={Boolean(activeWriteAction)}
                onClick={() => onNavigate("speakers", scope)}>核对身份</Button>
            ) : issue && item.meetingAdoptionStage && item.meetingAdoptionStage !== item.adoptionStage ? (
              <Button size="small" type="link" disabled={Boolean(activeWriteAction)}
                title={issue.reason} onClick={() => openEditing(item)}>核定阶段</Button>
            ) : issue ? (
              <small title={issue.reason}>{issue.label}</small>
            ) : isPendingReview(item) && intentConfirmationRisks(item).length ? (
              <small>需逐条复核</small>
            ) : null}
          </div>
        );
      },
    },
    {
      title: "操作",
      fixed: "right",
      width: 174,
      align: "center",
      className: "intent-action-column",
      render: (_, item) => (
        <div className="intent-row-actions" aria-label="数据操作">
          <Button
            type="link"
            size="small"
            disabled={!item.evidenceId}
            onClick={() => onEvidence(item.evidenceId)}
          >
            证据
          </Button>
          <Button type="link" size="small" disabled={Boolean(activeWriteAction)} onClick={() => openEditing(item)}>
            修改
          </Button>
          <Button
            type="link"
            size="small"
            className="intent-row-actions__confirm"
            title={intentConfirmationIssue(item, evidenceById.get(item.evidenceId))?.reason}
            disabled={item.status === "已确认" || Boolean(activeWriteAction)
              || Boolean(intentConfirmationIssue(item, evidenceById.get(item.evidenceId)))}
            onClick={() => openConfirmationReview(item)}
          >
            确认
          </Button>
        </div>
      ),
    },
  ];

  return (
    <div className="page-stack">
      <div className="confirmation-principle">
        <SafetyCertificateOutlined />
        <div className="intent-review-summary">
          <strong>{meeting?.title ?? (meetingId ? "当前会议" : "全部会议")}</strong>
          <span aria-live="polite">
            当前筛选共 {filtered.length} 条，待核对 {pendingCount} 条（AI草稿和待确认）
          </span>
        </div>
        {scopedIntents.some((item) => item.status === "已确认") ? (
          <Button size="small" disabled={Boolean(activeWriteAction)}
            onClick={() => onNavigate("customer", meetingId)}>查看客户看板</Button>
        ) : null}
      </div>

      <Card className="content-card table-card insights-table-card">
        <div className="table-toolbar insights-toolbar">
          <Space wrap>
            <Input
              prefix={<SearchOutlined />}
              placeholder="搜索客户、项目、技术、人员或原文"
              aria-label="搜索意向和证据原文"
              value={query}
              onChange={(event) => { setQuery(event.target.value); setPage(1); }}
              allowClear
              className="search-input"
            />
            <Select
              value={statusFilter}
              aria-label="筛选复核条件或状态"
              onChange={(value: ReviewFilter) => { setStatusFilter(value); setPage(1); }}
              options={["全部", "需逐条复核", "可批量复核", "待补齐", "AI草稿", "待确认", "已确认", "退回补充", "无法判断"].map(
                (value) => ({ value, label: value }),
              )}
              prefix={<FilterOutlined />}
              className="status-select"
            />
          </Space>
          <Space wrap>
            <span className="selected-count">
              已选 {selectedFilteredIds.length} 条
            </span>
            <Button
              loading={activeWriteAction === "return"}
              disabled={!selectedFilteredIds.length || Boolean(activeWriteAction)}
              onClick={() => void applyAction(selectedFilteredIds, "return")}
            >
              退回补充
            </Button>
            <Button
              loading={activeWriteAction === "unknown"}
              disabled={!selectedFilteredIds.length || Boolean(activeWriteAction)}
              onClick={() => void applyAction(selectedFilteredIds, "unknown")}
            >
              无法判断
            </Button>
            <Button
              type="primary"
              loading={activeWriteAction === "confirm"}
              disabled={!selectedFilteredIds.length || Boolean(activeWriteAction)}
              icon={<CheckCircleOutlined />}
              onClick={() => void applyAction(selectedFilteredIds, "confirm")}
            >
              批量确认
            </Button>
          </Space>
        </div>
        {batchError ? <p role="alert" className="intent-batch-error">{batchError}</p> : null}
        <Table
          rowKey="id"
          tableLayout="fixed"
          rowSelection={{
            selectedRowKeys: selectedFilteredIds,
            onChange: (keys) => { setSelectedRowKeys(keys.map(String)); setBatchError(""); },
            getCheckboxProps: (record) => ({
              disabled:
                record.status === "已确认" || Boolean(activeWriteAction),
            }),
            columnWidth: 48,
          }}
          columns={columns}
          dataSource={filtered}
          pagination={{
            current: Math.min(page, Math.ceil(filtered.length / 7) || 1),
            onChange: setPage,
            pageSize: 7,
            showSizeChanger: false,
          }}
          scroll={{ x: 1220 }}
        />
      </Card>

      <div className="legend-panel">
        <strong>五档态度</strong>
        {[5, 4, 3, 2, 1, null].map((level) => (
          <AttitudeBadge key={level ?? "unknown"} value={level as AttitudeLevel} compact />
        ))}
        <span className="legend-divider" />
        <strong>采用阶段独立记录</strong>
        <span>态度回答“谁支持”，阶段回答“推进到哪一步”</span>
      </div>

      <Modal
        open={Boolean(reviewing)}
        title="逐条人工复核"
        okText="确认并写入"
        cancelText="取消"
        footer={(_, { CancelBtn, OkBtn }) => (
          <Space wrap>
            <CancelBtn />
            <OkBtn />
            {reviewing && nextReviewIds.length > 0 ? (
              <Button type="primary"
                disabled={!reviewNote.trim() || Boolean(activeWriteAction)}
                onClick={() => void applyAction([reviewing.id], "confirm", {
                  version: reviewing.version, note: reviewNote, nextIds: nextReviewIds,
                })}>确认并看下一条</Button>
            ) : null}
          </Space>
        )}
        okType={nextReviewIds.length ? "default" : "primary"}
        confirmLoading={activeWriteAction === "confirm"}
        okButtonProps={{ disabled: !reviewNote.trim() || Boolean(activeWriteAction) }}
        cancelButtonProps={{ disabled: Boolean(activeWriteAction) }}
        closable={!activeWriteAction}
        maskClosable={!activeWriteAction}
        keyboard={!activeWriteAction}
        onCancel={() => {
          if (!writeInFlight.current) setReviewing(undefined);
        }}
        onOk={() => {
          if (reviewing) {
            void applyAction([reviewing.id], "confirm", {
              version: reviewing.version,
              note: reviewNote,
            });
          }
        }}
      >
        {reviewing ? (
          <div className="edit-intent-form" key={reviewing.id}>
            <strong>{reviewing.customer} · {reviewing.technology} · {reviewing.platform}</strong>
            <span>{evidenceById.get(reviewing.evidenceId)?.meetingTitle} · {reviewing.customerProject}</span>
            {intentConfirmationRisks(reviewing).length ? (
              <div role="note">
                {intentConfirmationRisks(reviewing).map((risk) => (
                  <Tag color="warning" key={risk}>{risk}</Tag>
                ))}
                <p>请结合原文核对当前结论，并说明接受本次结论的理由。</p>
              </div>
            ) : null}
            <Descriptions size="small" column={1}>
              <Descriptions.Item label="职能／人员">
                {reviewing.functionName} · {reviewing.person}
              </Descriptions.Item>
              <Descriptions.Item label="当前态度">
                <AttitudeBadge value={reviewing.attitude} compact />
              </Descriptions.Item>
              <Descriptions.Item label="采用阶段">{reviewing.adoptionStage}</Descriptions.Item>
              <Descriptions.Item label="证据原文">
                {evidenceById.get(reviewing.evidenceId)?.quote}
              </Descriptions.Item>
            </Descriptions>
            <Button onClick={() => onEvidence(reviewing.evidenceId)}>查看完整证据</Button>
            <label>
              复核理由
              <Input.TextArea
                autoFocus
                aria-label="复核理由"
                value={reviewNote}
                onChange={(event) => {
                  setReviewNote(event.target.value);
                  setReviewError("");
                }}
                placeholder="请说明依据原文确认当前态度、采用阶段及处理冲突的理由"
                maxLength={2000}
                rows={3}
                disabled={Boolean(activeWriteAction)}
              />
            </label>
            {reviewError ? <p role="alert">{reviewError}</p> : null}
          </div>
        ) : null}
      </Modal>

      <Modal
        open={Boolean(editing)}
        title="修改AI建议"
        okText="保存为待确认"
        cancelText="取消"
        width={720}
        confirmLoading={savingEdit}
        onCancel={() => setEditing(undefined)}
        onOk={() => void saveEditing()}
      >
        {editing ? (
          <div className="edit-intent-form">
            <div className="platform-draft-field">
              <strong>产品平台路径</strong>
              <PlatformCascadeSelect
                taxonomy={taxonomy}
                value={platformDraft}
                onChange={(selection) => {
                  setPlatformDraft(selection);
                  setPlatformDraftDirty(true);
                }}
                onRequestNewContent={requestNewPlatformContent}
              />
              {platformDraft.level2NewValue || platformDraft.level3NewValue ? (
                <span className="platform-draft-note">
                  待确认平台：{platformDraftSummary}。其中新增内容将在本条意向正式确认后生效；确认前不会进入数据字典和看板统计。
                </span>
              ) : null}
            </div>
            <label>
              亮点规格
              <Input
                value={editing.highlightSpec ?? ""}
                onChange={(event) =>
                  setEditing({
                    ...editing,
                    highlightSpec: event.target.value,
                  })
                }
                placeholder="例如：27QHD 240Hz 1ms，峰值亮度1000nits"
                maxLength={500}
              />
            </label>
            <label>
              职能态度
              <Select
                value={editing.attitude ?? "unknown"}
                onChange={(value) =>
                  setEditing({
                    ...editing,
                    attitude: value === "unknown" ? null : Number(value) as AttitudeLevel,
                  })
                }
                options={[
                  ...[5, 4, 3, 2, 1].map((value) => ({
                    value,
                    label: attitudeMeta[value].shortLabel,
                  })),
                  { value: "unknown", label: "— · 未知" },
                ]}
              />
            </label>
            <label>
              客户技术采用阶段
              {editing.meetingAdoptionStage && !platformDraftDirty ? (
                <span className="platform-draft-note">本场同一客户、技术、平台和项目已确认“{editing.meetingAdoptionStage}”。</span>
              ) : null}
              <Select
                value={editing.adoptionStage}
                onChange={(value) =>
                  setEditing({ ...editing, adoptionStage: value })
                }
                options={Object.keys(adoptionStageColor).map((value) => ({
                  value,
                  label: value,
                }))}
              />
            </label>
            <label>
              当前卡点
              <Select
                mode="tags"
                open={false}
                placeholder="每输入一个卡点后按回车"
                maxCount={20}
                value={intentBottlenecks(editing)}
                onChange={(values: string[]) =>
                  setEditing({ ...editing, bottlenecks: values, blocker: values.join("、") })
                }
              />
            </label>
          </div>
        ) : null}
      </Modal>

      <Modal
        open={Boolean(newPlatformRequest)}
        title={
          newPlatformRequest
            ? `新增${newPlatformRequest.menu.name}内容`
            : "新增平台内容"
        }
        okText="加入本条待确认意向"
        cancelText="取消"
        onCancel={() => setNewPlatformRequest(undefined)}
        onOk={acceptNewPlatformContent}
      >
        {newPlatformRequest ? (
          <div className="edit-intent-form">
            <p>
              菜单名称由管理员Excel定义。普通用户只能在“
              {newPlatformRequest.menu.name}”下补充具体内容。
            </p>
            <label>
              {newPlatformRequest.menu.name}内容
              <Input
                autoFocus
                value={newPlatformValue}
                maxLength={200}
                onChange={(event) => setNewPlatformValue(event.target.value)}
                placeholder={`例如：${newPlatformRequest.menu.level === 2 ? "34" : "UHD"}`}
              />
            </label>
            {newPlatformRequest.menu.level === 2 ? (
              <label>
                当前意向对应的三级内容
                <Select
                  value={proposalLevel3Values.find((item) => item.id === newPlatformLevel3Id)?.id}
                  onChange={setNewPlatformLevel3Id}
                  placeholder="请选择现有三级内容"
                  options={proposalLevel3Values.map((item) => ({ value: item.id, label: item.name }))}
                />
              </label>
            ) : null}
          </div>
        ) : null}
      </Modal>
    </div>
  );
}

function TechnologyPage({
  intents,
  dictionaries,
  taxonomy,
  onEvidence,
}: {
  intents: FormalIntentStatus[];
  dictionaries: DictionaryCollection;
  taxonomy: PlatformTaxonomy;
  onEvidence: OpenEvidence;
}) {
  const customers = useMemo(() => {
    const active = dictionaries.customers
      .filter((item) => item.status === "启用")
      .map((item) => item.name);
    return active.length
      ? active
      : Array.from(new Set(intents.map((item) => item.customer)));
  }, [dictionaries.customers, intents]);
  const [platformSelection, setPlatformSelection] =
    useState<PlatformCascadeSelection>(() => ({
      technologyId:
        defaultTechnologyId(taxonomy),
    }));
  const cascadeModel = useMemo(
    () => getPlatformCascadeModel(taxonomy, platformSelection),
    [platformSelection, taxonomy],
  );
  const technology = cascadeModel.technology?.name ?? "";
  const scoped = useMemo(
    () =>
      intents.filter((item) =>
        matchesPlatformSelection(
          platformPathFor(item, taxonomy),
          taxonomy,
          cascadeModel.selection,
        ),
      ),
    [cascadeModel.selection, intents, taxonomy],
  );
  const scopeRows = useMemo(
    () =>
      technology
        ? groupFormalIntentsByScope(scoped, {
            technology,
            customerOrder: customers,
            includeEmptyCustomers: true,
          })
        : [],
    [customers, scoped, technology],
  );

  const overviewOption = useMemo<EChartsOption>(
    () => ({
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      legend: {
        type: "scroll",
        bottom: 0,
        textStyle: { color: "#475467" },
      },
      grid: {
        left: 34,
        right: 18,
        top: 18,
        bottom: 62,
        containLabel: true,
      },
      xAxis: {
        type: "category",
        data: customers,
        axisTick: { show: false },
        axisLine: { lineStyle: { color: "#dbe5ef" } },
        axisLabel: { color: "#475467" },
      },
      yAxis: {
        type: "value",
        name: "职能状态数",
        minInterval: 1,
        axisLabel: { color: "#667085" },
        splitLine: { lineStyle: { color: "#edf2f7" } },
      },
      series: ATTITUDE_LEVELS.map((level) => {
        const meta = attitudeMeta[level ?? "unknown"];
        return {
          name: meta.label,
          type: "bar",
          stack: "function-status",
          barMaxWidth: 34,
          itemStyle: { color: meta.color },
          emphasis: { focus: "series" },
          data: customers.map(
            (customer) =>
              scoped.filter(
                (item) =>
                  item.customer === customer && item.attitude === level,
              ).length,
          ),
        };
      }),
    }),
    [customers, scoped],
  );

  const actions = useMemo(
    () =>
      scopeRows.map((row) => {
        const resistance = row.items.find((item) => item.isResistance);
        const missingFunctions = FUNCTION_ORDER.filter(
          (functionName) => !row.byFunction.has(functionName),
        );
        const latest = latestFormalStatus(row.items);
        if (!row.items.length) {
          return {
            key: row.key,
            priority: "补证据",
            scope: row.customer,
            action: `当前没有${technology}正式职能状态，下一次会议列入访谈清单`,
            owner: "会议发起人",
          };
        }
        if (resistance) {
          return {
            key: row.key,
            priority: "优先",
            scope: `${row.customer} · ${row.platform} · ${row.customerProject}`,
            action: `${resistance.functionName}：${resistance.blocker}`,
            owner: "产品企划＋对应职能",
          };
        }
        if (missingFunctions.length) {
          return {
            key: row.key,
            priority: "跟进",
            scope: `${row.customer} · ${row.platform} · ${row.customerProject}`,
            action: `补齐${missingFunctions.join("、")}职能的正式判断`,
            owner: "产品企划",
          };
        }
        return {
          key: row.key,
          priority: "持续",
          scope: `${row.customer} · ${row.platform} · ${row.customerProject}`,
          action: `当前阶段“${latest?.adoptionStage ?? "未明确／未进入"}”，持续跟踪最新证据`,
          owner: "产品企划",
        };
      }),
    [scopeRows, technology],
  );

  return (
    <div className="page-stack">
      <div className="view-filter-bar">
        <PlatformCascadeSelect
          taxonomy={taxonomy}
          value={cascadeModel.selection}
          onChange={setPlatformSelection}
        />
        <div className="filter-summary">
          <Tag color="success" icon={<CheckCircleOutlined />}>
            仅人工确认正式状态
          </Tag>
          <strong>{technology || "暂无技术"}</strong>
          <span>{new Set(scoped.map((item) => item.customer)).size} 个客户 · {scoped.length} 条职能观察</span>
        </div>
      </div>

      <div className="technology-grid">
        <Card className="content-card technology-grid__matrix">
          <SectionHeading
            eyebrow="FUNCTION MATRIX"
            title={`${technology} · 客户职能意向地图`}
          />
          {technology ? <div className="intent-matrix-wrap">
            <table className="intent-matrix">
              <thead>
                <tr>
                  <th>客户／平台／客户项目</th>
                  {FUNCTION_ORDER.map((item) => <th key={item}>{item}</th>)}
                  <th>采用阶段</th>
                  <th>关键卡点</th>
                </tr>
              </thead>
              <tbody>
                {scopeRows.map((row) => {
                  const anchor = latestFormalStatus(row.items);
                  return (
                    <tr key={row.key}>
                      <th>
                        <div className="table-stack">
                          <strong>{row.customer}</strong>
                          <span>{row.platform}</span>
                          <small>{row.customerProject}</small>
                        </div>
                      </th>
                      {FUNCTION_ORDER.map((functionName) => {
                        const intent = row.byFunction.get(functionName);
                        return (
                          <td key={functionName}>
                            <button
                              type="button"
                              className="matrix-cell"
                              disabled={!intent?.evidenceId}
                              onClick={() =>
                                intent &&
                                onEvidence(intent.evidenceId, intent.statusKey)
                              }
                              title={
                                intent?.evidenceId
                                  ? `查看${functionName}证据`
                                  : intent
                                    ? "当前正式状态暂无可下钻证据"
                                    : "尚无正式状态"
                              }
                            >
                              <AttitudeBadge
                                value={intent?.attitude ?? null}
                                compact
                              />
                              {intent ? (
                                <small>正式状态 V{intent.version}</small>
                              ) : (
                                <small>尚无正式状态</small>
                              )}
                            </button>
                          </td>
                        );
                      })}
                      <td>
                        {anchor ? (
                          <Tag color={adoptionStageColor[anchor.adoptionStage]}>
                            {anchor.adoptionStage}
                          </Tag>
                        ) : (
                          <span className="muted">未明确／未进入</span>
                        )}
                      </td>
                      <td className="matrix-blocker">
                        {anchor?.blocker ?? "尚未触达／证据不足"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div> : <Empty description="暂无启用技术" />}
        </Card>

        <Card className="content-card">
          <SectionHeading eyebrow="FUNCTION SIGNAL" title="职能态度构成" />
          <EChartPanel
            option={overviewOption}
            height={300}
            ariaLabel={`${technology}在各客户的职能态度数量构成`}
          />
          <p className="chart-note">
            每个色块代表一条已确认职能状态；不做客户平均分，也不形成客户总分。
          </p>
        </Card>
      </div>

      <Card className="content-card">
        <SectionHeading eyebrow="ACTION BOARD" title="基于当前正式状态的下一步提示" />
        <div className="action-board">
          {actions.map((item) => (
            <div className="action-row" key={item.key}>
              <Tag color={item.priority === "优先" ? "red" : item.priority === "跟进" ? "gold" : "default"}>
                {item.priority}
              </Tag>
              <strong>{item.scope}</strong>
              <span>{item.action}</span>
              <small>{item.owner}</small>
            </div>
          ))}
          {!actions.length ? <Empty description="暂无可生成提示的正式状态" /> : null}
        </div>
      </Card>
    </div>
  );
}

export function CompetitionPage({
  intents,
  competitiveIntents,
  dictionaries,
  taxonomy,
  onEvidence,
}: {
  intents: FormalIntentStatus[];
  competitiveIntents: CompetitiveIntentStatus[];
  dictionaries: DictionaryCollection;
  taxonomy: PlatformTaxonomy;
  onEvidence: OpenEvidence;
}) {
  const customerOrder = useMemo(
    () =>
      dictionaries.customers
        .filter((item) => item.status === "启用")
        .map((item) => item.name),
    [dictionaries.customers],
  );
  const [platformSelection, setPlatformSelection] =
    useState<PlatformCascadeSelection>(() => ({
      technologyId:
        defaultTechnologyId(taxonomy),
    }));
  const cascadeModel = useMemo(
    () => getPlatformCascadeModel(taxonomy, platformSelection),
    [platformSelection, taxonomy],
  );
  const technology = cascadeModel.technology?.name ?? "";
  const technologyId = cascadeModel.selection.technologyId;
  const ownScoped = useMemo(
    () =>
      intents.filter((item) =>
        matchesPlatformSelection(
          platformPathFor(item, taxonomy),
          taxonomy,
          cascadeModel.selection,
        ),
      ),
    [cascadeModel.selection, intents, taxonomy],
  );
  const mappedTechnologyCompetitors = useMemo(() => {
    if (!technologyId) return [];
    return competitiveIntents.filter((item) => {
      if (
        item.platformMappingStatus === "legacy_pending" ||
        item.platformMappingStatus === "unmapped"
      ) {
        return false;
      }
      return matchesPlatformSelection(
        platformPathFor(item, taxonomy),
        taxonomy,
        { technologyId },
        { requireConcretePlatform: true },
      );
    });
  }, [competitiveIntents, taxonomy, technologyId]);
  const competitorScoped = useMemo(
    () =>
      mappedTechnologyCompetitors.filter((item) =>
        matchesPlatformSelection(
          platformPathFor(item, taxonomy),
          taxonomy,
          cascadeModel.selection,
          { requireConcretePlatform: true },
        ),
      ),
    [cascadeModel.selection, mappedTechnologyCompetitors, taxonomy],
  );
  const excludedCompetitorCount = useMemo(
    () => {
      if (!technologyId) return 0;
      const technologyCompetitorCount = competitiveIntents.filter(
        (item) => platformPathFor(item, taxonomy).technologyId === technologyId,
      ).length;
      return technologyCompetitorCount - mappedTechnologyCompetitors.length;
    },
    [competitiveIntents, mappedTechnologyCompetitors.length, taxonomy, technologyId],
  );

  const comparisonRows = useMemo<CompetitionComparisonRow[]>(() => {
    type DraftRow = {
      key: string;
      customer: string;
      platform: string;
      customerProject: string;
      ownByFunction: Map<string, FormalIntentStatus>;
      productMap: Map<string, CompetitorProductGroup>;
    };
    const rows = new Map<string, DraftRow>();
    const activeLeafIds = new Set(cascadeModel.matchingLeaves.map((leaf) => leaf.id));
    const ensureRow = (item: FormalIntentStatus | CompetitiveIntentStatus, side: "own" | "competitor") => {
      const customer = item.customer?.trim() ?? "";
      const project = item.customerProject?.trim() ?? "";
      const leafId = item.platformLeafId;
      const customerMatches = dictionaries.customers.filter((entry) => entry.name.trim() === customer);
      const projectMatches = dictionaries.projects.filter((entry) =>
        entry.name.trim() === project && (!entry.parentIds?.length || !customerMatches.length ||
          entry.parentIds.includes(customerMatches[0].id)),
      );
      const comparable = !unknownComparisonNames.has(customer) && !unknownComparisonNames.has(project)
        && customerMatches.length <= 1 && projectMatches.length <= 1
        && leafId && activeLeafIds.has(leafId)
        && item.platformMappingStatus !== "legacy_pending" && item.platformMappingStatus !== "unmapped";
      // Keep incomplete scopes visible on their own side. Matching display
      // labels are insufficient when the project or concrete platform is unknown.
      const key = comparable
        ? JSON.stringify([customer, leafId, project])
        : JSON.stringify([side, customer, leafId, item.platform, project]);
      const prior = rows.get(key);
      if (prior) return prior;
      const row: DraftRow = {
        key, customer, platform: item.platform, customerProject: project || "客户项目待确认",
        ownByFunction: new Map(), productMap: new Map(),
      };
      rows.set(key, row);
      return row;
    };

    for (const item of ownScoped) {
      if (!item.isCurrent) continue;
      const row = ensureRow(item, "own");
      const prior = row.ownByFunction.get(item.functionName);
      if (!prior || latestFormalStatus([prior, item]) === item) row.ownByFunction.set(item.functionName, item);
    }
    for (const item of competitorScoped) {
      const row = ensureRow(item, "competitor");
      const key = JSON.stringify([item.competitor, item.product]);
      let product = row.productMap.get(key);
      if (!product) {
        product = { key, competitor: item.competitor, product: item.product, byFunction: new Map() };
        row.productMap.set(key, product);
      }
      const prior = product.byFunction.get(item.functionName);
      if (!prior || item.updatedAt > prior.updatedAt) product.byFunction.set(item.functionName, item);
    }

    return Array.from(rows.values())
      .map((row) => {
        const competitorProducts = Array.from(row.productMap.values());
        const competitorAttitudes = new Map<string, number | null>();
        for (const product of competitorProducts) {
          for (const [name, item] of product.byFunction) {
            const prior = competitorAttitudes.get(name);
            if (prior == null || (item.attitude != null && item.attitude > prior)) {
              competitorAttitudes.set(name, item.attitude);
            }
          }
        }
        const coveredNames = [...row.ownByFunction.keys(), ...competitorAttitudes.keys()]
          .filter((name) => !unknownComparisonNames.has(name?.trim() ?? ""));
        const functionNames = Array.from(new Set([...FUNCTION_ORDER, ...coveredNames]));
        const competitorLeadFunctions: string[] = [];
        const ownLeadFunctions: string[] = [];
        const equalFunctions: string[] = [];
        const belowThresholdFunctions: string[] = [];
        const missingFunctions: string[] = [];
        for (const name of functionNames) {
          const own = row.ownByFunction.get(name);
          if (!own && !competitorAttitudes.has(name)) continue;
          const ours = own?.attitude;
          const theirs = competitorAttitudes.get(name);
          if (ours == null || theirs == null) missingFunctions.push(name);
          else if (ours === theirs) equalFunctions.push(name);
          else if (ours >= 4 && ours > theirs) ownLeadFunctions.push(name);
          else if (theirs >= 4 && theirs > ours) competitorLeadFunctions.push(name);
          else belowThresholdFunctions.push(name);
        }
        if (!coveredNames.length) missingFunctions.push("职能待确认");
        return {
          key: row.key, customer: row.customer, platform: row.platform, customerProject: row.customerProject,
          ownByFunction: row.ownByFunction, competitorProducts, functionNames,
          competitorLeadFunctions, ownLeadFunctions, equalFunctions, belowThresholdFunctions, missingFunctions,
        };
      })
      .sort((left, right) => {
        const leftCustomer = customerOrder.indexOf(left.customer);
        const rightCustomer = customerOrder.indexOf(right.customer);
        const leftOrder = leftCustomer < 0 ? Number.MAX_SAFE_INTEGER : leftCustomer;
        const rightOrder = rightCustomer < 0 ? Number.MAX_SAFE_INTEGER : rightCustomer;
        return leftOrder - rightOrder || left.platform.localeCompare(right.platform);
      });
  }, [cascadeModel.matchingLeaves, competitorScoped, customerOrder, dictionaries.customers, dictionaries.projects, ownScoped]);

  const competitorProductCount = useMemo(
    () =>
      new Set(
        competitorScoped.map(
          (item) => JSON.stringify([item.competitor, item.product]),
        ),
      ).size,
    [competitorScoped],
  );
  const competitorLeadCount = comparisonRows.reduce(
    (total, row) => total + row.competitorLeadFunctions.length,
    0,
  );
  const ownLeadCount = comparisonRows.reduce(
    (total, row) => total + row.ownLeadFunctions.length,
    0,
  );

  return (
    <div className="page-stack">
      <div className="view-filter-bar competition-filter-bar">
        <PlatformCascadeSelect
          taxonomy={taxonomy}
          value={cascadeModel.selection}
          onChange={setPlatformSelection}
          technologyLabel="选择对标技术"
        />
        <div className="filter-summary">
          <Tag color="gold" icon={<WarningOutlined />}>
            模拟竞品情报
          </Tag>
          <strong>{technology || "暂无技术"}</strong>
          <span>
            按客户职能逐项对照；{excludedCompetitorCount} 条未映射具体平台的竞品记录未计入
          </span>
        </div>
      </div>

      <div className="competition-summary-strip">
        <div>
          <span>竞品产品</span>
          <strong>{competitorProductCount}</strong>
        </div>
        <div>
          <span>覆盖客户／平台</span>
          <strong>{comparisonRows.length}</strong>
        </div>
        <div>
          <span>竞品较强职能点</span>
          <strong>{competitorLeadCount}</strong>
        </div>
        <div>
          <span>我方较强职能点</span>
          <strong>{ownLeadCount}</strong>
        </div>
      </div>

      <Card className="content-card competition-card">
        <SectionHeading
          eyebrow="CLIENT FUNCTION COMPARISON"
          title={`${technology} · 我方技术与竞品产品意向对照`}
        />
        <div className="competition-principle">
          <SafetyCertificateOutlined />
          <span>
            我方仅使用人工确认正式状态。竞品区为脱敏模拟情报。同一项目有多个竞品时，按职能取已有记录的最高态度进行对照。
          </span>
        </div>
        {comparisonRows.length ? (
          <div className="competition-table-wrap">
            <table className="competition-table">
              <thead>
                <tr>
                  <th>客户／平台</th>
                  <th>我方技术 · 客户职能意向</th>
                  <th>竞品产品 · 客户职能意向</th>
                  <th>职能级对比提示</th>
                </tr>
              </thead>
              <tbody>
                {comparisonRows.map((row) => {
                  return (
                    <tr key={row.key}>
                      <th>
                        <div className="table-stack competition-scope">
                          <strong>{row.customer}</strong>
                          <span>{row.platform}</span>
                          <small>{row.customerProject}</small>
                        </div>
                      </th>
                      <td>
                        <div className="comparison-side comparison-side--own">
                          <div className="comparison-side__head">
                            <Tag color="blue">我方</Tag>
                            <strong>{technology}</strong>
                          </div>
                          <div className="function-attitude-grid">
                            {row.functionNames.map((functionName) => {
                              const item = row.ownByFunction.get(functionName);
                              return (
                                <button
                                  type="button"
                                  key={functionName}
                                  className="function-attitude-item"
                                  disabled={!item?.evidenceId}
                                  onClick={() =>
                                    item &&
                                    onEvidence(item.evidenceId, item.statusKey)
                                  }
                                  title={
                                    item?.evidenceId
                                      ? `查看我方${functionName}正式证据`
                                      : "尚无我方正式状态"
                                  }
                                >
                                  <span>{functionName}</span>
                                  <AttitudeBadge
                                    value={item?.attitude ?? null}
                                    compact
                                  />
                                  <small>
                                    {item?.adoptionStage ?? "尚无正式状态"}
                                  </small>
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      </td>
                      <td>
                        {row.competitorProducts.length ? (
                          <div className="competitor-product-list">
                            {row.competitorProducts.map((product) => {
                              const anchor = product.byFunction.values().next().value;
                              return (
                                <article
                                  className="comparison-side comparison-side--competitor"
                                  key={product.key}
                                >
                                  <div className="comparison-side__head">
                                    <Tag color="volcano">
                                      {product.competitor}
                                    </Tag>
                                    <strong>{product.product}</strong>
                                  </div>
                                  <div className="function-attitude-grid">
                                    {row.functionNames.map((functionName) => {
                                      const item = product.byFunction.get(functionName);
                                      return (
                                        <div
                                          className="function-attitude-item"
                                          key={functionName}
                                          title={
                                            item?.evidenceSummary ??
                                            "模拟情报尚未覆盖该职能"
                                          }
                                        >
                                          <span>{functionName}</span>
                                          <AttitudeBadge
                                            value={item?.attitude ?? null}
                                            compact
                                          />
                                          <small>
                                            {item?.adoptionStage ?? "尚未覆盖"}
                                          </small>
                                        </div>
                                      );
                                    })}
                                  </div>
                                  <p>
                                    <WarningOutlined /> {anchor?.blocker}
                                  </p>
                                </article>
                              );
                            })}
                          </div>
                        ) : (
                          <Empty
                            image={Empty.PRESENTED_IMAGE_SIMPLE}
                            description="暂无竞品模拟情报"
                          />
                        )}
                      </td>
                      <td>
                        <div className="competition-insight">
                          {row.competitorLeadFunctions.length ? (
                            <div>
                              <Tag color="red">竞品较强</Tag>
                              <span>
                                {row.competitorLeadFunctions.join("、")}职能出现更强支持信号
                              </span>
                            </div>
                          ) : null}
                          {row.ownLeadFunctions.length ? (
                            <div>
                              <Tag color="green">我方较强</Tag>
                              <span>
                                {row.ownLeadFunctions.join("、")}职能保持更强支持信号
                              </span>
                            </div>
                          ) : null}
                          {row.equalFunctions.length ? (
                            <div><Tag>态度相同</Tag><span>{row.equalFunctions.join("、")}</span></div>
                          ) : null}
                          {row.belowThresholdFunctions.length ? (
                            <div><Tag>均未达强支持</Tag><span>{row.belowThresholdFunctions.join("、")}</span></div>
                          ) : null}
                          {row.missingFunctions.length ? (
                            <div><Tag>缺少对照证据</Tag><span>{row.missingFunctions.join("、")}</span></div>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty description="该技术暂无我方正式状态或竞品模拟情报" />
        )}
      </Card>
    </div>
  );
}

function CustomerPage({
  initialCustomer,
  intents,
  dictionaries,
  onEvidence,
}: {
  initialCustomer?: string;
  intents: FormalIntentStatus[];
  dictionaries: DictionaryCollection;
  onEvidence: OpenEvidence;
}) {
  const customers = useMemo(() => {
    const active = dictionaries.customers
      .filter((item) => item.status === "启用")
      .map((item) => item.name);
    return active.length
      ? active
      : Array.from(new Set(intents.map((item) => item.customer)));
  }, [dictionaries.customers, intents]);
  const [requestedCustomer, setRequestedCustomer] = useState(initialCustomer ?? "客户A");
  const customer = customers.includes(requestedCustomer)
    ? requestedCustomer
    : customers[0] ?? "";
  const scoped = useMemo(
    () => intents.filter((item) => item.customer === customer),
    [customer, intents],
  );
  const technologies = Array.from(new Set(scoped.map((item) => item.technology)));
  const scopeRows = useMemo(
    () =>
      customer ? groupFormalIntentsByScope(intents, { customer }) : [],
    [customer, intents],
  );
  const evidenceCount = scoped.reduce(
    (total, item) => total + item.evidenceCount,
    0,
  );

  return (
    <div className="page-stack">
      <div className="customer-hero">
        <div className="customer-monogram">
          {customer ? customer.slice(-1) : "—"}
        </div>
        <div>
          <span>脱敏客户档案</span>
          <Title level={2}>{customer || "暂无启用客户"}</Title>
          <p>按技术与平台还原内部决策链，不给整家客户打一个总分。</p>
          <Tag color="success" icon={<CheckCircleOutlined />}>
            看板仅使用当前有效的人工确认正式状态
          </Tag>
        </div>
        <Select
          value={customer || undefined}
          placeholder="暂无启用客户"
          onChange={setRequestedCustomer}
          options={customers.map((value) => ({ value, label: value }))}
        />
      </div>

      <div className="customer-summary-strip">
        <div><span>当前覆盖技术</span><strong>{technologies.length}</strong></div>
        <div><span>已有职能证据</span><strong>{evidenceCount}</strong></div>
        <div><span>推动者</span><strong>{scoped.filter((item) => item.isSupporter).length}</strong></div>
        <div><span>阻力／把关</span><strong>{scoped.filter((item) => item.isResistance).length}</strong></div>
        <div><span>未知职能</span><strong>{scoped.filter((item) => item.attitude === null).length}</strong></div>
      </div>

      {scopeRows.length ? (
        <div className="customer-technology-list">
          {scopeRows.map((row) => {
            const items = [...row.byFunction.values()];
            const anchor = latestFormalStatus(items);
            const supporters = items.filter((item) => item.isSupporter);
            const blockers = items.filter((item) => item.isResistance);
            return (
              <Card className="content-card customer-tech-card" key={row.key}>
                <div className="customer-tech-card__head">
                  <div>
                    <span className="section-eyebrow">TECHNOLOGY</span>
                    <Title level={3}>{row.technology}</Title>
                    <p>{row.platform} · {row.customerProject}</p>
                  </div>
                  <div className="stage-block">
                    <span>客户技术采用阶段</span>
                    <Tag
                      color={
                        adoptionStageColor[
                          anchor?.adoptionStage ?? "未明确／未进入"
                        ]
                      }
                    >
                      {anchor?.adoptionStage ?? "未明确／未进入"}
                    </Tag>
                  </div>
                </div>
                <div className="decision-chain">
                  {FUNCTION_ORDER.map((functionName, index) => {
                    const item = row.byFunction.get(functionName);
                    return (
                      <React.Fragment key={functionName}>
                        <button
                          type="button"
                          className={`decision-node ${item ? "has-evidence" : ""}`}
                          onClick={() =>
                            item &&
                            onEvidence(item.evidenceId, item.statusKey)
                          }
                          disabled={!item?.evidenceId}
                          title={
                            item?.evidenceId
                              ? `查看${functionName}证据`
                              : item
                                ? "当前正式状态暂无可下钻证据"
                                : "尚无正式状态"
                          }
                        >
                          <span>{functionName}</span>
                          <AttitudeBadge value={item?.attitude ?? null} compact />
                          <small>
                            {item ? `正式状态 V${item.version}` : "尚无正式状态"}
                          </small>
                        </button>
                        {index < FUNCTION_ORDER.length - 1 ? (
                          <ArrowRightOutlined className="decision-arrow" />
                        ) : null}
                      </React.Fragment>
                    );
                  })}
                </div>
                <div className="customer-tech-card__bottom">
                  <div>
                    <span>当前支持者</span>
                    <strong>
                      {supporters.length
                        ? supporters.map((item) => item.functionName).join("、")
                        : "尚未识别"}
                    </strong>
                  </div>
                  <div>
                    <span>阻力／关键把关</span>
                    <strong>
                      {blockers.length
                        ? blockers.map((item) => `${item.functionName}：${item.blocker}`).join("；")
                        : "未发现明确阻力"}
                    </strong>
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      ) : (
        <Empty description="该客户暂无当前正式状态" />
      )}
    </div>
  );
}

function HistoryPage({
  history,
  intents,
  evidence,
  onEvidence,
}: {
  history: HistoryEvent[];
  intents: FormalIntentStatus[];
  evidence: Evidence[];
  onEvidence: OpenEvidence;
}) {
  const historyKeys = useMemo(
    () => Array.from(new Set(history.map((item) => item.intentId))),
    [history],
  );
  const [requestedIntentId, setRequestedIntentId] = useState(
    history[0]?.intentId ?? "",
  );
  const intentId = historyKeys.includes(requestedIntentId)
    ? requestedIntentId
    : historyKeys[0] ?? "";
  const scoped = history.filter((item) => item.intentId === intentId);
  const intent = intents.find((item) => item.statusKey === intentId);
  const scopedEvidenceIds = new Set(
    scoped.map((item) => item.evidenceId).filter(Boolean),
  );
  const scopedEvidence = evidence.filter((item) =>
    scopedEvidenceIds.has(item.id),
  );

  const columns: TableColumnsType<HistoryEvent> = [
    { title: "版本", dataIndex: "version", width: 120 },
    { title: "生效／记录时间", dataIndex: "date", width: 130 },
    {
      title: "态度",
      width: 136,
      render: (_, item) => <AttitudeBadge value={item.attitude} compact />,
    },
    {
      title: "采用阶段",
      width: 140,
      render: (_, item) => (
        <Tag color={adoptionStageColor[item.adoptionStage]}>
          {item.adoptionStage}
        </Tag>
      ),
    },
    {
      title: "变化说明",
      render: (_, item) => (
        <div className="table-stack">
          <strong>{item.title}</strong>
          <span>{item.description}</span>
        </div>
      ),
    },
    { title: "确认／生成方", dataIndex: "actor", width: 170 },
    {
      title: "证据",
      width: 86,
      render: (_, item) =>
        item.evidenceId ? (
          <Button
            type="link"
            onClick={() => onEvidence(item.evidenceId, item.intentId, item.id)}
          >
            下钻
          </Button>
        ) : (
          <span className="muted">无证据</span>
        ),
    },
  ];

  return (
    <div className="page-stack">
      <div className="view-filter-bar">
        <div>
          <span>选择意向对象</span>
          <Select
            showSearch
            optionFilterProp="label"
            value={intentId || undefined}
            placeholder="暂无正式状态历史"
            onChange={setRequestedIntentId}
            disabled={!historyKeys.length}
            className="history-select"
            options={historyKeys.map((value) => {
                const target = intents.find((item) => item.statusKey === value);
                return {
                  value,
                  label: target
                    ? `${target.customer} · ${target.technology} · ${target.platform} · ${target.customerProject} · ${target.functionName}`
                    : value,
                };
              })}
          />
        </div>
        {intent ? (
          <div className="current-state-summary">
            <span>当前最新状态</span>
            <AttitudeBadge value={intent.attitude} compact />
            <Tag color={adoptionStageColor[intent.adoptionStage]}>
              {intent.adoptionStage}
            </Tag>
          </div>
        ) : null}
      </div>

      <div className="history-layout">
        <Card className="content-card history-timeline-card">
          <SectionHeading eyebrow="CHANGE LOG" title="意向变化时间轴" />
          <Timeline
            mode="left"
            items={scoped.map((item, index) => {
              const content = (
                <>
                  <div><strong>{item.title}</strong><Tag>{item.version}</Tag></div>
                  <p>{item.description}</p>
                  <div>
                    <AttitudeBadge value={item.attitude} compact />
                    <Tag color={adoptionStageColor[item.adoptionStage]}>
                      {item.adoptionStage}
                    </Tag>
                  </div>
                </>
              );
              return {
              color: index === 0 ? "blue" : "gray",
              label: item.date,
              children: item.evidenceId ? (
                <button
                  type="button"
                  className="history-timeline-item"
                  onClick={() => onEvidence(item.evidenceId, item.intentId, item.id)}
                >
                  {content}
                </button>
              ) : (
                <div className="history-timeline-item">{content}</div>
              ),
            };
            })}
          />
        </Card>

        <Card className="content-card history-evidence-card">
          <SectionHeading eyebrow="EVIDENCE COUNT" title="当前对象证据" />
          <div className="evidence-count">
            <strong>{scopedEvidence.length}</strong>
            <span>条可追溯证据</span>
          </div>
          <div className="evidence-type-list">
            {["原始录音", "人工纪要", "会议PDF", "录屏画面"].map((type) => (
              <div key={type}>
                <span>{type}</span>
                <strong>{scopedEvidence.filter((item) => item.sourceType === type).length}</strong>
              </div>
            ))}
          </div>
          <div className="evidence-boundary">
            <SafetyCertificateOutlined />
            <p>
              新会议和模型重跑生成新观察，不覆盖旧记录；人工确认结果形成追加版本。
            </p>
          </div>
        </Card>
      </div>

      <Card className="content-card table-card">
        <SectionHeading eyebrow="VERSION TABLE" title="版本明细" />
        <Table
          rowKey="id"
          columns={columns}
          dataSource={scoped}
          pagination={false}
          scroll={{ x: 980 }}
        />
      </Card>
    </div>
  );
}

function DictionaryPage({
  dictionaries,
  setDictionaries,
  taxonomy,
  reloadDataset,
}: {
  dictionaries: DictionaryCollection;
  setDictionaries: React.Dispatch<React.SetStateAction<DictionaryCollection>>;
  taxonomy: PlatformTaxonomy;
  reloadDataset: ReloadDataset;
}) {
  const { user } = useAuth();
  const [activeKey, setActiveKey] = useState<DictionaryKey>("technologies");
  const [parentFilter, setParentFilter] = useState<string>();
  const [addOpen, setAddOpen] = useState(false);
  const [importPreview, setImportPreview] =
    useState<TaxonomyImportPreview | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [preflighting, setPreflighting] = useState(false);
  const [committingImport, setCommittingImport] = useState(false);
  const [form] = Form.useForm<DictionaryFormValues>();
  const parentConfig = DICTIONARY_PARENT_CONFIG[activeKey];
  const parentOptions = useMemo(
    () =>
      parentConfig
        ? dictionaries[parentConfig.source].filter(
            (item) => item.status === "启用",
          )
        : [],
    [dictionaries, parentConfig],
  );
  const parentNameById = useMemo(
    () => new Map(parentOptions.map((item) => [item.id, item.name])),
    [parentOptions],
  );
  const visibleItems = useMemo(
    () =>
      parentFilter
        ? dictionaries[activeKey].filter((item) =>
            item.parentIds?.includes(parentFilter),
          )
        : dictionaries[activeKey],
    [activeKey, dictionaries, parentFilter],
  );
  const columns = useMemo<TableColumnsType<DictionaryItem>>(() => {
    const relationshipColumn: TableColumnsType<DictionaryItem> = parentConfig
      ? [
          {
            title: parentConfig.label,
            dataIndex: "parentIds",
            width: 190,
            render: (parentIds: string[] | undefined) =>
              parentIds?.length ? (
                <Space wrap size={[4, 4]}>
                  {parentIds.map((parentId) => (
                    <Tag color="blue" key={parentId}>
                      {parentNameById.get(parentId) ?? parentId}
                    </Tag>
                  ))}
                </Space>
              ) : (
                <Tag>待关联</Tag>
              ),
          },
        ]
      : [];

    return [
      {
        title: DICTIONARY_LABELS[activeKey],
        dataIndex: "name",
        width: 160,
        render: (value, item) => (
          <div className="table-stack">
            <strong>{value}</strong>
            <span>{item.code}</span>
          </div>
        ),
      },
      ...relationshipColumn,
      {
        title: "别名／会议用语",
        dataIndex: "aliases",
        width: 150,
        render: (values: string[]) => (
          <Space wrap size={[4, 4]}>
            {values.map((value) => (
              <Tag key={value}>{value}</Tag>
            ))}
          </Space>
        ),
      },
      { title: "说明／映射", dataIndex: "note", width: 320 },
      {
        title: "状态",
        dataIndex: "status",
        width: 90,
        render: (value) => (
          <Tag color={value === "启用" ? "success" : "default"}>{value}</Tag>
        ),
      },
      {
        title: "更新时间",
        dataIndex: "updatedAt",
        width: 150,
        render: (value: string) => (
          <span className="table-date" title={value}>
            {compactDateTime(value)}
          </span>
        ),
      },
    ];
  }, [activeKey, parentConfig, parentNameById]);

  const handleActiveKeyChange = (key: string) => {
    setActiveKey(key as DictionaryKey);
    setParentFilter(undefined);
    setAddOpen(false);
    form.resetFields();
  };

  const openAddModal = () => {
    form.resetFields();
    if (parentConfig && parentFilter) {
      form.setFieldValue(
        "parentIds",
        parentConfig.multiple ? [parentFilter] : parentFilter,
      );
    }
    setAddOpen(true);
  };

  const closeAddModal = () => {
    setAddOpen(false);
    form.resetFields();
  };

  const handleAdd = (values: DictionaryFormValues) => {
    const parentIds = Array.isArray(values.parentIds)
      ? values.parentIds
      : values.parentIds
        ? [values.parentIds]
        : [];
    setDictionaries((current) => ({
      ...current,
      [activeKey]: [
        {
          id: `DICT-${Date.now()}`,
          name: values.name,
          code: values.code,
          aliases: values.aliases
            ? values.aliases.split(/[,，]/).map((item) => item.trim())
            : [],
          parentIds,
          note: values.note ?? "",
          status: "启用",
          updatedAt: "刚刚",
        },
        ...current[activeKey],
      ],
    }));
    closeAddModal();
    message.success("演示字典项已加入当前页面");
  };

  const handleTaxonomyUpload: UploadProps["beforeUpload"] = (file) => {
    if (user.role !== "admin") {
      message.error("只有管理员可以上传并发布产品平台菜单");
      return false;
    }
    setPreflighting(true);
    setImportPreview(null);
    void preflightTaxonomyExcel(file)
      .then((result) => {
        setImportPreview(result);
        setImportOpen(true);
        if (result.valid) {
          message.success("Excel预检完成，尚未写入数据库");
        }
      })
      .catch((error: unknown) => {
        message.error(
          error instanceof Error ? error.message : "Excel预检失败",
        );
      })
      .finally(() => setPreflighting(false));
    return false;
  };

  const publishTaxonomyImport = async () => {
    if (
      !importPreview?.valid ||
      !importPreview.previewToken ||
      !importPreview.file.sha256
    ) {
      return;
    }
    setCommittingImport(true);
    try {
      const result = await commitTaxonomyImport(
        importPreview.previewToken,
        importPreview.file.sha256,
      );
      message.success(result.message);
      await reloadDataset();
      setImportOpen(false);
      setImportPreview(null);
    } catch (error) {
      message.error(
        error instanceof Error ? error.message : "数据字典发布失败",
      );
    } finally {
      setCommittingImport(false);
    }
  };

  return (
    <div className="page-stack">
      <div className="dictionary-summary">
        <div>
          <DatabaseOutlined />
          <span>主数据项</span>
          <strong>
            {Object.values(dictionaries).reduce(
              (sum, items) => sum + items.length,
              0,
            )}
          </strong>
        </div>
        <div>
          <SettingOutlined />
          <span>规则</span>
          <strong>AI只推荐，不自动新建</strong>
        </div>
        <div>
          <HistoryOutlined />
          <span>变更</span>
          <strong>保留版本与说明</strong>
        </div>
      </div>

      <Card className="content-card table-card">
        <div className="table-toolbar">
          <Tabs
            activeKey={activeKey}
            onChange={handleActiveKeyChange}
            items={DICTIONARY_TABS.map((key) => ({
              key,
              label: `${DICTIONARY_LABELS[key]} ${dictionaries[key].length}`,
            }))}
          />
          <Space wrap className="dictionary-toolbar-actions">
            {parentConfig ? (
              <Select
                allowClear
                aria-label={`${parentConfig.label}筛选`}
                className="dictionary-parent-filter"
                onChange={setParentFilter}
                optionFilterProp="label"
                options={parentOptions.map((item) => ({
                  label: item.name,
                  value: item.id,
                }))}
                placeholder={`按${parentConfig.label}筛选`}
                showSearch
                value={parentFilter}
              />
            ) : null}
            <Upload
              beforeUpload={handleTaxonomyUpload}
              showUploadList={false}
              accept=".xlsx"
              disabled={user.role !== "admin" || preflighting}
            >
              <Button
                loading={preflighting}
                disabled={user.role !== "admin"}
                icon={<CloudUploadOutlined />}
              >
                预检并导入Excel
              </Button>
            </Upload>
            {user.role !== "admin" ? <Tag>仅管理员可导入</Tag> : null}
            <Button
              type="primary"
              icon={<PlusOutlined />}
              onClick={openAddModal}
              disabled={user.role !== "admin" || activeKey === "platforms"}
              title={
                activeKey === "platforms"
                  ? "产品平台菜单名称及初始内容仅通过管理员Excel维护"
                  : user.role !== "admin"
                    ? "只有管理员可维护数据字典"
                    : undefined
              }
            >
              新增{DICTIONARY_LABELS[activeKey]}
            </Button>
          </Space>
        </div>
        {activeKey === "platforms" ? (
          <div className="taxonomy-schema-grid">
            {taxonomy.technologies.filter((item) => isActivePlatformStatus(item.status)).map((technology) => {
              const level2 = technology.levels.find(
                (item) => item.level === 2,
              );
              const level3 = technology.levels.find(
                (item) => item.level === 3,
              );
              return (
                <article key={technology.id}>
                  <div className="taxonomy-schema-grid__head">
                    <strong>{technology.name}</strong>
                    <Tag color={level2 && level3 ? "blue" : "default"}>
                      {getActivePlatformLeaves(technology).length} 个具体平台
                    </Tag>
                  </div>
                  {level2 && level3 ? (
                    <>
                      <div>
                        <span>二级 · {level2.name}</span>
                        <Space wrap size={[4, 4]}>
                          {activePlatformValues(level2).map((value) => (
                            <Tag key={value.id}>{value.name}</Tag>
                          ))}
                        </Space>
                      </div>
                      <div>
                        <span>三级 · {level3.name}</span>
                        <Space wrap size={[4, 4]}>
                          {activePlatformValues(level3).map((value) => (
                            <Tag key={value.id}>{value.name}</Tag>
                          ))}
                        </Space>
                      </div>
                    </>
                  ) : (
                    <span className="muted">尚未通过Excel配置平台层级</span>
                  )}
                </article>
              );
            })}
          </div>
        ) : null}
        <Table
          rowKey="id"
          columns={columns}
          dataSource={visibleItems}
          pagination={false}
          scroll={{ x: parentConfig ? 1010 : 820 }}
        />
      </Card>

      <div className="dictionary-rules">
        <div><strong>标准名优先</strong><span>会议原文通过别名映射到统一主数据</span></div>
        <div><strong>层级归属</strong><span>产品平台关联技术，项目与职能关联客户</span></div>
        <div><strong>人工治理</strong><span>模型无法覆盖正式字典，停用项保留历史引用</span></div>
      </div>

      <Modal
        open={importOpen}
        title="产品平台Excel预检与发布"
        okText="确认发布"
        cancelText="取消"
        width={760}
        confirmLoading={committingImport}
        okButtonProps={{
          disabled:
            !importPreview?.valid || !importPreview.previewToken,
        }}
        onCancel={() => {
          if (!committingImport) setImportOpen(false);
        }}
        onOk={() => void publishTaxonomyImport()}
      >
        {importPreview ? (
          <div className="taxonomy-import-preview">
            <div className="taxonomy-import-preview__status">
              <Tag color={importPreview.valid ? "success" : "error"}>
                {importPreview.valid ? "预检通过 · 尚未写入" : "预检未通过"}
              </Tag>
              <strong>{importPreview.file.name}</strong>
              <span>{formatFileSize(importPreview.file.sizeBytes)}</span>
            </div>
            {importPreview.preview ? (
              <>
                <div className="taxonomy-import-counts">
                  <Statistic
                    title="技术"
                    value={importPreview.preview.counts.technologies}
                  />
                  <Statistic
                    title="二级内容"
                    value={importPreview.preview.counts.level2Values}
                  />
                  <Statistic
                    title="三级内容"
                    value={importPreview.preview.counts.level3Values}
                  />
                  <Statistic
                    title="具体平台"
                    value={importPreview.preview.counts.platforms}
                  />
                </div>
                <div className="taxonomy-import-list">
                  {importPreview.preview.technologies.map((technology) => (
                    <div key={technology.name}>
                      <strong>{technology.name}</strong>
                      <span>
                        {technology.level2?.name ?? "未配置二级"}：
                        {technology.level2?.values
                          .map((item) => item.name)
                          .join("、") || "—"}
                      </span>
                      <span>
                        {technology.level3?.name ?? "未配置三级"}：
                        {technology.level3?.values
                          .map((item) => item.name)
                          .join("、") || "—"}
                      </span>
                      {technology.platforms.length ? (
                        <small>
                          生成：
                          {technology.platforms
                            .map((item) => item.name)
                            .join("、")}
                        </small>
                      ) : null}
                    </div>
                  ))}
                </div>
              </>
            ) : null}
            {importPreview.errors.length ? (
              <div className="taxonomy-import-issues" role="alert">
                {importPreview.errors.map((item, index) => (
                  <p key={`${item.code}-${index}`}>
                    <strong>{item.code}</strong> · {item.message}
                    {item.row ? `（第${item.row}行）` : ""}
                  </p>
                ))}
              </div>
            ) : null}
            {importPreview.warnings.length ? (
              <div className="taxonomy-import-warnings">
                {importPreview.warnings.map((item, index) => (
                  <p key={`${item.code}-${index}`}>{item.message}</p>
                ))}
              </div>
            ) : null}
            <p className="muted">
              发布采用安全合并：新增与更新本次内容，不删除附件中未列出的旧值；相同文件重复发布不会重复写入。
            </p>
          </div>
        ) : null}
      </Modal>

      <Modal
        forceRender
        open={addOpen}
        title={`新增${DICTIONARY_LABELS[activeKey]}`}
        okText="保存"
        cancelText="取消"
        onCancel={closeAddModal}
        onOk={() => form.submit()}
      >
        <Form form={form} layout="vertical" onFinish={handleAdd}>
          {parentConfig ? (
            <Form.Item
              name="parentIds"
              label={parentConfig.label}
              rules={[
                {
                  required: true,
                  message: `请选择${parentConfig.label}`,
                },
              ]}
            >
              <Select
                mode={parentConfig.multiple ? "multiple" : undefined}
                optionFilterProp="label"
                options={parentOptions.map((item) => ({
                  label: item.name,
                  value: item.id,
                }))}
                placeholder={`请选择${parentConfig.label}`}
                showSearch
              />
            </Form.Item>
          ) : null}
          <Form.Item name="name" label="标准名称" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="code" label="编码" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="aliases" label="别名（用逗号分隔）">
            <Input />
          </Form.Item>
          <Form.Item name="note" label="说明／映射">
            <Input.TextArea rows={3} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}

function IntentBaoShell() {
  const { user, logout } = useAuth();
  const [activeView, setActiveView] = useState<ViewKey>("overview");
  const [collapsed, setCollapsed] = useState(false);
  const [loadedDataset, setDataset] = useState<MvpDataset | null>(null);
  const [source, setSource] = useState<DataSourceMode>("loading");
  const [loadError, setLoadError] = useState("");
  const [evidenceSelection, setEvidenceSelection] = useState<EvidenceSelection>();
  const [activePackageId, setActivePackageId] = useState<string>();

  const reloadDataset = useMemo(() => latestRefresh(loadBootstrapDataset, (data) => {
    setDataset(data);
    setSource("api");
    setLoadError("");
  }), []);
  const analysisMonitor = useAnalysisMonitor(loadedDataset?.meetings ?? [], reloadDataset);
  const { taskSnapshots } = analysisMonitor;
  const dataset = useMemo(() => loadedDataset && ({
    ...loadedDataset,
    meetings: loadedDataset.meetings.map((meeting) => withAnalysisProgress(meeting, taskSnapshots[meeting.id])),
  }), [loadedDataset, taskSnapshots]);

  const scopes = [...new Set(dataset?.meetings.map((item) => item.dataClass))].sort();
  const scopeLabel = source === "loading" ? "数据加载中" : scopes.length > 1
    ? `混合数据（${scopes.join("、")}）` : scopes[0] ?? "暂无资料";
  const currentView = resolveAuthorizedView(user.role, activeView);
  const visibleNavigationSections = navigationSections
    .map((section) => ({
      ...section,
      items: section.items.filter((item) =>
        canAccessView(user.role, item.key),
      ),
    }))
    .filter((section) => section.items.length > 0);
  const navItems: MenuProps["items"] = visibleNavigationSections.map(
    (section) => ({
      type: "group",
      children: section.items,
    }),
  );

  const navigateTo = useCallback<NavigateTo>(
    (key, packageId) => {
      const authorizedView = resolveAuthorizedView(user.role, key);
      setActiveView(authorizedView);
      setActivePackageId(authorizedView === key ? packageId : undefined);
    },
    [user.role],
  );

  const openEvidence = useCallback<OpenEvidence>((evidenceId, statusKey, historyId) => {
    if (evidenceId) setEvidenceSelection({ evidenceId, statusKey, historyId });
  }, []);

  const handleDatasetLoadError = useCallback((error: unknown) => {
    if (error instanceof ApiClientError && error.status === 401) return;
    setLoadError(error instanceof Error ? `本地API数据加载失败：${error.message}` : "本地API数据加载失败，请确认后端已启动。");
  }, []);

  useEffect(() => {
    let subscribed = true;
    void reloadDataset().catch((error) => { if (subscribed) handleDatasetLoadError(error); });
    return () => { subscribed = false; };
  }, [reloadDataset, handleDatasetLoadError]);

  const updateDataset = <K extends keyof MvpDataset>(
    key: K,
    value: React.SetStateAction<MvpDataset[K]>,
  ) => {
    setDataset((current) => {
      if (!current) return current;
      const nextValue =
        typeof value === "function"
          ? (value as (previous: MvpDataset[K]) => MvpDataset[K])(current[key])
          : value;
      return { ...current, [key]: nextValue };
    });
  };

  const evidence = dataset?.evidence.find((item) => item.id === evidenceSelection?.evidenceId);
  const decision = dataset && evidenceSelection ? resolveEvidenceDecision(dataset, evidenceSelection) : undefined;
  const historyKey = evidenceSelection?.statusKey ?? (decision && (
    "statusKey" in decision ? decision.statusKey : "intentId" in decision ? decision.intentId : decision.id
  ));
  const evidenceHistory = dataset?.history.filter((item) => item.intentId === historyKey) ?? [];
  const currentMeta = pageMeta[currentView];
  const latestFormalUpdate = [...(dataset?.formalIntents ?? [])]
    .map((item) => item.confirmedAt)
    .filter(Boolean)
    .sort()
    .at(-1);

  const content = (() => {
    if (!dataset) {
      return (
        <Card className="content-card">
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              loadError || "正在连接本地API并加载意向数据…"
            }
          />
          {loadError ? (
            <div className="empty-action">
              <Button
                type="primary"
                onClick={() =>
                  void reloadDataset().catch(handleDatasetLoadError)
                }
              >
                重新加载
              </Button>
            </div>
          ) : (
            <Progress percent={35} showInfo={false} status="active" />
          )}
        </Card>
      );
    }
    const speakerMeetingIds = new Set(
      dataset.speakers.map((speaker) => speaker.meetingId),
    );
    const speakerMeetingId =
      (activePackageId && speakerMeetingIds.has(activePackageId)
        ? activePackageId
        : undefined) ??
      dataset.meetings.find(
        (meeting) =>
          meeting.status === "待身份校验" &&
          speakerMeetingIds.has(meeting.id),
      )?.id ??
      dataset.speakers[0]?.meetingId;
    switch (currentView) {
      case "meetings":
        return (
          <MeetingsPage
            analysisMonitor={analysisMonitor}
            packageProjects={dataset.packageProjects ?? []}
            dictionaries={dataset.dictionaries}
            meetings={dataset.meetings}
            onNavigate={navigateTo}
            source={source}
            reloadDataset={reloadDataset}
          />
        );
      case "speakers":
        return (
          <SpeakersPage
            canPlayAudio={user.role === "admin" || user.role === "user"}
            speakers={dataset.speakers}
            meetings={dataset.meetings}
            meetingId={speakerMeetingId}
            functions={dataset.dictionaries.functions}
            onNavigate={navigateTo}
            onMeetingChange={setActivePackageId}
            reloadDataset={reloadDataset}
          />
        );
      case "insights":
        return (
          <InsightsPage
            meetings={dataset.meetings}
            onNavigate={navigateTo}
            intents={dataset.intents}
            evidence={dataset.evidence}
            taxonomy={dataset.platformTaxonomy}
            meetingId={activePackageId}
            onEvidence={openEvidence}
            reloadDataset={reloadDataset}
          />
        );
      case "technology":
        return (
          <TechnologyPage
            intents={dataset.formalIntents}
            dictionaries={dataset.dictionaries}
            taxonomy={dataset.platformTaxonomy}
            onEvidence={openEvidence}
          />
        );
      case "competition":
        return (
          <CompetitionPage
            intents={dataset.formalIntents}
            competitiveIntents={dataset.competitiveIntents}
            dictionaries={dataset.dictionaries}
            taxonomy={dataset.platformTaxonomy}
            onEvidence={openEvidence}
          />
        );
      case "customer":
        return (
          <CustomerPage
            initialCustomer={dataset.meetings.find((item) => item.id === activePackageId)?.customer}
            intents={dataset.formalIntents}
            dictionaries={dataset.dictionaries}
            onEvidence={openEvidence}
          />
        );
      case "history":
        return (
          <HistoryPage
            history={dataset.history}
            intents={dataset.formalIntents}
            evidence={dataset.evidence}
            onEvidence={openEvidence}
          />
        );
      case "dictionary":
        return (
          <DictionaryPage
            dictionaries={dataset.dictionaries}
            setDictionaries={(value) => updateDataset("dictionaries", value)}
            taxonomy={dataset.platformTaxonomy}
            reloadDataset={reloadDataset}
          />
        );
      case "settings":
        return <ModelSettingsPage />;
      case "evaluation":
        return (
          <EvaluationPage
            meetings={dataset.meetings}
            intents={dataset.intents}
            evidence={dataset.evidence}
            dictionaries={dataset.dictionaries}
          />
        );
      default:
        return (
          <OverviewPage
            data={dataset}
            onNavigate={navigateTo}
            onEvidence={openEvidence}
          />
        );
    }
  })();

  return (
    <Layout className="intent-app">
      <Sider
        width={236}
        collapsedWidth={76}
        collapsed={collapsed}
        className="app-sider"
        trigger={null}
      >
        <div className="brand-block">
          <div className="brand-mark" aria-hidden="true">
            <i />
            <i />
            <i />
          </div>
          {!collapsed ? (
            <div>
              <strong>意向宝</strong>
              <span>客户意向智能体</span>
            </div>
          ) : null}
        </div>
        <Menu
          mode="inline"
          selectedKeys={[currentView]}
          items={navItems}
          onClick={({ key }) => navigateTo(key as ViewKey)}
          className="app-menu"
        />
        <div className="sider-foot">
          {!collapsed ? (
            <>
              <span className="simulation-flag">
                {scopeLabel}
              </span>
              <p>
                {source === "loading" ? "正在连接本地API" : "资料包数据属性"}
              </p>
            </>
          ) : (
            <Tooltip title={scopeLabel}>
              <span className="simulation-dot">
                {source === "loading" ? "…" : scopeLabel.slice(0, 1)}
              </span>
            </Tooltip>
          )}
        </div>
      </Sider>

      <Layout>
        <header className="top-header">
          <Button
            type="text"
            aria-label={collapsed ? "展开导航" : "收起导航"}
            icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => setCollapsed((value) => !value)}
            className="collapse-button"
          />
          <div className="top-header__title">
            <span>{currentMeta.eyebrow}</span>
            <strong>{currentMeta.title}</strong>
          </div>
          <div className="top-header__right">
            <Tooltip title={`API：${API_BASE}`}>
              <Tag
                icon={source === "mock" ? <WarningOutlined /> : <ApiOutlined />}
                color={source === "api" ? "success" : "gold"}
              >
                {source === "api"
                  ? "本地API"
                  : source === "loading"
                    ? "连接中"
                    : "演示回退"}
              </Tag>
            </Tooltip>
            <div className="operator-avatar">
              {user.displayName.slice(0, 1)}
            </div>
            <div className="operator-copy">
              <strong>{user.displayName}</strong>
              <span>{user.role === "admin" ? "管理员" : "普通用户"}</span>
            </div>
            <Tooltip title="退出登录">
              <Button
                type="text"
                aria-label="退出登录"
                icon={<LogoutOutlined />}
                onClick={() => {
                  void logout().catch(() => message.error("退出登录失败"));
                }}
              />
            </Tooltip>
          </div>
        </header>

        <nav className="mobile-nav" aria-label="移动端主导航">
          {visibleNavigationSections.map((section) => (
            <div
              className="mobile-nav__group"
              role="group"
              aria-label={section.label}
              key={section.key}
            >
              <div className="mobile-nav__items">
                {section.items.map((item) => (
                  <button
                    type="button"
                    key={item.key}
                    className={currentView === item.key ? "is-active" : ""}
                    aria-current={currentView === item.key ? "page" : undefined}
                    onClick={() => navigateTo(item.key)}
                  >
                    {item.icon}
                    <span>{item.label}</span>
                  </button>
                ))}
              </div>
            </div>
          ))}
        </nav>

        <DataScopeBanner source={source} label={scopeLabel} />

        <Content className="app-content">
          {currentView !== "overview" ? (
            <div className="page-intro">
              <div>
                <span>{currentMeta.eyebrow}</span>
                <Title level={1}>{currentMeta.title}</Title>
                <Paragraph>{currentMeta.description}</Paragraph>
              </div>
              {currentView !== "settings" ? (
                <div className="page-intro__status">
                  <ClockCircleOutlined />
                  <span>最新正式状态</span>
                  <strong>{compactDateTime(latestFormalUpdate)}</strong>
                </div>
              ) : null}
            </div>
          ) : null}
          {content}
          <footer className="app-footer">
            <span>意向宝 · 初版流程验证</span>
          </footer>
        </Content>
      </Layout>

      <EvidenceDrawer
        open={Boolean(evidenceSelection)}
        evidence={evidence}
        canPreview={user.role === "admin" || user.role === "user"}
        decision={decision}
        history={evidenceHistory}
        onClose={() => setEvidenceSelection(undefined)}
      />
    </Layout>
  );
}

export default function IntentBaoApp() {
  return (
    <ConfigProvider
      theme={{
        token: {
          colorPrimary: "#175ea6",
          colorInfo: "#175ea6",
          colorSuccess: "#128269",
          colorWarning: "#c47b16",
          colorError: "#b83c38",
          colorText: "#152239",
          colorTextSecondary: "#667085",
          colorBorderSecondary: "#e7ebf1",
          borderRadius: 8,
          fontFamily:
            '"Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", Arial, sans-serif',
        },
        components: {
          Button: { controlHeight: 36, fontWeight: 600 },
          Card: { paddingLG: 20 },
          Menu: {
            itemHeight: 44,
            itemBorderRadius: 6,
            itemSelectedBg: "#e8f1fb",
            itemSelectedColor: "#175ea6",
          },
          Table: {
            headerBg: "#f5f7fa",
            headerColor: "#475467",
            rowHoverBg: "#f7fbff",
          },
        },
      }}
    >
      <AntApp>
        <IntentBaoShell />
      </AntApp>
    </ConfigProvider>
  );
}
