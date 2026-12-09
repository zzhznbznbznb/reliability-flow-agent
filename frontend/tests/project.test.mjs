import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  buildProjectPayload,
  buildTargetsFromProject,
  emptyProject,
  lambdaUnitFor,
  validateProject,
} from "../src/project.js";

const validProject = {
  name: "装备保障项目",
  description: "验证项目参数进入正式仿真配置",
  reliability_target: "0.9",
  readiness_target: "0.85",
  simulation_unit: "day",
  missile_count: "10",
};

test("empty project reports every missing field", () => {
  const result = validateProject(emptyProject());
  assert.equal(result.valid, false);
  assert.deepEqual(result.missing, [
    "项目名称",
    "项目描述",
    "目标值（使用可用度或战备完好率至少一个）",
    "导弹总数量",
  ]);
});

test("project validation does not require a separate simulation total time", () => {
  const result = validateProject(validProject);
  assert.equal(result.valid, true);
});

test("one evaluation target is sufficient", () => {
  const withReliabilityOnly = validateProject({
    ...validProject,
    readiness_target: "",
  });
  assert.equal(withReliabilityOnly.valid, true);
  assert.equal(withReliabilityOnly.values.readiness_target, null);

  const withReadinessOnly = validateProject({
    ...validProject,
    reliability_target: "",
  });
  assert.equal(withReadinessOnly.valid, true);
  assert.equal(withReadinessOnly.values.reliability_target, null);
});

test("zero evaluation target counts as filled", () => {
  const result = validateProject({
    ...validProject,
    reliability_target: "0",
    readiness_target: "",
  });
  assert.equal(result.valid, true);
  assert.equal(result.values.reliability_target, 0);
  assert.equal(result.values.readiness_target, null);
});

test("complete project converts numeric fields", () => {
  const result = validateProject(validProject);
  assert.equal(result.valid, true);
  assert.deepEqual(result.values, {
    name: "装备保障项目",
    description: "验证项目参数进入正式仿真配置",
    reliability_target: 0.9,
    readiness_target: 0.85,
    simulation_unit: "day",
    missile_count: 10,
  });
});

test("targets must be inside [0,1]", () => {
  for (const value of ["-0.1", "1.1", "abc"]) {
    const result = validateProject({
      ...validProject,
      reliability_target: value,
    });
    assert.equal(result.valid, false);
    assert.match(result.fieldErrors.reliability_target, /0 到 1|数值/);
  }
});

test("missile count must be a positive integer", () => {
  for (const value of ["", "0", "1.5", "-2", "abc"]) {
    const result = validateProject({ ...validProject, missile_count: value });
    assert.equal(result.valid, false);
    assert.match(result.fieldErrors.missile_count, /正整数/);
  }
});

test("simulation unit must be one of the supported values", () => {
  const result = validateProject({
    ...validProject,
    simulation_unit: "week",
  });
  assert.equal(result.valid, false);
  assert.match(result.fieldErrors.simulation_unit, /小时/);
});

test("project payload and targets are derived from the same values", () => {
  const payload = buildProjectPayload(validProject);
  assert.equal(payload.missile_count, 10);
  assert.equal(payload.simulation_unit, "day");
  assert.deepEqual(buildTargetsFromProject(validProject), {
    readiness_min: 0.9,
    end_availability_min: 0.85,
  });
});

test("lambda units follow the simulation unit", () => {
  assert.equal(lambdaUnitFor("hour"), "per_hour");
  assert.equal(lambdaUnitFor("day"), "per_day");
  assert.equal(lambdaUnitFor("month"), "per_month");
  assert.equal(lambdaUnitFor("year"), "per_year");
});

const agentPanelSource = readFileSync(
  new URL("../src/components/AgentPanel.jsx", import.meta.url),
  "utf8",
);

test("agent template fills the structured equipment-support requirement", () => {
  assert.match(agentPanelSource, /请根据以下结构化需求建模业务流程/);
  assert.match(agentPanelSource, /1\. 流程块：/);
  assert.match(agentPanelSource, /2\. 流程关系：/);
  assert.match(agentPanelSource, /3\. 建模约束：/);
  assert.match(agentPanelSource, /开始 → 贮存 → 运输 → 装舰 → 值班 → 结束/);
  assert.match(
    agentPanelSource,
    /仅贮存和值班采用嵌套子流程，运输和装舰采用普通任务节点/,
  );
  assert.doesNotMatch(agentPanelSource, /请用日常语言描述你希望建立的业务流程/);
});

test("project validation action performs a static check before a trial run", () => {
  const projectPanelSource = readFileSync(
    new URL("../src/components/ProjectPanel.jsx", import.meta.url),
    "utf8",
  );
  assert.match(projectPanelSource, /校验并试运行/);
  assert.match(projectPanelSource, /onValidateAndRun/);
  assert.match(projectPanelSource, /先检查流程结构和仿真数据/);
  assert.match(projectPanelSource, /validating \|\| busy \|\| simulationRunning/);
  assert.match(appSource, /const validateAndRunSimulation = useCallback/);
  assert.match(appSource, /await validateNow\(\)/);
  assert.match(appSource, /await startSimulation\(\{ validation \}\)/);
  assert.match(appSource, /configuredProcessDuration/);
  assert.match(appSource, /子流程总时长/);
});

