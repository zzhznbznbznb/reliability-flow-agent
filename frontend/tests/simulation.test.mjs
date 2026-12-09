import assert from "node:assert/strict";
import test from "node:test";
import { optimizationStageParameters } from "../src/simulation.js";
import { configuredProcessDuration } from "../src/timeSemantics.js";
import { buildSimulationReplay } from "../src/simulationReplay.js";

test("simulation replay aggregates node in and out counts by event time", () => {
  const replay = buildSimulationReplay({
    random_seed: 7,
    simulation_start: 0,
    simulation_end: 4,
    events: [
      { seq: 0, time: 0, event_type: "node_entered", node_id: "block" },
      { seq: 1, time: 2, event_type: "node_completed", node_id: "block" },
      { seq: 2, time: 2, event_type: "node_entered", node_id: "next" },
      { seq: 3, time: 2, event_type: "subprocess_entered", node_id: "stage" },
      { seq: 4, time: 3, event_type: "node_completed", node_id: "stage" },
    ],
  });
  assert.equal(replay.randomSeed, 7);
  assert.deepEqual(replay.frames.at(-1).counts.block, { in: 1, out: 1 });
  assert.deepEqual(replay.frames.find((frame) => frame.time === 2).counts.next, { in: 1, out: 0 });
  assert.equal(replay.frames.at(-1).finalSnapshot, true);
  assert.deepEqual(replay.frames.at(-1).counts.next, { in: 1, out: 1 });
  assert.deepEqual(replay.frames.find((frame) => frame.time === 2).counts.block, { in: 1, out: 1 });
  assert.deepEqual(replay.frames.at(-1).counts.stage, { in: 1, out: 1 });
});

test("simulation replay counts open node visits as exits at the horizon", () => {
  const replay = buildSimulationReplay({
    random_seed: 3,
    simulation_start: 0,
    simulation_end: 2,
    events: [
      { seq: 0, time: 0, event_type: "node_entered", entity_id: "a", node_id: "task" },
      { seq: 1, time: 0, event_type: "node_entered", entity_id: "b", node_id: "task" },
      { seq: 2, time: 1, event_type: "node_completed", entity_id: "a", node_id: "task" },
      { seq: 3, time: 1, event_type: "node_entered", entity_id: "a", node_id: "next" },
    ],
  });
  assert.deepEqual(replay.frames[0].counts, { task: { in: 2, out: 0 } });
  assert.deepEqual(replay.frames.at(-1).counts, {
    task: { in: 2, out: 2 },
    next: { in: 1, out: 1 },
  });
});

test("simulation duration follows configured process block totals", () => {
  const spec = {
    start_node_id: "start",
    end_node_ids: ["end"],
    nodes: [
      { id: "start", type: "start", name: "开始" },
      {
        id: "storage",
        type: "subprocess",
        name: "贮存阶段",
        subflow: {
          start_node_id: "s-start",
          end_node_ids: ["s-end"],
          total_duration: 30,
          nodes: [
            { id: "s-start", type: "start", name: "开始" },
            { id: "s-end", type: "end", name: "结束" },
          ],
          edges: [{ from: "s-start", to: "s-end" }],
        },
      },
      { id: "transport", type: "task", name: "运输", duration: 2 },
      { id: "end", type: "end", name: "结束" },
    ],
    edges: [
      { from: "start", to: "storage" },
      { from: "storage", to: "transport" },
      { from: "transport", to: "end" },
    ],
  };
  assert.equal(configuredProcessDuration(spec), 32);
});

test("optimization accepts mixed stage distributions only when complete", () => {
  const item = (node_id, node_name, parameter_type) => ({node_id, node_name, parameter_type, current_value: 1, optimizable: true});
  const catalog = [item("storage", "贮存", "stage_lambda"), item("duty", "值班", "stage_weibull_beta"), item("duty", "值班", "stage_weibull_eta")];
  assert.equal(optimizationStageParameters(catalog).ready, true);
  assert.equal(optimizationStageParameters(catalog.slice(0, 2)).ready, false);
});

