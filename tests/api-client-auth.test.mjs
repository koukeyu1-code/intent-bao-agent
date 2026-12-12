import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import * as authApi from "../app/auth-api.ts";
import * as intentViewModels from "../app/intent-view-models.ts";
import { uploadProgressLabel } from "../app/workflow-guards.ts";
import { componentHarness, elements, loadModule, renderedText } from "./helpers/component-harness.mjs";

const client = await loadModule("../../app/api-client.ts", {
  "./auth-api": authApi,
  "./intent-view-models": intentViewModels,
});

async function withClientFetch(fetch, callback) {
  const originalWindow = globalThis.window;
  const originalFetch = globalThis.fetch;
  globalThis.window = {
    setTimeout, clearTimeout,
    sessionStorage: { getItem: () => "test-only-token" },
  };
  globalThis.fetch = fetch;
  try { await callback(); } finally {
    globalThis.fetch = originalFetch;
    if (originalWindow === undefined) delete globalThis.window;
    else globalThis.window = originalWindow;
  }
}

test("speaker audio uses the authenticated segment URL and rejects non-audio or empty responses", async () => {
  const controller = new AbortController();
  const responses = [
    new Response(new Uint8Array([1, 2]), { headers: { "Content-Type": "audio/wav" } }),
    Response.json({ excerpt: "text only" }), new Response(null, { headers: { "Content-Type": "audio/wav" } }),
    Response.json({ detail: "只读账号不能试听" }, { status: 403 }),
  ];
  let signal;
  await withClientFetch(async (url, init) => {
    assert.ok(url.endsWith("/speakers/s%2F1/segments/clip%2F2/audio"));
    assert.equal(init.credentials, "omit");
    assert.equal(init.cache, "no-store");
    assert.equal(init.headers.Authorization, "Bearer test-only-token");
    assert.equal(init.headers.Accept, "audio/wav");
    signal = init.signal;
    return responses.shift();
  }, async () => {
    const load = () => client.loadSpeakerSegmentAudio("s/1", "clip/2", controller.signal);
    assert.equal((await load()).size, 2);
    await assert.rejects(load, /未返回可播放的音频/);
    await assert.rejects(load, /音频片段为空/);
    await assert.rejects(load, (error) => error.status === 403 && /只读/.test(error.message));
    controller.abort();
    assert.equal(signal.aborted, true);
  });
});

test("evidence previews use authenticated requests limited to the selected evidence", async () => {
  const urls = [];
  const controller = new AbortController();
  const responses = [
    Response.json({ id: "old/1", kind: "audio" }),
    new Response("audio", { headers: { "Content-Type": "audio/wav" } }),
    new Response("image", { headers: { "Content-Type": "image/png" } }),
    new Response("not an image", { headers: { "Content-Type": "application/pdf" } }),
    new Response("", { headers: { "Content-Type": "image/png" } }),
  ];
  await withClientFetch(async (url, init) => {
    urls.push(new URL(url).pathname);
    assert.equal(init.headers.Authorization, "Bearer test-only-token");
    assert.equal(init.credentials, "omit");
    assert.equal(init.cache, "no-store");
    return responses.shift();
  }, async () => {
    assert.equal((await client.loadEvidencePreview("old/1", controller.signal)).kind, "audio");
    assert.equal((await client.loadEvidenceAudio("old/1", controller.signal)).type, "audio/wav");
    const page = () => client.loadEvidencePage("pdf", controller.signal);
    assert.equal((await page()).type, "image/png");
    await assert.rejects(page, /未返回 PDF/);
    await assert.rejects(page, /预览为空/);
    assert.deepEqual(urls.slice(0, 3), [
      "/api/evidence/old%2F1/preview", "/api/evidence/old%2F1/audio", "/api/evidence/pdf/page",
    ]);
  });
});

