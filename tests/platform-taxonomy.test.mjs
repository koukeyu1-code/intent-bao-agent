import assert from "node:assert/strict";
import test from "node:test";

import * as platformTaxonomy from "../app/platform-taxonomy.ts";
import { componentHarness, elements, loadModule } from "./helpers/component-harness.mjs";

const {
  getActivePlatformLeaves,
  getPlatformCascadeModel,
  matchesPlatformSelection,
  normalizePlatformSelection,
} = platformTaxonomy;

const taxonomy = {
  revision: 7,
  technologies: [
    {
      id: "tech-triple-mode",
      name: "三模",
      levels: [
        {
          id: "menu-size",
          level: 2,
          name: "尺寸",
          values: [
            { id: "size-27", name: "27", sortOrder: 1 },
            { id: "size-315", name: "31.5", sortOrder: 2 },
            { id: "size-34-pending", name: "34", status: "pending" },
          ],
        },
        {
          id: "menu-resolution",
          level: 3,
          name: "分辨率",
          values: [
            { id: "resolution-qhd", name: "QHD", sortOrder: 1 },
            { id: "resolution-uhd", name: "UHD", sortOrder: 2 },
          ],
        },
      ],
    },
    {
      id: "tech-inactive",
      name: "停用技术",
      status: "inactive",
      levels: [],
    },
  ],
};

test("三模按两个独立集合生成 4 个具体平台，而不是按 Excel 行配对", () => {
  const leaves = getActivePlatformLeaves(taxonomy.technologies[0]);
  assert.equal(leaves.length, 4);
  assert.deepEqual(
    leaves.map((leaf) => leaf.displayName),
    ["27 QHD", "27 UHD", "31.5 QHD", "31.5 UHD"],
  );
});

test("技术、二级、三级选项按层级联动且使用动态菜单名称", () => {
  const model = getPlatformCascadeModel(taxonomy, {
    technologyId: "tech-triple-mode",
    level2ValueId: "size-27",
  });
  assert.equal(model.level2.name, "尺寸");
  assert.equal(model.level3.name, "分辨率");
  assert.deepEqual(model.level2Options.map((item) => item.label), ["27", "31.5"]);
  assert.deepEqual(model.level3Options.map((item) => item.label), ["QHD", "UHD"]);
  assert.equal(model.matchingLeaves.length, 2);
  assert.equal(model.isExactLeaf, false);
});

test("只选二级聚合全部三级，选择三级后精确命中一个叶子", () => {
  const aggregate = getPlatformCascadeModel(taxonomy, {
    technologyId: "tech-triple-mode",
    level2ValueId: "size-315",
  });
  assert.deepEqual(
    aggregate.matchingLeaves.map((leaf) => leaf.displayName),
    ["31.5 QHD", "31.5 UHD"],
  );

  const exact = getPlatformCascadeModel(taxonomy, {
    technologyId: "tech-triple-mode",
    level2ValueId: "size-315",
    level3ValueId: "resolution-uhd",
  });
  assert.equal(exact.isExactLeaf, true);
  assert.deepEqual(exact.matchingLeaves.map((leaf) => leaf.displayName), ["31.5 UHD"]);
});

test("技术变化或非法子选项会清理失效的下级选择", () => {
  assert.deepEqual(
    normalizePlatformSelection(taxonomy, {
      technologyId: "tech-triple-mode",
      level2ValueId: "missing",
      level3ValueId: "resolution-uhd",
    }),
    { technologyId: "tech-triple-mode" },
  );
  assert.deepEqual(
    normalizePlatformSelection(taxonomy, {
      technologyId: "tech-inactive",
      level2ValueId: "size-27",
    }),
    {},
  );
});

test("同一匹配函数可供技术与竞争视角复用，竞品可强制要求具体平台映射", () => {
  const selection = {
    technologyId: "tech-triple-mode",
    level2ValueId: "size-27",
  };
  const mapped = {
    technologyId: "tech-triple-mode",
    level2ValueId: "size-27",
    level3ValueId: "resolution-qhd",
    platformLeafId: "tech-triple-mode:size-27:resolution-qhd",
  };
  const unmappedCompetitor = {
    technologyId: "tech-triple-mode",
    level2ValueId: "size-27",
  };

  assert.equal(matchesPlatformSelection(mapped, taxonomy, selection), true);
  assert.equal(
    matchesPlatformSelection(mapped, taxonomy, selection, {
      requireConcretePlatform: true,
    }),
    true,
  );
  assert.equal(
    matchesPlatformSelection(unmappedCompetitor, taxonomy, selection, {
      requireConcretePlatform: true,
    }),
    false,
  );
});