import {
  DEFAULT_RELIABILITY_STEP,
  DEFAULT_RELIABILITY_STEP_UNIT,
  buildEvaluationTargets,
  formatNumber,
  formatFaultRate,
  formatPercent,
  formatReliabilityStep,
  formatSimulationError,
  parseOptionalTarget,
  targetMetricLabel,
  targetStatusLabel,
  targetStatusTone,
} from "../src/simulation.js";

test("formatPercent preserves actual and N/A semantics", () => {
  assert.equal(formatPercent(0.987654, 4), "98.7654%");
  assert.equal(formatPercent(0), "0.0000%");
  assert.equal(formatPercent(null), "N/A");
  assert.equal(formatPercent(undefined), "N/A");
});

test("formatNumber preserves N/A instead of inventing zero", () => {
  assert.equal(formatNumber(0.1234567, 4), "0.1235");
  assert.equal(formatNumber(null), "N/A");
  assert.equal(formatNumber(undefined), "N/A");
});

test("fault rates retain small nonzero values and full precision", () => {
  assert.equal(formatFaultRate(3.515625e-7), "0.0000003515625");
  assert.equal(formatFaultRate(9.375e-7), "0.0000009375");
  assert.equal(formatFaultRate(1e-12), "0.000000000001");
  assert.equal(formatFaultRate(-1.25e-7), "-0.000000125");
  assert.equal(formatFaultRate(1e21), "1000000000000000000000");
  assert.equal(formatFaultRate(0.00020250196519318707), "0.00020250196519318707");
  assert.equal(formatFaultRate(0), "0");
  assert.equal(formatFaultRate(null), "N/A");
});

test("new reliability step defaults to one day", () => {
  assert.equal(DEFAULT_RELIABILITY_STEP, "1");
  assert.equal(DEFAULT_RELIABILITY_STEP_UNIT, "day");
});

test("reliability step label shows source and converted units", () => {
  assert.equal(formatReliabilityStep(1, "day", 1, "day"), "1.000000 天");
  assert.equal(
    formatReliabilityStep(1, "day", 1 / 365, "year"),
    "1.000000 天（换算为 0.002740 年）",
  );
  assert.equal(formatReliabilityStep(null, null, null, "day"), "未记录");
});

test("target status labels and tones are stable", () => {
  assert.equal(targetStatusLabel("achieved"), "已达成");
  assert.equal(targetStatusLabel("not_achieved"), "未达成");
  assert.equal(targetStatusTone("achieved"), "good");
  assert.equal(targetStatusTone("not_achieved"), "bad");
  assert.equal(targetStatusTone("unevaluable"), "warn");
  assert.equal(targetMetricLabel("overall_reliability"), "未失效可靠度");
  assert.equal(targetMetricLabel("readiness"), "使用可用度");
  assert.equal(targetMetricLabel("end_availability"), "战备完好率");
});

test("time-plan diagnostics include the involved node", () => {
  const message = formatSimulationError({
    payload: {
      detail: {
        code: "time_plan_missing_duration",
        message: "任务节点缺少持续时间",
        node_name: "运输",
      },
    },
  });
  assert.equal(message, "任务节点缺少持续时间（涉及节点：运输）");
});

test("optional target parsing accepts blank, zero and one", () => {
  assert.deepEqual(parseOptionalTarget("", "整体可靠性目标"), {
    value: null,
    error: "",
  });
  assert.deepEqual(parseOptionalTarget("0", "整体可靠性目标"), {
    value: 0,
    error: "",
  });
  assert.deepEqual(parseOptionalTarget("1", "整体可靠性目标"), {
    value: 1,
    error: "",
  });
});

test("optional target parsing rejects invalid values", () => {
  assert.match(parseOptionalTarget("-0.1", "目标").error, /0 到 1/);
  assert.match(parseOptionalTarget("1.1", "目标").error, /0 到 1/);
  assert.match(parseOptionalTarget("abc", "目标").error, /必须是数字/);
});

test("buildEvaluationTargets omits targets when both are blank", () => {
  assert.deepEqual(buildEvaluationTargets("", ""), {
    targets: null,
    error: "",
  });
});

test("buildEvaluationTargets builds the supported target payload", () => {
  assert.deepEqual(buildEvaluationTargets("0.9", "0.95"), {
    targets: {
      readiness_min: 0.9,
      end_availability_min: 0.95,
    },
    error: "",
  });
});