test("a selected historical version cannot display another meeting's media or late metadata", async () => {
  const harness = componentHarness();
  const requests = [];
  const { EvidencePreview } = await loadModule("../../app/evidence-preview.tsx", {
    react: harness.hooks, antd: { Button: "Button" }, "./speaker-clips": { SpeakerClipPlayback: "Player" },
    "./api-client": {
      ApiClientError: client.ApiClientError,
      loadEvidencePreview: (id, signal) => new Promise((resolve) => requests.push({ id, signal, resolve })),
    },
  });
  const evidence = { id: "first", meetingId: "old", quote: "所引发言", timecode: "原始时间" };
  const tree = () => harness.render(EvidencePreview, { evidence });
  const audio = (id) => ({ id, kind: "audio", package_id: "old", locator: "原始时间",
    excerpt: "所引发言", material_type: "录屏" });
  tree(); await harness.settle();
  evidence.id = "second";
  tree(); await harness.settle();
  assert.equal(requests[0].signal.aborted, true);
  requests[1].resolve(audio("second"));
  requests[0].resolve(audio("first"));
  await harness.settle();
  assert.match(renderedText(tree()), /试听录屏原音/);
  assert.ok(!elements(tree()).some((entry) => entry.type === "Player"));
  elements(tree()).find((entry) => entry.type === "Button").props.onClick();
  assert.equal(elements(tree()).find((entry) => entry.type === "Player").props.evidenceId, "second");
  evidence.meetingId = "other";
  assert.match(renderedText(tree()), /不一致/);
  assert.ok(!elements(tree()).some((entry) => entry.type === "Player"));
  evidence.id = "subtitle";
  tree(); await harness.settle();
  requests[2].resolve({ id: "subtitle", kind: "unavailable", reason: "证据仅有字幕" });
  await harness.settle();
  assert.match(renderedText(tree()), /仅有字幕/);
  assert.ok(!elements(tree()).some((entry) => entry.type === "Button"));
  harness.unmount();
});

test("closing a PDF preview cancels loading and revokes the local image", async () => {
  const harness = componentHarness();
  let request;
  const { EvidencePage } = await loadModule("../../app/evidence-preview.tsx", {
    react: harness.hooks, antd: { Image: "Image" }, "./speaker-clips": {},
    "./api-client": { loadEvidencePage: (id, signal) => new Promise((resolve) => { request = { id, signal, resolve }; }) },
  });
  const tree = () => harness.render(EvidencePage, { id: "v1", page: 2 });
  tree(); await harness.settle();
  harness.unmount();
  assert.equal(request.signal.aborted, true);
  request.resolve(new Blob(["stale"]));
  await harness.settle();
  tree(); await harness.settle();
  request.resolve(new Blob(["image"]));
  await harness.settle();
  const image = elements(tree()).find((entry) => entry.type === "Image");
  assert.match(image.props.alt, /第 2 页/);
  assert.match(image.props.src, /^blob:/);
  harness.unmount();
  await assert.rejects(fetch(image.props.src));
});

test("only a chosen playable segment opens a player and playing does not select split rows", async () => {
  const harness = componentHarness();
  const { SpeakerClips, SpeakerClipPlayback } = await loadModule("../../app/speaker-clips.tsx", {
    react: harness.hooks, antd: { Button: "Button", Checkbox: "Checkbox" }, "./api-client": {},
  });
  const selected = [];
  const props = { speakerId: "speaker", retry() {}, canPlay: true, selected: new Set(),
    onSelect: (...args) => selected.push(args), details: { segments: [
      { id: "a", start_ms: 3601000, end_ms: 3602000, transcript: "第一段", playback_available: true },
      { id: "b", start_ms: 4300, end_ms: 4500, transcript: "第二段", playback_available: true },
      { id: "c", start_ms: 5000, end_ms: 6000, transcript: "字幕", playback_available: false },
    ] } };
  const tree = () => harness.render(SpeakerClips, props);
  const playButtons = () => elements(tree()).filter((el) => el.props["aria-label"]?.startsWith("试听 "));
  const players = () => elements(tree()).filter((el) => el.type === SpeakerClipPlayback);
  assert.equal(players().length, 0);
  assert.equal(playButtons().length, 2);
  assert.match(renderedText(tree()), /01:00:01–01:00:02/);
  assert.match(renderedText(tree()), /00:00:04\.300–00:00:04\.500/);
  assert.match(renderedText(tree()), /无可用原音/);
  playButtons()[0].props.onClick();
  assert.equal(players()[0].props.segmentId, "a");
  playButtons()[0].props.onClick();
  assert.deepEqual(players().map((player) => player.props.segmentId), ["b"]);
  assert.deepEqual(selected, []);
  elements(tree()).find((el) => el.type === "Checkbox").props.onChange({ target: { checked: true } });
  assert.deepEqual(selected, [["a", true]]);
  players()[0].props.onClose();
  assert.equal(players().length, 0);
  props.canPlay = false;
  assert.match(renderedText(tree()), /仅可查看转写.*第一段.*字幕/);
  assert.equal(playButtons().length, 0);
});

