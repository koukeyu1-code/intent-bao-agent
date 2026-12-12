import assert from "node:assert/strict";
import { access, readFile } from "node:fs/promises";
import test from "node:test";
import * as platformTaxonomy from "../app/platform-taxonomy.ts";
import * as workflowGuards from "../app/workflow-guards.ts";
import * as appTypes from "../app/types.ts";
import { componentHarness, elements, loadModule, renderedText } from "./helpers/component-harness.mjs";
import {
  ADOPTION_STAGE_ORDER,
  assertConfirmedStage,
  buildIntentConfirmPayload,
  computeOverviewMetrics,
  groupFormalIntentsByScope,
  latestFormalStatus,
  resolveEvidenceDecision,
} from "../app/intent-view-models.ts";

const projectRoot = new URL("../", import.meta.url);

async function render() {
  const workerUrl = new URL("../dist/server/index.js", import.meta.url);
  workerUrl.searchParams.set("test", `${process.pid}-${Date.now()}`);
  const { default: worker } = await import(workerUrl.href);
  const handler =
    typeof worker === "function" ? worker : worker.fetch.bind(worker);

  return handler(
    new Request("http://localhost/", {
      headers: { accept: "text/html" },
    }),
    {
      ASSETS: {
        fetch: async () => new Response("Not found", { status: 404 }),
      },
    },
    {
      waitUntil() {},
      passThroughOnException() {},
    },
  );
}

test("server-renders the authenticated application gate", async () => {
  const response = await render();
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type") ?? "", /^text\/html\b/i);

  const html = await response.text();
  assert.match(html, /<title>意向宝｜让客户声音照进产品规划<\/title>/i);
  assert.match(html, /让客户声音照进产品规划/);
  assert.match(html, /正在检查登录状态/);
  assert.match(html, /role="status"/);
  assert.doesNotMatch(
    html,
    /连接结果明确前不展示内置演示业务数据/,
    "protected application content must not be server-rendered before authentication",
  );
  assert.doesNotMatch(html, /关键意向结构化准确率 85%/);
  assert.doesNotMatch(html, /codex-preview|react-loading-skeleton/i);
  assert.doesNotMatch(html, /Your site is taking shape|Building your site/i);
});

test("removes starter assets and keeps product metadata", async () => {
  const [layout, packageJson] = await Promise.all([
    readFile(new URL("../app/layout.tsx", import.meta.url), "utf8"),
    readFile(new URL("../package.json", import.meta.url), "utf8"),
  ]);

  assert.match(layout, /意向宝｜让客户声音照进产品规划/);
  assert.match(layout, /\/og\.png/);
  assert.doesNotMatch(layout, /codex-preview|Starter Project|favicon\.svg/);
  assert.doesNotMatch(packageJson, /react-loading-skeleton/);

  await access(new URL("../public/og.png", import.meta.url));
  await assert.rejects(access(new URL("../app/_sites-preview", projectRoot)));
});

test("keeps the login card free of the redundant English brand line", async () => {
  const loginGateSource = await readFile(
    new URL("../app/login-gate.tsx", import.meta.url),
    "utf8",
  );

  assert.doesNotMatch(loginGateSource, /INTENT BAO|INTENT 包/);
  assert.match(loginGateSource, /登录意向宝/);
});