test("agent and project panels expose accessible collapse controls", () => {
  const projectPanelSource = readFileSync(
    new URL("../src/components/ProjectPanel.jsx", import.meta.url),
    "utf8",
  );
  assert.match(agentPanelSource, /折叠 Agent 对话/);
  assert.match(agentPanelSource, /aria-expanded=\{!collapsed\}/);
  assert.match(projectPanelSource, /折叠项目基本信息与仿真目标/);
  assert.match(projectPanelSource, /aria-expanded=\{!collapsed\}/);
  assert.match(appSource, /agentPanelCollapsed/);
  assert.match(appSource, /agent-collapsed/);
});

test("using the template replaces the input and never sends automatically", () => {
  assert.match(agentPanelSource, /setInput\(FLOW_REQUIREMENT_TEMPLATE\)/);
  assert.doesNotMatch(agentPanelSource, /window\.confirm\(/);
  const start = agentPanelSource.indexOf("const insertTemplate =");
  const end = agentPanelSource.indexOf("\n  };", start);
  assert.ok(start > 0 && end > start);
  const insertTemplateBody = agentPanelSource.slice(start, end);
  assert.doesNotMatch(insertTemplateBody, /onSend|submit\(/);
  assert.match(insertTemplateBody, /window\.requestAnimationFrame/);
});

const simulationPanelSource = readFileSync(
  new URL("../src/components/SimulationPanel.jsx", import.meta.url),
  "utf8",
);

test("simulation panel configures candidate sample size and seed", () => {
  assert.match(simulationPanelSource, /id="sim-samples-per-candidate"/);
  assert.match(simulationPanelSource, /id="sim-seed"/);
  for (const removedId of [
    "sim-start",
    "sim-policy",
    "sim-sampling",
    "sim-reliability-step",
    "sim-reliability-step-unit",
  ]) {
    assert.equal(
      simulationPanelSource.includes(`id="${removedId}"`),
      false,
      removedId,
    );
  }
  assert.equal(
    simulationPanelSource.includes("新配置默认步长"),
    false,
  );
});


test("simulation panel exposes runtime semantic version differences", () => {
  assert.match(simulationPanelSource, /runtime_semantic_version/);
  assert.match(simulationPanelSource, /不可直接横向比较/);
  assert.match(simulationPanelSource, /不可与当前/);
});


test("simulation panel simplifies time plan and optimization summary", () => {
  assert.doesNotMatch(simulationPanelSource, /基础估算时间/);
  assert.doesNotMatch(simulationPanelSource, /安全系数/);
  assert.doesNotMatch(simulationPanelSource, /循环区域/);
  assert.doesNotMatch(simulationPanelSource, /单次通过时间/);
  assert.doesNotMatch(simulationPanelSource, /<ExperimentHistory/);
  assert.match(simulationPanelSource, /优化后使用可用度/);
  assert.match(simulationPanelSource, /优化后战备完好率/);
  assert.doesNotMatch(simulationPanelSource, /平均使用可用度/);
  assert.doesNotMatch(simulationPanelSource, /平均战备完好率/);
  assert.doesNotMatch(simulationPanelSource, /基于已完成 .*轮优化结果的平均值/);
  assert.doesNotMatch(simulationPanelSource, /候选参数组的样本均值已达到目标/);
  assert.doesNotMatch(simulationPanelSource, /战备完好率统计时刻/);
  assert.doesNotMatch(simulationPanelSource, /每轮一次仿真 · 仿真单位/);
  assert.match(simulationPanelSource, /最优值/);
  assert.match(simulationPanelSource, /轮平均值/);
});


const appSource = readFileSync(
  new URL("../src/App.jsx", import.meta.url),
  "utf8",
);

const inspectorSource = readFileSync(
  new URL("../src/components/Inspector.jsx", import.meta.url),
  "utf8",
);

test("app keeps layered process and reliability save wiring", () => {
  assert.match(appSource, /persistProcessSpec/);
  assert.match(appSource, /saveCurrentVersion/);
  assert.match(appSource, /reliabilityDraft/);
  assert.match(appSource, /reliabilityDraftDirty/);
  assert.match(appSource, /preserveReliabilityDraft/);
  assert.match(appSource, /onSave=\{saveCurrentVersion\}/);
});

test("simulation panel blocks runs while reliability draft is unsaved", () => {
  assert.match(simulationPanelSource, /reliabilityDraftDirty/);
  assert.match(simulationPanelSource, /可靠性参数草稿尚未保存/);
});


test("process proposal requires full requirement coverage before apply", () => {
  assert.match(appSource, /proposalCoverage/);
  assert.match(appSource, /proposalCoverage\.covered === false/);
  assert.match(agentPanelSource, /isCoverageComplete/);
  assert.match(agentPanelSource, /canApplyProposal/);
  assert.match(agentPanelSource, /disabled=\{!canApply\}/);
});

test("reliability save re-reads the exact process version binding", () => {
  assert.match(appSource, /reliabilityLoadSeqRef/);
  assert.match(appSource, /api\.getReliability\(\s*effectiveProcessId,\s*effectiveVersion/);
  assert.match(appSource, /binding\.status === "bound"/);
  assert.match(appSource, /未返回有效绑定/);
});


test("inspector reliability edits sync to draft and can be flushed before save", () => {
  assert.match(inspectorSource, /reliabilityInteractedRef/);
  assert.match(inspectorSource, /onChangeCapture/);
  assert.match(inspectorSource, /syncReliabilityDraft/);
  assert.match(inspectorSource, /flushReliability/);
  assert.match(inspectorSource, /reliabilityFlushRef/);
  assert.match(inspectorSource, /applyReliabilityEdit/);
  assert.match(appSource, /reliabilityDraftRef/);
  assert.match(appSource, /flushReliabilityEditor/);
  assert.match(appSource, /Boolean\(editor\.changed\)/);
});