test("speaker detail changes discard late metadata even when the request ignores abort", async () => {
  const harness = componentHarness();
  const requests = [];
  const { useSpeakerSegments } = await loadModule("../../app/speaker-clips.tsx", {
    react: harness.hooks, antd: {}, "./api-client": { loadSpeakerDetail: (id, signal) =>
      new Promise((resolve) => requests.push({ id, signal, resolve })) },
  });
  const read = (id, version = 1) => harness.render(() => useSpeakerSegments(id, version));
  assert.equal(read("first").details, undefined);
  await harness.settle();
  assert.equal(read("second").details, undefined);
  await harness.settle();
  assert.equal(requests[0].signal.aborted, true);
  requests[1].resolve({ segments: [{ id: "active" }] });
  requests[0].resolve({ segments: [{ id: "stale" }] });
  await harness.settle();
  assert.deepEqual(read("second").details.segments, [{ id: "active" }]);
  assert.equal(read("second", 2).details, undefined);
  await harness.settle();
  assert.equal(requests.length, 3);
  harness.unmount();
  assert.equal(requests[2].signal.aborted, true);
});

test("speaker player aborts pending audio and releases or reuses the clip on close or replay", async () => {
  const harness = componentHarness();
  const requests = [];
  const { SpeakerClipPlayback } = await loadModule("../../app/speaker-clips.tsx", {
    react: harness.hooks, antd: { Button: "Button" }, "./api-client": {
      loadSpeakerSegmentAudio: (speaker, segment, signal) => new Promise((resolve, reject) => {
        requests.push({ speaker, segment, signal, resolve, reject });
      }),
    },
  });
  const media = { src: "", currentTime: 0, plays: 0, pauses: 0, loads: 0,
    async play() { this.plays++; }, pause() { this.pauses++; }, load() { this.loads++; },
    removeAttribute(name) { delete this[name]; } };
  const props = { speakerId: "speaker", segmentId: "a", onClose: () => harness.unmount() };
  const tree = () => harness.render(SpeakerClipPlayback, props);
  const audio = () => elements(tree()).find((el) => el.type === "audio");
  const button = (name) => elements(tree()).find((el) => el.type === "Button" && renderedText(el) === name);
  audio().props.ref.current = media;
  await harness.settle();
  button("取消读取").props.onClick();
  assert.equal(requests[0].signal.aborted, true);
  requests[0].resolve(new Blob(["stale"]));
  await harness.settle();
  assert.equal(media.plays, 0);
  props.segmentId = "b";
  audio().props.ref.current = media;
  await harness.settle();
  requests[1].reject(new Error("原件暂不可用"));
  await harness.settle();
  assert.match(renderedText(tree()), /原件暂不可用/);
  button("重试试听").props.onClick(); tree();
  await harness.settle();
  requests[2].resolve(new Blob(["audio"]));
  await harness.settle();
  const url = media.src;
  assert.match(url, /^blob:/);
  assert.equal(media.plays, 1);
  media.currentTime = 3;
  audio().props.onEnded();
  button("重播").props.onClick();
  assert.equal(media.currentTime, 0);
  assert.equal(media.plays, 2);
  assert.equal(requests.length, 3);
  button("关闭试听").props.onClick();
  assert.equal(media.pauses, 1);
  assert.equal(media.loads, 1);
  assert.equal(media.src, undefined);
  await assert.rejects(fetch(url));
});

test("all parts of a dataset refresh receive the full 30-second budget", async () => {
  const budgets = new Map();
  let nextTimeout;
  await withClientFetch(async (url) => {
    const { pathname } = new URL(url);
    budgets.set(pathname, nextTimeout);
    if (pathname.endsWith("/bootstrap")) {
      return Response.json({ meetings: [], speakers: [], intents: [], evidence: [], history: [], dictionaries: {} });
    }
    return Response.json({ items: [] });
  }, async () => {
    window.setTimeout = (_callback, ms) => { nextTimeout = ms; return 0; };
    await client.loadBootstrapDataset();
  });
  assert.deepEqual(Object.fromEntries(budgets), {
    "/api/bootstrap": 30_000, "/api/formal-intent-statuses": 30_000, "/api/platform-taxonomy": 30_000,
  });
});