const chosen = {
  technologyId: "tech-triple-mode",
  level2ValueId: "size-27",
  level3ValueId: "resolution-qhd",
};
const leaf = { ...chosen, id: "platform", displayName: "27 QHD" };

test("显式叶子列表为空或全部失效时，级联不会还原已撤销的组合", () => {
  for (const leaves of [[], null, [{ ...leaf, status: "inactive" }], [{ ...leaf, status: "pending" }]]) {
    const technology = { ...taxonomy.technologies[0], leaves };
    const current = { technologies: [technology] };
    assert.deepEqual(getActivePlatformLeaves(technology), []);
    const model = getPlatformCascadeModel(current, chosen);
    assert.deepEqual(model.selection, { technologyId: technology.id });
    assert.deepEqual(model.level2Options, []);
    assert.deepEqual(model.level3Options, []);
    assert.equal(model.isExactLeaf, false);
    assert.equal(matchesPlatformSelection({ ...chosen, platformLeafId: leaf.id }, current, chosen,
      { requireConcretePlatform: true }), false);
  }
});

test("稀疏菜单仅保留有效叶子及父值；已选三级仍可直接切换至同级其他选项", () => {
  const technology = structuredClone(taxonomy.technologies[0]);
  technology.levels[1].values.push({ id: "old", name: "旧规格", status: "inactive" });
  technology.leaves = [
    leaf,
    { ...leaf, id: "platform-u", displayName: "27 UHD", level3ValueId: "resolution-uhd" },
    { ...leaf, id: "pending-parent", level2ValueId: "size-34-pending" },
    { ...leaf, id: "stale-child", level3ValueId: "old" },
    { ...leaf, id: "missing-parent", level2ValueId: "missing" },
  ];
  assert.deepEqual(getActivePlatformLeaves(technology).map((item) => item.id), ["platform", "platform-u"]);
  const model = getPlatformCascadeModel({ technologies: [technology] }, chosen);
  assert.deepEqual(model.level2Options.map((item) => item.value), ["size-27"]);
  assert.deepEqual(model.level3Options.map((item) => item.value), ["resolution-qhd", "resolution-uhd"]);
  assert.deepEqual(model.matchingLeaves.map((item) => item.id), ["platform"]);
  assert.equal(model.isExactLeaf, true);
  for (const status of ["inactive", "pending"]) {
    assert.deepEqual(getActivePlatformLeaves({ ...technology, status }), []);
  }
});

test("已无可用组合时筛选器禁用选项，编辑器仍可在有效二级下新增三级内容", async () => {
  const harness = componentHarness();
  const { PlatformCascadeSelect } = await loadModule("../../app/platform-cascade-select.tsx", {
    react: { ...harness.hooks, useId: () => "cascade" },
    antd: { Space: "space", Button: "button", Select: "select" },
    "./platform-taxonomy": platformTaxonomy,
  });
  const technology = { ...taxonomy.technologies[0], leaves: [] };
  const props = { taxonomy: { technologies: [technology] }, value: chosen, onChange() {} };
  const fields = (tree) => elements(tree)
    .filter((element) => typeof element.type === "function")
    .flatMap((field) => elements(field.type(field.props)));
  const field = (nodes, type, label) =>
    nodes.find((node) => node.type === type && node.props["aria-label"] === label).props;

  const filters = fields(harness.render(PlatformCascadeSelect, props));
  assert.equal(field(filters, "select", "尺寸").disabled, true);
  assert.equal(field(filters, "select", "分辨率").disabled, true);
  let request;
  const editor = fields(harness.render(PlatformCascadeSelect, {
    ...props, onRequestNewContent: (next) => { request = next; },
  }));
  assert.deepEqual(field(editor, "select", "尺寸").options.map((item) => item.value), ["size-27", "size-315"]);
  assert.deepEqual(field(editor, "select", "分辨率").options, []);
  assert.equal(field(editor, "select", "分辨率").value, undefined);
  assert.equal(field(editor, "select", "分辨率").disabled, true);
  const add = field(editor, "button", "新增分辨率内容");
  assert.equal(add.disabled, false);
  add.onClick();
  assert.equal(request.parentLevel2ValueId, "size-27");
  assert.equal(request.menu.level, 3);
});