test("serializes model-setting operations and locks the form while one request is active", async () => {
  const source = await readFile(
    new URL("../app/model-settings-page.tsx", import.meta.url),
    "utf8",
  );

  assert.match(source, /activeOperationRef = useRef<ModelOperation \| undefined>/);
  assert.equal(
    source.match(/if \(!beginOperation\("(?:models|test|save|clear-key)"\)\) return;/g)
      ?.length,
    4,
    "model list, connection test, save, and key clearing must share one synchronous operation lock",
  );
  assert.equal(
    source.match(/finishOperation\("(?:models|test|save|clear-key)"\)/g)?.length,
    4,
    "every model operation must release the shared lock in its finally block",
  );
  assert.match(source, /<Form[\s\S]{0,180}disabled=\{loading \|\| operationBusy\}/);
  assert.match(source, /loading=\{activeOperation === "clear-key"\}/);
  assert.match(
    source,
    /disabled=\{[\s\S]{0,100}operationBusy[\s\S]{0,100}!settings\.apiKeyConfigured/,
    "clearing the key must be unavailable while another operation is active",
  );
});

test("groups navigation and keeps competitive intelligence separate from formal states", async () => {
  const [appSource, apiSource, mockSource, typesSource, stylesSource] = await Promise.all([
    readFile(new URL("../app/intent-bao-app.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/api-client.ts", import.meta.url), "utf8"),
    readFile(new URL("../app/mock-data.ts", import.meta.url), "utf8"),
    readFile(new URL("../app/types.ts", import.meta.url), "utf8"),
    readFile(new URL("../app/globals.css", import.meta.url), "utf8"),
  ]);

  assert.match(typesSource, /\| "competition"/);
  assert.match(appSource, /label: "业务流程"[\s\S]*label: "视角模块"[\s\S]*label: "基础配置"/);
  assert.match(appSource, /navigationSections\s*\.map\(\(section\) =>/);
  assert.match(
    appSource,
    /items: section\.items\.filter\(\(item\) =>[\s\S]{0,100}canAccessView\(user\.role, item\.key\)/,
    "desktop and mobile navigation must derive visibility from the authenticated role",
  );
  assert.match(appSource, /items=\{navItems\}/);
  assert.match(appSource, /visibleNavigationSections\.map\(\(section\) =>/);
  assert.match(
    appSource,
    /const currentView = resolveAuthorizedView\(user\.role, activeView\)/,
    "rendering must sanitize stale administrator-only selections",
  );
  assert.match(appSource, /switch \(currentView\)/);
  assert.doesNotMatch(
    appSource,
    /switch \(activeView\)/,
    "protected content must never render directly from unchecked navigation state",
  );
  assert.doesNotMatch(appSource, /className="mobile-nav__group-label"/);
  assert.match(stylesSource, /\.app-menu \.ant-menu-item-group-title \{\s*display: none;/);
  assert.match(appSource, /aria-current=\{currentView === item\.key \? "page" : undefined\}/);
  assert.match(appSource, /case "competition":/);
  assert.match(appSource, /competitiveIntents=\{dataset\.competitiveIntents\}/);

  assert.match(typesSource, /mappedTechnology:\s*string/);
  assert.match(mockSource, /dataClass: "模拟数据"/);
  assert.match(mockSource, /mockCompetitiveIntents/);
  assert.doesNotMatch(
    apiSource,
    /data\.competitiveIntents \?\? mockCompetitiveIntents/,
    "API mode must not silently mix built-in demo competitor data into customer results",
  );
  assert.match(
    apiSource,
    /competitiveIntents:\s*data\.competitiveIntents \?\? \[\]/,
    "an API response without competitor data must render an honest empty state",
  );
  assert.match(
    appSource,
    /const mappedTechnologyCompetitors = useMemo[\s\S]{0,900}requireConcretePlatform: true/,
    "competition statistics must first exclude records without a concrete leaf mapping",
  );
  assert.match(
    appSource,
    /const competitorScoped = useMemo[\s\S]{0,500}cascadeModel\.selection[\s\S]{0,160}requireConcretePlatform: true/,
    "competition results must use the same three-level cascade selection as the technology view",
  );
  assert.match(
    appSource,
    /technologyCompetitorCount - mappedTechnologyCompetitors\.length/,
    "the unmapped count must be calculated at technology scope rather than from the active leaf filter",
  );
  assert.match(appSource, /竞品区为脱敏模拟情报/);
  assert.match(appSource, /item\?\.attitude \?\? null/);
  assert.doesNotMatch(
    appSource,
    /竞品[^\n]{0,40}(平均分|总评分)/,
    "competitive view must compare function signals instead of scoring a customer",
  );
});

test("keeps the overview promise and navigation actions aligned", async () => {
  const [appSource, stylesSource] = await Promise.all([
    readFile(new URL("../app/intent-bao-app.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/globals.css", import.meta.url), "utf8"),
  ]);

  assert.match(appSource, /把客户会议自动整理成/);
  assert.match(appSource, /“客户 × 技术 × 产品 × 职能”/);
  assert.match(appSource, /助力业务突破与产品规划/);
  assert.match(appSource, /待确认意向\{pendingCount\}条/);
  assert.match(
    appSource,
    /onClick=\{\(\) => onNavigate\("customer"\)\}[\s\S]*查看意向地图/,
  );
  assert.match(stylesSource, /\.hero-kicker \{[\s\S]*font-size: 15px;/);
});

test("orders dictionary categories and exposes parent relationship selectors", async () => {
  const [appSource, mockSource, typesSource] = await Promise.all([
    readFile(new URL("../app/intent-bao-app.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/mock-data.ts", import.meta.url), "utf8"),
    readFile(new URL("../app/types.ts", import.meta.url), "utf8"),
  ]);

  assert.match(
    appSource,
    /统一技术、产品平台、客户、项目、职能内容与别名，减少语义抽取结果歧义。/,
  );
  assert.match(
    appSource,
    /const DICTIONARY_TABS:[\s\S]*"technologies",[\s\S]*"platforms",[\s\S]*"customers",[\s\S]*"projects",[\s\S]*"functions"/,
  );
  assert.match(appSource, /platforms: \{ source: "technologies", label: "所属技术"/);
  assert.match(appSource, /projects: \{ source: "customers", label: "所属客户"/);
  assert.match(appSource, /functions: \{ source: "customers", label: "所属客户"/);
  assert.match(appSource, /className="dictionary-parent-filter"/);
  assert.match(appSource, /name="parentIds"/);
  assert.match(typesSource, /parentIds\?: string\[\]/);
  assert.match(mockSource, /parentIds: string\[\] = \[\]/);
  assert.doesNotMatch(appSource, /关键意向结构化准确率 85%/);
});

test("keeps speaker labels and intent actions inside their responsive containers", async () => {
  const [appSource, stylesSource] = await Promise.all([
    readFile(new URL("../app/intent-bao-app.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/globals.css", import.meta.url), "utf8"),
  ]);

  assert.match(appSource, /className="speaker-list-item__meta"/);
  assert.match(appSource, /aria-pressed=\{mergeMode \? mergeIds\.includes\(speaker\.id\) : activeSpeaker\?\.id === speaker\.id\}/);
  assert.match(
    stylesSource,
    /\.speaker-list-item__meta strong,[\s\S]{0,180}white-space: nowrap;/,
  );

  assert.match(appSource, /className="intent-row-actions"/);
  assert.match(appSource, /tableLayout="fixed"/);
  assert.match(appSource, /columnWidth: 48/);
  assert.match(appSource, /scroll=\{\{ x: 1220 \}\}/);
  assert.match(
    stylesSource,
    /\.intent-row-actions \{[\s\S]{0,180}grid-template-columns: repeat\(3, minmax\(0, 1fr\)\)/,
  );
  assert.match(
    stylesSource,
    /\.intent-row-actions \.ant-btn \{[\s\S]{0,180}padding-inline: 5px;/,
  );
});

test("keeps P0 planning views on formal statuses and persists workflow actions", async () => {
  const [appSource, apiSource, typesSource] = await Promise.all([
    readFile(new URL("../app/intent-bao-app.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/api-client.ts", import.meta.url), "utf8"),
    readFile(new URL("../app/types.ts", import.meta.url), "utf8"),
  ]);

  assert.match(typesSource, /formalIntents:\s*FormalIntentStatus\[\]/);
  assert.match(
    typesSource,
    /competitiveIntents:\s*CompetitiveIntentStatus\[\]/,
  );
  assert.match(
    apiSource,
    /\/formal-intent-statuses\?current_only=true/,
    "formal planning state must come from the formal-status endpoint",
  );

  const formalViewBindings =
    appSource.match(/intents=\{dataset\.formalIntents\}/g) ?? [];
  assert.equal(
    formalViewBindings.length,
    4,
    "technology, competition, customer, and history views must use formal statuses",
  );
  assert.doesNotMatch(
    appSource,
    /<TechnologyPage[\s\S]{0,160}intents=\{dataset\.intents\}/,
  );
  assert.doesNotMatch(
    appSource,
    /<CustomerPage[\s\S]{0,160}intents=\{dataset\.intents\}/,
  );
  assert.doesNotMatch(
    appSource,
    /<CompetitionPage[\s\S]{0,220}intents=\{dataset\.intents\}/,
  );
  assert.doesNotMatch(
    appSource,
    /平均职能态度/,
    "planning views must not turn function-level evidence into a customer score",
  );
  assert.match(appSource, /不做客户平均分，也不形成客户总分/);
  assert.match(
    appSource,
    /未映射具体平台的竞品记录未计入/,
    "formal competitor comparisons must exclude records without a concrete platform mapping",
  );

  const createIndex = appSource.indexOf("const created = await createMeetingPackage(");
  const uploadIndex = appSource.indexOf(
    "uploadMeetingMaterial(createdId, selected as File,",
  );
  const analyzeIndex = appSource.indexOf(
    "analyzeMeetingPackage(createdId)",
  );
  assert.ok(
    createIndex >= 0 && uploadIndex > createIndex && analyzeIndex > uploadIndex,
    "meeting workflow must create, upload with the returned id, then analyze",
  );
  assert.ok(appSource.includes('let createdId = createdPackageId ?? ""'));
  assert.match(appSource.slice(createIndex, uploadIndex), /pendingUploadIds\(/);
  assert.doesNotMatch(appSource, /MTG-DEMO/);
  assert.match(
    apiSource,
    /\/meeting-packages\/\$\{meetingId\}\/files/,
  );
  assert.match(
    apiSource,
    /\/meeting-packages\/\$\{meetingId\}\/analyze/,
  );
  assert.doesNotMatch(
    apiSource,
    /adapter:\s*"mock"/,
    "analysis must use the server-side active model policy",
  );
  assert.match(
    apiSource,
    /\/model-settings/,
    "the frontend must expose the server-side model settings contract",
  );
  assert.match(
    apiSource,
    /loadPackageTasks/,
    "analysis must switch to background polling (202 + task progress)",
  );
  for (const operation of ["has", "delete"]) {
    assert.match(
      appSource,
      new RegExp(`watchingRef\\.current\\.${operation}\\(runId\\)`),
      `analysis watcher ${operation} must use runId`,
    );
    assert.doesNotMatch(
      appSource,
      new RegExp(`watchingRef\\.current\\.${operation}\\(meetingId\\)`),
      `analysis watcher ${operation} must not collapse concurrent runs for one meeting`,
    );
  }
  assert.match(
    appSource,
    /watchAnalysis\(meetingId,\s*result\.analysis_run\.id\)/,
    "forced analysis must watch the newly returned run id",
  );
  assert.match(apiSource, /attendees:\s*payload\.attendeeName/);
  assert.match(appSource, /name="attendeeName"/);
  assert.match(appSource, /name="attendeeRole"/);
  assert.match(appSource, /name="attendeeOrganization"/);
  assert.match(appSource, /name="attendeeFunction"/);
  assert.match(
    appSource,
    /okButtonProps=\{\{\s*disabled:\s*!fileList\.length\s*\|\|\s*submitting/,
  );
  assert.match(
    appSource,
    /disabled=\{!detail\.materials\.length\s*\|\|/,
    "the frontend only checks that material exists; the server owns model policy",
  );
  assert.doesNotMatch(
    appSource,
    /disabled=\{[\s\S]{0,120}detail\.dataClass !== "模拟数据"/,
    "non-mock data must reach the server-side model policy instead of being blocked in the UI",
  );
  assert.match(appSource, /materialTypeForFile\(file\.name\).*sizeLabel/s);

  assert.match(
    appSource,
    /updateIntentReviewDraft\(editing, preparedPlatformDraft\)/,
  );
  assert.match(
    appSource,
    /const refreshed = await reloadDataset\(\)[\s\S]{0,220}persisted\.adoptionStage !== expectedStage/,
  );
  const actionSource = appSource.slice(
    appSource.indexOf("const applyAction = useCallback"),
    appSource.indexOf("const saveEditing = async"),
  );
  const statusWriteIndex = actionSource.indexOf("updateIntentStatus(item, action, preparedNote)");
  assert.ok(
    statusWriteIndex >= 0 && actionSource.indexOf("await reloadDataset()") > statusWriteIndex,
    "status writes must carry the reviewed note and reload persisted results",
  );
  assert.match(
    appSource,
    /confirmSpeakerIdentity[\s\S]{0,500}await reloadDataset\(\)/,
  );
  assert.match(apiSource, /status:\s*"退回补充"/);
  assert.match(
    appSource,
    /intents=\{dataset\.formalIntents\}[\s\S]{0,180}evidence=\{dataset\.evidence\}/,
    "history must resolve stable formal status keys",
  );
  assert.match(appSource, /item\.statusKey === intentId/);
});

test("wires human review and client guards before workflow persistence", async () => {
  const appSource = await readFile(
    new URL("../app/intent-bao-app.tsx", import.meta.url),
    "utf8",
  );

  const identityValidationIndex = appSource.indexOf(
    "prepareSpeakerIdentity(speaker)",
  );
  const identityWriteIndex = appSource.indexOf(
    "await confirmSpeakerIdentity(speaker.id, speaker.version, identity)",
  );
  assert.ok(
    identityValidationIndex >= 0 && identityWriteIndex > identityValidationIndex,
    "speaker fields must be validated and normalized before confirmation",
  );
  assert.match(appSource, /reviewedSpeakerIds\.get\(activeSpeaker\.id\) === activeSpeaker\.version/);

  const platformValidationIndex = appSource.indexOf(
    "const preparedPlatformDraft = platformDraftDirty",
  );
  const suggestionWriteIndex = appSource.indexOf(
    "await updateIntentReviewDraft(editing, preparedPlatformDraft)",
  );
  const reviewValidationIndex = appSource.indexOf(
    "assertIntentReadyForSave(editing)",
  );
  assert.ok(
    reviewValidationIndex >= 0 &&
      platformValidationIndex > reviewValidationIndex &&
      suggestionWriteIndex > platformValidationIndex,
    "review fields and the full platform path must be validated before the atomic edit request",
  );
  assert.match(appSource, /summarizeSettledWrites\(persistenceResults\)/);
});

async function loadWorkspacePages(harness, api = {}) {
  const antd = new Proxy({ message: { success() {}, warning() {}, error() {} } }, {
    get: (components, name) => components[name] ?? String(name),
  });
  return loadModule("../../app/intent-bao-app.tsx", {
    react: harness.hooks, antd, "@ant-design/icons": {}, "./api-client": api,
    "./platform-taxonomy": platformTaxonomy, "./workflow-guards": workflowGuards, "./types": appTypes,
    "./analysis-progress": {}, "./intent-view-models": { latestFormalStatus }, "./evaluation-tsv": {},
    "./model-settings-page": {}, "./login-gate": {}, "./platform-cascade-select": {}, "./view-permissions": {}, "./evidence-source-review": {}, "./speaker-clips": {}, "./evidence-preview": {},
  });
}

test("竞争看板只比较同客户、技术、有效平台、明确项目和职能的已知态度", async () => {
  const harness = componentHarness();
  const { CompetitionPage } = await loadWorkspacePages(harness);
  const base = { customer: "客户甲", technologyId: "t", customerProject: "项目甲", functionName: "采购",
    platform: "同名规格", platformMappingStatus: "mapped", platformLeafId: "leaf", level2ValueId: "s", level3ValueId: "r" };
  const own = (name, attitude, extra) => ({ ...base, functionName: name, attitude, isCurrent: true, ...extra });
  const rival = (name, attitude, extra) => ({ ...base, functionName: name, attitude,
    competitor: "竞品甲", product: "型号甲", updatedAt: "2026-12-01", ...extra });
  const taxonomy = { technologies: [{ id: "t", name: "本技术", levels: [
    { level: 2, name: "尺寸", values: [{ id: "s", name: "27" }] },
    { level: 3, name: "刷新率", values: [{ id: "r", name: "180" }, { id: "r2", name: "240" }] },
  ], leaves: [
    { id: "leaf", level2ValueId: "s", level3ValueId: "r" },
    { id: "leaf2", level2ValueId: "s", level3ValueId: "r2" },
    { id: "retired", level2ValueId: "s", level3ValueId: "r", status: "inactive" },
  ] }] };
  const draw = (intents, competitiveIntents, dictionaries = { customers: [], projects: [] }) => {
    const nodes = elements(harness.render(CompetitionPage, { intents, competitiveIntents, dictionaries, taxonomy, onEvidence() {} }));
    const notes = nodes.filter((node) => node.props.className === "competition-insight").map(renderedText);
    const summary = renderedText(nodes.find((node) => node.props.className === "competition-summary-strip"));
    return { notes, summary };
  };
  const a = own("采购", 5), b = rival("采购", 3);
  const incomplete = [
    [[a], []], [[], [b]], [[own("采购", null)], [b]], [[a], [rival("采购", null)]],
    [[a], [rival("采购", 4, { customer: "客户乙" })]], [[a], [rival("采购", 4, { technologyId: "other" })]],
    [[a], [rival("采购", 4, { customerProject: "甲" })]],
    [[own("采购", 5, { customerProject: "客户项目待确认" })], [rival("采购", 4, { customerProject: "客户项目待确认" })]],
    [[own("采购", 5, { customerProject: undefined })], [rival("采购", 4, { customerProject: "" })]],
    [[a], [rival("采购", 3, { platformLeafId: "leaf2", level3ValueId: "r2" })]],
    [[own("采购", 5, { platformMappingStatus: "unmapped" })], [b]],
    [[own("采购", 5, { platformLeafId: "retired" })], [rival("采购", 4, { platformLeafId: "retired" })]],
  ];
  for (const [ours, theirs] of incomplete) {
    const { notes, summary } = draw(ours, theirs);
    assert.ok(notes.length > 0 && notes.every((note) => note.includes("缺少对照证据")));
    assert.match(summary, /竞品较强职能点0我方较强职能点0/);
    assert.doesNotMatch(notes.join(""), /态度相同|我方较强|竞品较强/);
  }
  for (const dictionaries of [
    { customers: [{ id: "c1", name: "客户甲" }, { id: "c2", name: "客户甲" }], projects: [] },
    { customers: [{ id: "c1", name: "客户甲" }], projects: [
      { id: "p1", name: "项目甲", parentIds: ["c1"] }, { id: "p2", name: "项目甲", parentIds: ["c1"] },
    ] },
  ]) assert.match(draw([a], [b], dictionaries).summary, /竞品较强职能点0我方较强职能点0/);
  const mixed = draw(
    [a, own("品质", 1), own("PM", 3), own("产品", 2), own("开发", null), own("售后", 5)],
    [rival("采购", 1, { platform: "旧显示名" }), rival("采购", 4, { product: "型号乙" }),
      rival("品质", 4), rival("PM", 3), rival("产品", 1), rival("开发", 5)],
  );
  assert.equal(mixed.notes.length, 1);
  assert.match(mixed.summary, /竞品较强职能点1我方较强职能点1/);
  for (const signal of ["竞品较强品质", "我方较强采购", "态度相同PM", "均未达强支持产品", "缺少对照证据开发、售后"]) {
    assert.ok(mixed.notes[0].includes(signal), mixed.notes[0]);
  }
  assert.match(draw([a], [rival("采购", 5), rival("采购", null, { updatedAt: "2026-12-02" })]).notes[0], /缺少对照证据/);
  assert.match(draw([a], [rival("采购", 2), rival("采购", 5, { product: "另一型号" })]).notes[0], /态度相同/);
});

test("确认页三个批量按钮只写入筛选后仍可勾选的意向，并保留同一筛选内的跨页选择", async (t) => {
  for (const [label, action] of [["退回补充", "return"], ["无法判断", "unknown"], ["批量确认", "confirm"]]) {
    await t.test(label, async () => {
      const harness = componentHarness();
      const writes = [];
      const { InsightsPage } = await loadWorkspacePages(harness, {
        updateIntentStatus: async (item, operation) => writes.push([item.id, operation]),
      });
      const intents = Array.from({ length: 12 }, (_, index) => ({
        id: `row-${index}`, evidenceId: `source-${index}`, version: 1,
        customer: index === 8 ? "客户乙" : "客户甲", status: index === 9 ? "退回补充" : "待确认",
        meetingId: index === 10 ? "meeting-b" : "meeting-a",
        technology: "三模", platform: "27QHD", functionName: "采购", blocker: "交期",
        confidence: 0.95, identityConfirmed: true, conflict: false, attitude: 4, adoptionStage: "内部评估",
      }));
      const props = {
        intents, taxonomy: { technologies: [] }, reloadDataset: async () => ({}), onEvidence() {},
        evidence: intents.map((item) => ({ id: item.evidenceId, meetingId: item.meetingId, quote: "希望评估交期" })),
      };
      const render = () => elements(harness.render(InsightsPage, props));
      const table = () => render().find((node) => node.type === "Table").props;
      const control = (className) => render().find((node) => node.props.className === className);
      const select = (...ids) => table().rowSelection.onChange(ids);
      const search = (query) => control("search-input").props.onChange({ target: { value: query } });
      const filterStatus = (status) => control("status-select").props.onChange(status);
      const check = (...ids) => {
        assert.deepEqual(table().rowSelection.selectedRowKeys, ids);
        assert.equal(renderedText(control("selected-count")), `已选 ${ids.length} 条`);
      };

      const page2 = table().dataSource[table().pagination.pageSize].id;
      select("row-0");
      select(...table().rowSelection.selectedRowKeys, page2, "row-8", "row-9", "row-10", "row-11");
      search("客户甲");
      check("row-0", page2, "row-9", "row-10", "row-11");
      search("");
      check("row-0", page2, "row-9", "row-10", "row-11");
      filterStatus("待确认");
      check("row-0", page2, "row-10", "row-11");
      filterStatus("全部");
      check("row-0", page2, "row-10", "row-11");
      props.meetingId = "meeting-a";
      check("row-0", page2, "row-11");
      props.meetingId = undefined;
      props.intents = intents.map((item) => item.id === "row-11" ? { ...item, status: "已确认" } : item);
      check("row-0", page2);

      const button = render().find((node) => node.type === "Button" && renderedText(node) === label);
      assert.equal(button.props.disabled, false);
      button.props.onClick();
      await harness.settle();
      assert.deepEqual(writes, [["row-0", action], [page2, action]]);
      check();
      select("row-0");
      search("客户乙");
      assert.deepEqual(table().dataSource.map((item) => item.id), ["row-8"]);
      check();
      assert.equal(render().find((node) => node.type === "Button" && renderedText(node) === label).props.disabled, true);
    });
  }
});

test("连续复核使用刷新后的同场待处理记录，失败不跳转且不沿用理由", async () => {
  const harness = componentHarness();
  const writes = [];
  let reject = true;
  const { InsightsPage } = await loadWorkspacePages(harness, {
    WriteOutcomeUnknownError: class extends Error {},
    updateIntentStatus: async (item, operation, note) => {
      if (reject) throw new Error("未保存");
      writes.push([item.id, operation, note]);
    },
  });
  const intents = Array.from({ length: 6 }, (_, i) => ({
    id: "row-" + i, evidenceId: "ev-" + i, version: 1, status: "待确认",
    meetingId: i === 1 ? "meeting-b" : "meeting-a", customer: "客户甲",
    confidence: i === 4 ? 0.99 : 0.5, identityConfirmed: i !== 2,
    attitude: 4, adoptionStage: "内部评估",
  }));
  const props = {
    intents, taxonomy: { technologies: [] }, meetings: [],
    evidence: intents.map((item) => ({ id: item.evidenceId, meetingId: item.meetingId, quote: "原文 " + item.id })),
    reloadDataset: async () => {
      if (writes.length) {
        props.intents = intents.map((row) => row.id === "row-3" || writes.some(([id]) => id === row.id)
          ? { ...row, status: "已确认" } : row);
      }
      return props;
    },
  };
  const render = () => elements(harness.render(InsightsPage, props));
  const table = () => render().find((node) => node.type === "Table").props;
  const modal = () => render().find((node) => node.props.title === "逐条人工复核");
  const note = () => render().find((node) => node.props["aria-label"] === "复核理由").props;
  const next = () => elements(modal().props.footer(null, { CancelBtn: "cancel", OkBtn: "ok" }))
    .find((node) => renderedText(node) === "确认并看下一条" && node.type === "Button");
  const filter = (value) => render().find((node) => node.props.className === "status-select").props.onChange(value);
  filter("待补齐");
  assert.deepEqual(table().dataSource.map((item) => item.id), ["row-2"]);
  filter("需逐条复核");
  const actions = elements(table().columns.at(-1).render(null, intents[0]));
  actions.find((node) => node.props.className === "intent-row-actions__confirm").props.onClick();
  assert.ok(next().props.disabled);
  note().onChange({ target: { value: "第一条理由" } });
  next().props.onClick();
  await harness.settle();
  assert.match(renderedText(modal()), /未保存/);
  assert.equal(note().value, "第一条理由");
  reject = false;
  next().props.onClick();
  await harness.settle();
  assert.match(renderedText(modal()), /原文 row-5/);
  assert.equal(note().value, "");
  assert.equal(next(), undefined);
  assert.ok(modal().props.okButtonProps.disabled);
  assert.deepEqual(writes, [["row-0", "confirm", "第一条理由"]]);
});

const formalStatus = (overrides = {}) => ({
  id: "formal-1",
  statusKey:
    "customer-a|tech-mini-led|platform-27|project-a|function-product",
  customer: "客户A",
  technology: "Mini LED",
  platform: "27英寸5K",
  customerProject: "客户A专业显示器",
  functionName: "产品",
  attitude: 4,
  adoptionStage: "产品项目规划",
  isSupporter: true,
  isResistance: false,
  conditions: [],
  blocker: "暂无明确卡点",
  evidenceId: "evidence-1",
  evidenceCount: 1,
  effectiveAt: "2026-07-30",
  confirmedAt: "2026-07-30T09:00:00",
  confirmedBy: "产品规划负责人",
  version: 1,
  isCurrent: true,
  ...overrides,
});

const observation = (overrides = {}) => ({
  id: "observation-1",
  version: 2,
  meetingId: "meeting-a",
  customer: "客户A",
  technology: "Mini LED",
  platform: "27英寸5K",
  customerProject: "客户A专业显示器",
  functionName: "产品",
  person: "赵总",
  attitude: 4,
  adoptionStage: "产品项目规划",
  confidence: 0.92,
  decisionImpact: "推动",
  supportReason: "愿意推动样机",
  blocker: "暂无明确卡点",
  status: "待确认",
  evidenceId: "evidence-1",
  conflict: false,
  updatedAt: "2026-07-30T09:00:00",
  ...overrides,
});

test("groups formal states by customer, technology, platform, and customer project", () => {
  const secondScope = formalStatus({
    id: "formal-2",
    statusKey:
      "customer-a|tech-mini-led|platform-31|project-b|function-product",
    platform: "31.5英寸6K",
    customerProject: "客户A旗舰显示器",
    evidenceId: "evidence-2",
  });
  const rows = groupFormalIntentsByScope(
    [formalStatus(), secondScope],
    {
      technology: "Mini LED",
      customerOrder: ["客户A", "客户B"],
      includeEmptyCustomers: true,
    },
  );

  assert.equal(rows.length, 3);
  assert.deepEqual(
    rows
      .filter((row) => row.customer === "客户A")
      .map((row) => row.byFunction.get("产品")?.evidenceId),
    ["evidence-1", "evidence-2"],
  );
  const emptyCustomer = rows.find((row) => row.customer === "客户B");
  assert.ok(emptyCustomer);
  assert.equal(emptyCustomer.items.length, 0);
});

test("computes dynamic evidence, current risks, and all seven deduplicated stages", () => {
  const stageStatuses = ADOPTION_STAGE_ORDER.flatMap((stage, index) => {
    const base = formalStatus({
      id: `formal-${index}`,
      statusKey: `scope-${index}|function-product`,
      customer: `客户${index}`,
      platform: `平台${index}`,
      customerProject: `项目${index}`,
      adoptionStage: stage,
      confirmedAt: `2026-07-${String(index + 10).padStart(2, "0")}T09:00:00`,
    });
    return index === 4
      ? [
          base,
          formalStatus({
            ...base,
            id: "same-scope-other-function",
            statusKey: `scope-${index}|function-purchase`,
            functionName: "采购",
          }),
        ]
      : [base];
  });
  const data = {
    formalIntents: stageStatuses,
    intents: [
      observation({ id: "pending-risk", attitude: null }),
      observation({
        id: "old-unknown",
        attitude: null,
        status: "已确认",
      }),
    ],
    evidence: [{ id: "e-1" }, { id: "e-2" }],
  };
  const metrics = computeOverviewMetrics(data);

  assert.equal(metrics.evidenceCount, 2);
  assert.equal(metrics.pendingCount, 1);
  assert.equal(metrics.riskCount, 1);
  assert.deepEqual(
    ADOPTION_STAGE_ORDER.map((stage) => metrics.stageCounts[stage]),
    [1, 1, 1, 1, 1, 1, 1],
  );
});

test("keeps unknown actions from overwriting adoption stage and validates confirm response", () => {
  const current = observation({ adoptionStage: "产品项目规划" });
  const unknownPayload = buildIntentConfirmPayload(current, "unknown");
  const confirmPayload = buildIntentConfirmPayload(current, "confirm");

  assert.equal("adoption_stage" in unknownPayload, false);
  assert.equal(confirmPayload.adoption_stage, "产品项目规划");
  assert.doesNotThrow(() =>
    assertConfirmedStage("产品项目规划", "产品项目规划"),
  );
  assert.throws(
    () => assertConfirmedStage("产品项目规划", "内部评估"),
    /确认结果采用阶段不一致/,
  );
});

test("evidence displays the selected formal version including an explicitly unknown attitude", () => {
  const selection = { evidenceId: "e", statusKey: "product" };
  const draft = { id: "draft", evidenceId: "e", attitude: 4 };
  const current = { id: "now", ...selection, attitude: null };
  const previous = { id: "previous", intentId: "product", evidenceId: "e", attitude: 5 };
  const unknownVersion = { ...previous, id: "prior-unknown", attitude: null };
  const data = { intents: [draft], formalIntents: [{ ...current, statusKey: "sales", attitude: 1 }, current],
    history: [previous, unknownVersion] };
  assert.equal(resolveEvidenceDecision(data, selection), current);
  assert.equal(resolveEvidenceDecision(data, { ...selection, historyId: previous.id }), previous);
  assert.equal(resolveEvidenceDecision(data, { ...selection, historyId: unknownVersion.id }), unknownVersion);
  assert.equal(resolveEvidenceDecision(data, { ...selection, historyId: "missing" }), undefined);
  assert.equal(resolveEvidenceDecision(data, { ...selection, statusKey: "unrelated" }), undefined);
  assert.equal(resolveEvidenceDecision({ ...data, formalIntents: [], history: [] }, { evidenceId: "e" }), draft);
});

test("keeps package scope, stable evidence keys, safe empty states, and loading shell in source contract", async () => {
  const [appSource, apiSource, loginGateSource] = await Promise.all([
    readFile(new URL("../app/intent-bao-app.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/api-client.ts", import.meta.url), "utf8"),
    readFile(new URL("../app/login-gate.tsx", import.meta.url), "utf8"),
  ]);

  assert.match(
    appSource,
    /onNavigate\("speakers",\s*record\.id\)/,
    "meeting entry must carry its package id",
  );
  assert.match(
    appSource,
    /speakers\.filter\(\(item\) => item\.meetingId === meetingId\)/,
    "speaker workbench must stay inside the selected package",
  );
  assert.match(
    appSource,
    /onNavigate\("insights",\s*meetingId\)/,
    "speaker-to-insight navigation must retain package context",
  );
  assert.match(
    appSource,
    /onEvidence\(item\.evidenceId,\s*item\.intentId,\s*item\.id\)/,
    "history evidence must carry its status key and the selected version",
  );
  assert.match(
    appSource,
    /target\.platform[\s\S]{0,120}target\.customerProject[\s\S]{0,120}target\.functionName/,
    "history labels must expose the complete planning scope",
  );
  assert.match(appSource, /customer \? customer\.slice\(-1\) : "—"/);
  assert.match(
    appSource,
    /useState<MvpDataset \| null>\(null\)/,
    "initial render must not show the mock dataset",
  );
  assert.doesNotMatch(
    appSource,
    /useState<MvpDataset>\(mockDataset\)/,
  );
  assert.doesNotMatch(
    appSource,
    /setDataset\(mockDataset\)/,
    "expired sessions and API failures must not silently expose fallback data",
  );
  assert.match(
    apiSource,
    /export const updateIntentReviewDraft[\s\S]{0,700}version: intent\.version \?\? 1,[\s\S]{0,900}platform:/,
    "the atomic review request must carry the observation optimistic-lock version with its platform draft",
  );
  assert.doesNotMatch(
    appSource,
    /saveObservationPlatformDraft\(/,
    "the UI must not split one review into a second platform write",
  );
  assert.match(
    appSource,
    /新增内容将在本条意向正式确认后生效/,
    "pending menu content must state its publication boundary",
  );
  assert.match(
    apiSource,
    /dispatchEvent\(new Event\("intent-bao:auth-expired"\)\)/,
  );
  assert.match(
    loginGateSource,
    /addEventListener\("intent-bao:auth-expired"/,
    "any protected API 401 must return the UI to the login gate",
  );
  assert.match(
    apiSource,
    /assertConfirmedStage\([\s\S]{0,140}response\.observation\.suggested_adoption_stage/,
  );
  assert.match(
    apiSource,
    /response\.formal_status\.is_current[\s\S]{0,180}response\.formal_status\.adoption_stage/,
  );
});