test("review writes preserve each bottleneck, including punctuation and an explicitly empty list", async () => {
  const payloads = [];
  await withClientFetch(async (_url, init) => {
    payloads.push(JSON.parse(init.body).bottlenecks);
    return Response.json({
      observation: { suggested_adoption_stage: "内部评估" },
      formal_status: { is_current: true, adoption_stage: "内部评估" },
    });
  }, async () => {
    for (const values of [["成本、交期", "功耗"], []]) {
      const intent = {
        id: "sample", attitude: 4, adoptionStage: "内部评估", version: 1,
        blocker: "历史说明", bottlenecks: values,
      };
      for (const action of ["confirm", "return", "unknown"]) await client.updateIntentStatus(intent, action);
      await client.updateIntentSuggestion(intent);
      await client.updateIntentReviewDraft(intent);
      assert.deepEqual(payloads.splice(0), Array(5).fill(values));
    }
    assert.deepEqual(intentViewModels.intentBottlenecks({ blocker: "旧记录、仍是同一条" }), ["旧记录、仍是同一条"]);
  });
});

test("evidence from older servers inherits its own meeting's data class", async () => {
  await withClientFetch(async (url) => {
    if (!new URL(url).pathname.endsWith("/bootstrap")) return Response.json({ items: [] });
    return Response.json({
      meetings: [{ id: "m", dataClass: "授权脱敏数据" }], speakers: [], intents: [], history: [], dictionaries: {},
      evidence: [{ id: "e", meetingId: "m" }, { id: "unlinked", meetingId: "missing" }],
    });
  }, async () => {
    const { evidence } = await client.loadBootstrapDataset();
    assert.equal(evidence[0].dataClass, "授权脱敏数据");
    assert.equal(evidence[1].dataClass, undefined);
  });
});

test("create and confirm timeouts surface a distinct unknown write outcome", async () => {
  const timeouts = [];
  await withClientFetch((_url, init) => new Promise((_resolve, reject) => {
    init.signal.addEventListener("abort", () => reject(init.signal.reason), { once: true });
  }), async () => {
    window.setTimeout = (callback, ms) => { timeouts.push(ms); queueMicrotask(callback); return 0; };
    const payload = { projectId: "p", title: "临时核对", customer: "c", date: "2026-11-20", dataClass: "模拟数据" };
    for (const write of [
      () => client.createMeetingPackage(payload, "same-key"),
      () => client.updateIntentStatus({ id: "i", version: 1, attitude: 4, adoptionStage: "内部评估" }, "confirm"),
    ]) {
      await assert.rejects(write, (error) =>
        error instanceof client.WriteOutcomeUnknownError && /结果未知，请刷新核对/.test(error.message));
    }
  });
  assert.deepEqual(timeouts, [20_000, 20_000]);
});


test("business API shares the auth base and sends Bearer without cookies", async () => {
  const [source, launcher] = await Promise.all([
    readFile(new URL("../app/api-client.ts", import.meta.url), "utf8"),
    readFile(new URL("../scripts/start-local.ps1", import.meta.url), "utf8"),
  ]);
  assert.match(source, /export const API_BASE = resolveAuthApiBase\(\)/);
  assert.doesNotMatch(source, /credentials:\s*"include"/);
  assert.equal(
    source.match(/credentials:\s*"omit"/g)?.length,
    4,
    "JSON, material upload, Excel preflight, and result export must all reject cookies",
  );
  assert.ok(
    (source.match(/bearerHeaders\(\)/g)?.length ?? 0) >= 3,
    "every business fetch path must attach the session Bearer token",
  );
  assert.match(
    source,
    /status === 401[\s\S]{0,160}clearAccessToken\(\)[\s\S]{0,160}intent-bao:auth-expired/,
  );
  assert.match(
    launcher,
    /NEXT_PUBLIC_INTENT_BAO_API_BASE = "http:\/\/127\.0\.0\.1:\$BackendPort\/api"/,
  );
  assert.doesNotMatch(launcher, /HttpOnly|SameSite|login cookie/i);
});

test("package creation uses server project, customer and function identifiers verbatim", async () => {
  await withClientFetch(async (_url, init) => {
    const body = JSON.parse(init.body);
    assert.equal(body.project_id, "project-new");
    assert.equal(body.customer_id, "buyer-42");
    assert.equal(body.attendees[0].function_id, "optical-team");
    return Response.json({id:"new-package"});
  }, async () => {
    const created = await client.createMeetingPackage({
      projectId:"project-new", customer:"buyer-42", date:"2026-11-20", dataClass:"授权脱敏数据",
      title:"试制", attendeeName:"测试参会人", attendeeFunction:"optical-team",
    }, "retry-key");
    assert.equal(created.id, "new-package");
  });
});

test("only an audio or transcript without a PDF or recording of the screen needs an exception", () => {
  for (const [files, expected] of [
    [["talk.wav"], true], [["interview.srt", "纪要.docx"], true],
    [["interview.srt", "材料.PDF"], false], [["talk.wav", "meeting.mp4"], false],
    [["纪要.docx"], false], [["材料.pdf"], false], [[], false],
  ]) {
    assert.equal(client.needsPdfException(files.map(client.materialTypeForFile)), expected, files.join(","));
  }
});

test("the original meeting stores the PDF exception and uses its version on a later confirmation", async () => {
  const requests = [];
  await withClientFetch(async (url, init) => {
    requests.push([new URL(url).pathname, init.method, JSON.parse(init.body)]);
    return Response.json({ id: "m1", version: 8 });
  }, async () => {
    const created = await client.createMeetingPackage({ projectId: "p", customer: "c", date: "2026-12-08",
      dataClass: "授权脱敏数据", title: "电话沟通", pdfExceptionReason: "  电话交流无演示文稿  " });
    await client.savePdfExceptionReason(created.id, 7, "  负责人已核实  ");
  });
  assert.equal(requests[0][2].pdf_exception_reason, "电话交流无演示文稿");
  assert.deepEqual(requests[1], ["/api/meeting-packages/m1", "PATCH", { version: 7, pdf_exception_reason: "负责人已核实" }]);
});

test("source review requires an explicit candidate and refreshes the saved draft", async () => {
  const harness = componentHarness();
  const changes = [];
  let loads = 0;
  let refreshed = 0;
  let canSelect = false;
  const { EvidenceSourceReview } = await loadModule("../../app/evidence-source-review.tsx", {
    react: harness.hooks,
    "./api-client": {
      loadEvidenceSourceReviews: async () => {
        loads++;
        return { version: 4, can_select: canSelect, items: [{ id: "review", technology_id: "tech", quote: "请寄送样机。", reason: "同句出现两次",
          candidates: [{ id: "a", material_name: "研发纪要", locator: "研发纪要 · 第 2 行" },
            { id: "b", material_name: "采购纪要", locator: "采购纪要 · 第 2 行", context: "采购经理：请寄送样机。" }],
          selected_candidate_id: changes.length ? "b" : null }] };
      },
      selectEvidenceSource: async (...args) => { changes.push(args); return { observation_id: "draft" }; },
    },
  });
  const props = { runId: "run", packageVersion: 1, dictionaries: { technologies: [], functions: [] }, onSaved: () => { refreshed++; } };
  const render = () => harness.render(EvidenceSourceReview, props);
  render();
  await harness.settle();
  const readonly = render();
  assert.match(renderedText(readonly), /请在最新批次完成后复核/);
  assert.equal(elements(readonly).find((node) => node.props["aria-label"]?.startsWith("选择")).props.disabled, true);
  canSelect = true;
  props.packageVersion++;
  render();
  await harness.settle();
  let tree = elements(render());
  const save = (nodes) => nodes.find((node) => node.props.children === "确认来源并生成草稿");
  assert.equal(save(tree).props.disabled, true);
  tree.find((node) => node.props["aria-label"]?.startsWith("选择")).props.onChange({ target: { value: "b" } });
  tree = elements(render());
  assert.equal(save(tree).props.disabled, false);
  await save(tree).props.onClick();
  await harness.settle();
  render();
  await harness.settle();
  assert.match(renderedText(render()), /已选来源：采购纪要/);
  assert.deepEqual(changes, [["run", "review", "b", 4]]);
  assert.equal(loads, 3);
  assert.equal(refreshed, 1);
});

test("large uploads report transmitted bytes until the server responds, with no elapsed-time cutoff", async () => {
  const original = globalThis.XMLHttpRequest;
  const progress = [], headers = {};
  const requests = [];
  try {
    globalThis.XMLHttpRequest = class {
      upload = {};
      open(method, url) { assert.equal(method, "POST"); assert.match(url, /\/meeting-packages\/id\/files$/); }
      setRequestHeader(key, value) { headers[key] = value; }
      send(body) { assert.equal(body.get("file").name, "test.mp4"); requests.push(this); }
    };
    await withClientFetch(() => { throw new Error("不应使用 fetch"); }, async () => {
      window.location = new URL("http://127.0.0.1:3000/");
      window.setTimeout = () => { throw new Error("正在进行的大文件传输不应设置总时长上限"); };
      const uploading = client.uploadMeetingMaterial("id", new File(["sample"], "test.mp4"), (p) => progress.push(p));
      const [xhr] = requests;
      assert.equal(xhr.withCredentials, false);
      assert.equal(headers.Authorization, "Bearer test-only-token");
      assert.ok(!xhr.timeout);
      for (const loaded of [1, 45, 99.9]) xhr.upload.onprogress({loaded, total:100, lengthComputable:true});
      assert.deepEqual(progress, [1, 45, 99]);
      xhr.upload.onload();
      assert.equal(uploadProgressLabel(progress.at(-1)), "等待服务端确认");
      Object.assign(xhr, {status:201, responseText:'{"id":"file-id"}'});
      xhr.onload();
      assert.deepEqual(await uploading, {id:"file-id"});
    });
  } finally {
    if (original === undefined) delete globalThis.XMLHttpRequest;
    else globalThis.XMLHttpRequest = original;
  }
});

test("a successful HTTP response without an upload receipt is an unknown outcome", async () => {
  await withClientFetch(async () => new Response("<html>proxy</html>", { status: 200 }), async () => {
    const progress = [];
    await assert.rejects(
      client.uploadMeetingMaterial("id", new File(["sample"], "test.txt"), (p) => progress.push(p)),
      client.WriteOutcomeUnknownError,
    );
    assert.deepEqual(progress, []);
  });
});

test("same-origin upload omits cookies and shows indeterminate progress until the response", async () => {
  const original = globalThis.XMLHttpRequest;
  let respond;
  const progress = [];
  try {
    globalThis.XMLHttpRequest = class { constructor() { throw new Error("不得发送同源 cookie"); } };
    await withClientFetch((_url, init) => {
      assert.equal(init.credentials, "omit");
      return new Promise((resolve) => { respond = resolve; });
    }, async () => {
      window.location = new URL(client.API_BASE);
      const upload = client.uploadMeetingMaterial("p", new File(["txt"], "测试.txt"), (value) => progress.push(value));
      assert.equal(uploadProgressLabel(progress.at(-1)), "上传中");
      respond(Response.json({id:"file"}, {status:201}));
      assert.deepEqual(await upload, {id:"file"});
      assert.deepEqual(progress, [100]);
    });
  } finally {
    if (original === undefined) delete globalThis.XMLHttpRequest;
    else globalThis.XMLHttpRequest = original;
  }
});

test("intent review fields and platform path use one atomic API request", async () => {
  const [clientSource, appSource] = await Promise.all([
    readFile(new URL("../app/api-client.ts", import.meta.url), "utf8"),
    readFile(new URL("../app/intent-bao-app.tsx", import.meta.url), "utf8"),
  ]);

  assert.match(
    clientSource,
    /export const updateIntentReviewDraft[\s\S]*\/review-draft/,
  );
  assert.match(
    appSource,
    /await updateIntentReviewDraft\(editing, preparedPlatformDraft\)/,
  );
  assert.doesNotMatch(appSource, /saveObservationPlatformDraft\(/);
});

test("review-draft writes preserve highlight specifications when adding, editing, and clearing before reload", async () => {
  const intent = { id: "observation-test", version: 1, attitude: 4, adoptionStage: "内部评估", supportReason: "原文支持", blocker: "暂无明确卡点" };
  let saved = { ...intent };
  const requests = [];
  await withClientFetch(async (url, init) => {
    const path = new URL(url).pathname;
    if (path.endsWith("/review-draft")) {
      const body = JSON.parse(init.body);
      requests.push(body);
      saved = { ...saved, highlightSpec: body.highlight_spec ?? "", version: saved.version + 1 };
      return Response.json({ observation: { version: saved.version }, platform_draft: null, message: "已保存" });
    }
    if (path.endsWith("/bootstrap")) return Response.json({ meetings: [], speakers: [], intents: [saved], evidence: [], history: [], dictionaries: {} });
    if (path.endsWith("/formal-intent-statuses")) return Response.json({ items: [], total: 0 });
    if (path.endsWith("/platform-taxonomy")) return Response.json({ technologies: [] });
    throw new Error(`Unexpected request: ${path}`);
  }, async () => {
    for (const highlightSpec of ["180Hz低拖影", "240Hz低拖影", ""]) {
      await client.updateIntentReviewDraft({ ...saved, highlightSpec });
      const reloaded = await client.loadBootstrapDataset();
      assert.equal(reloaded.intents[0].highlightSpec, highlightSpec);
    }
  });
  assert.deepEqual(requests.map((body) => body.highlight_spec), ["180Hz低拖影", "240Hz低拖影", null]);
  assert.deepEqual(requests.map((body) => body.version), [1, 2, 3]);
});

test("key clearing sends only an atomic DELETE without model, ASR, or secret form fields", async () => {
  let captured;
  await withClientFetch(async (url, init) => {
    captured = { url, init };
    return Response.json({ provider: "ollama", base_url: "http://127.0.0.1:11434", model_name: "saved-model", asr: { provider: "llamacpp", base_url: "http://127.0.0.1:8099", model_name: "saved-asr" }, api_key_configured: false });
  }, async () => {
    const next = await client.clearModelApiKey();
    assert.equal(next.modelName, "saved-model");
    assert.equal(next.asrModelName, "saved-asr");
    assert.equal(next.apiKeyConfigured, false);
  });
  assert.match(captured.url, /\/model-settings\/api-key$/);
  assert.equal(captured.init.method, "DELETE");
  assert.equal(captured.init.body, undefined);
});

test("clear-key interaction preserves invalid unsaved model and ASR drafts without saving or validating them", async () => {
  for (const draftProvider of ["ollama", "mock"]) {
    const harness = componentHarness();
    let values = {};
    let validations = 0;
    let allowValidation = false;
    let saves = 0;
    let clears = 0;
    const notices = [];
    const form = {
      setFieldsValue: (next) => { values = { ...values, ...next }; },
      getFieldValue: (name) => values[name],
      getFieldsValue: () => values,
      validateFields: async () => {
        validations += 1;
        if (!allowValidation) throw new Error("草稿未完成");
        return values;
      },
    };
    const placeholder = () => null;
    const Form = Object.assign(() => null, { Item: placeholder, useForm: () => [form], useWatch: (name) => values[name] });
    const Input = Object.assign(() => null, { Password: placeholder });
    const Descriptions = Object.assign(() => null, { Item: placeholder });
    const Popconfirm = () => null;
    const antd = new Proxy({ Form, Input, Descriptions, Popconfirm, Typography: { Paragraph: placeholder, Title: placeholder }, message: { success: (value) => notices.push(value), error: (value) => notices.push(value) } }, { get: (target, name) => target[name] ?? placeholder });
    const saved = { provider: "openai-compatible", baseUrl: "http://127.0.0.1:1234", modelName: "saved-model", asrProvider: "mock", asrBaseUrl: "", asrModelName: "", apiKeyConfigured: true, connectionStatus: "unknown" };
    const { default: ModelSettingsPage } = await loadModule("../../app/model-settings-page.tsx", {
      react: harness.hooks,
      antd,
      "@ant-design/icons": new Proxy({}, { get: () => placeholder }),
      "./api-client": {
        loadEnvironmentCheck: async () => undefined,
        loadModelSettings: async () => saved,
        clearModelApiKey: async () => { clears += 1; return { ...saved, apiKeyConfigured: false }; },
        saveModelSettings: async () => { saves += 1; throw new Error("不应保存草稿"); },
        testModelConnection: async (input) => ({ ...input, ok: true, models: [], message: "测试连接成功", checkedAt: "2026-09-09T00:00:00Z" }),
      },
    });
    harness.render(ModelSettingsPage);
    await harness.settle();
    values = { provider: draftProvider, baseUrl: "unfinished-address", modelName: "", asrProvider: "llamacpp", asrBaseUrl: "unfinished-asr", asrModelName: "draft-asr", apiKey: "draft-key-only" };
    const draft = { ...values };
    const assertSavedCard = (tree, status = "尚未检测") => {
      const card = elements(tree).find((item) => item.props.className === "content-card model-status-card");
      const field = (label) => renderedText(elements(card).find((item) => item.props.label === label));
      assert.equal(field("当前模型"), saved.modelName);
      assert.equal(field("服务地址"), saved.baseUrl);
      assert.equal(field("ASR 服务"), "模拟转写（不调用外部服务）");
      assert.equal(field("连接状态"), status);
      assert.match(renderedText(elements(card).find((item) => item.props.className === "model-status-card__head")), /LM Studio/);
    };
    const beforeClear = harness.render(ModelSettingsPage);
    assertSavedCard(beforeClear);
    const clear = elements(beforeClear).find((item) => item.type === Popconfirm);
    assert.equal(clear.props.disabled, false, "a draft provider change must not disable clearing a saved key");
    clear.props.onConfirm();
    await harness.settle();
    assert.equal(clears, 1);
    assert.equal(saves, 0);
    assert.equal(validations, 0);
    assert.deepEqual(values, draft, "draft values must stay on the form");
    const afterClear = harness.render(ModelSettingsPage);
    assertSavedCard(afterClear);
    const after = elements(afterClear).find((item) => item.type === Popconfirm);
    assert.equal(after.props.disabled, true, "the returned saved-key state must update immediately");
    assert.deepEqual(notices, ["已清除服务端保存的 API Key"]);

    // Testing a draft connection must also leave the active configuration alone.
    allowValidation = true;
    values = { ...values, baseUrl: "http://127.0.0.1:19999", modelName: "draft-model" };
    const testConnection = (tree) => elements(tree).find((item) => typeof item.props.onClick === "function" && renderedText(item) === "测试连接");
    testConnection(harness.render(ModelSettingsPage)).props.onClick();
    await harness.settle();
    const afterDraftTest = harness.render(ModelSettingsPage);
    assertSavedCard(afterDraftTest);
    assert.match(renderedText(afterDraftTest), /表单配置测试：测试连接成功/);

    values = { ...saved, apiKey: "" };
    testConnection(harness.render(ModelSettingsPage)).props.onClick();
    await harness.settle();
    assertSavedCard(harness.render(ModelSettingsPage), "已连接");
  }
});

test("evaluation can select one analysis run while omitted selection stays server-resolved", async () => {
  const requests = [];
  await withClientFetch(async (_url, init) => {
    requests.push(JSON.parse(init.body));
    return Response.json({ evaluation: {}, message: "评测完成" });
  }, async () => {
    await client.runEvaluation("package-test", [{ quote: "原文" }], "run-test");
    await client.runEvaluation("package-test", [{ quote: "原文" }]);
  });
  assert.equal(requests[0].analysis_run_id, "run-test");
  assert.equal(Object.hasOwn(requests[1], "analysis_run_id"), false);
});

test("task polling normalizes the real snake-case server response, preserving current run and failure details", async () => {
  await withClientFetch(async () => Response.json({ total: 1, items: [{
    id: "task-1", package_id: "package-1", analysis_run_id: "run-new",
    analysis_run_created_at: "2026-09-10T00:00:00Z", analysis_run_status: "处理失败",
    created_at: "2026-09-10T00:00:00Z", stage: "意向抽取", stage_order: 6,
    status: "处理失败", progress: 40, attempt_count: 2,
    started_at: "2026-09-10T00:01:00Z", finished_at: "2026-09-10T00:10:00Z",
    updated_at: "2026-09-10T00:10:00Z", error_message: "模型请求超时", version: 3,
    result: { batch: 1, batches: 5, completed_batches: 0 },
  }] }), async () => {
    const { items } = await client.loadPackageTasks("package-1");
    assert.equal(items[0].analysisRunId, "run-new");
    assert.equal(items[0].analysisRunCreatedAt, "2026-09-10T00:00:00Z");
    assert.equal(items[0].stageOrder, 6);
    assert.equal(items[0].attemptCount, 2);
    assert.equal(items[0].errorMessage, "模型请求超时");
    assert.equal(items[0].finishedAt, "2026-09-10T00:10:00Z");
    assert.equal(items[0].result.batches, 5);
  });
});

test("polling scopes requests to a run or the latest batch, history remains available", async () => {
  const urls = [];
  await withClientFetch(async (url) => {
    urls.push(String(url));
    return Response.json({ total: 0, items: [] });
  }, async () => {
    await client.loadPackageTasks("test", { latest: true });
    await client.loadPackageTasks("test", { runId: "a&b" });
    await client.loadPackageTasks("test");
  });
  assert.match(urls[0], /\/test\/tasks\?latest_only=true$/);
  assert.match(urls[1], /\/test\/tasks\?analysis_run_id=a%26b$/);
  assert.match(urls[2], /\/test\/tasks$/);
});
