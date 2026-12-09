import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  BLOCK_HEADER,
  BLOCK_PADDING,
  baseNodeSize,
  buildFixedLayout,
  contentBounds,
  createSubprocessNode,
  normalizeSpec,
  toFlowEdges,
  toFlowNodes,
} from "../src/flow/nested.js";

const caseSpec = normalizeSpec(
  JSON.parse(
    readFileSync(
      new URL(
        "../../examples/equipment_support_nested_flow.json",
        import.meta.url,
      ),
      "utf8",
    ),
  ),
);

const allNodes = (spec) => {
  const result = [];
  const walk = (scope, path) => {
    for (const node of scope.nodes) {
      result.push({ node, path });
      if (node.subflow) walk(node.subflow, [...path, node.id]);
    }
  };
  walk(spec, []);
  return result;
};

const allEdges = (spec) => {
  const result = [];
  const walk = (scope, path) => {
    for (const edge of scope.edges) result.push({ edge, path });
    for (const node of scope.nodes) {
      if (node.subflow) walk(node.subflow, [...path, node.id]);
    }
  };
  walk(spec, []);
  return result;
};

test("nested spec normalizes and preserves hierarchy", () => {
  const nodeMap = new Map(allNodes(caseSpec).map(({ node }) => [node.id, node]));
  assert.equal(nodeMap.get("n_storage").type, "subprocess");
  assert.equal(nodeMap.get("n_duty").type, "subprocess");
  assert.equal(nodeMap.get("n_storage").subflow.nodes.length, 6);
  assert.equal(nodeMap.get("n_duty").subflow.nodes.length, 6);
  assert.equal(allNodes(caseSpec).length, 28);
  assert.equal(allEdges(caseSpec).length, 29);
});

test("collapsed block exposes internal preview nodes but not child flow nodes", () => {
  const flowNodes = toFlowNodes(caseSpec, null, {}, null);
  const ids = flowNodes.map((node) => node.id);
  assert.ok(ids.includes("n_storage"));
  assert.ok(ids.includes("n_duty"));
  assert.ok(!ids.includes("s_store"));
  assert.ok(!ids.includes("d_duty"));
  const block = flowNodes.find((node) => node.id === "n_storage");
  assert.equal(block.type, "subprocess");
  assert.equal(block.data.expanded, false);
  assert.ok(block.data.preview.previewNodes.length >= 2);
  assert.equal(block.data.preview.internalCount, 6);
});

test("expanded block renders real child nodes with parentId and relative positions", () => {
  const expanded = { n_storage: true, n_duty: false };
  const laidOut = buildFixedLayout(caseSpec, expanded);
  const flowNodes = toFlowNodes(laidOut, null, expanded, null);
  const byId = new Map(flowNodes.map((node) => [node.id, node]));
  const child = byId.get("s_inspect");
  assert.ok(child);
  assert.equal(child.parentId, "n_storage");
  assert.equal(child.data.inner, true);
  assert.equal(child.position.x, byId.get("s_inspect").data.node.position.x + BLOCK_PADDING);
  assert.equal(
    child.position.y,
    byId.get("s_inspect").data.node.position.y + BLOCK_HEADER + BLOCK_PADDING,
  );
  assert.ok(!byId.has("d_duty"));
});

test("internal edges only appear when their block is expanded", () => {
  const collapsed = toFlowEdges(caseSpec, null, {}, () => "").map((e) => e.id);
  assert.ok(collapsed.includes("e_storage_transport"));
  assert.ok(!collapsed.includes("e_s_store_inspect"));

  const expanded = toFlowEdges(
    caseSpec,
    null,
    { n_storage: true },
    () => "",
  ).map((edge) => edge.id);
  assert.ok(expanded.includes("e_s_store_inspect"));
  const internalEdge = toFlowEdges(
    caseSpec,
    null,
    { n_storage: true },
    () => "",
  ).find((edge) => edge.id === "e_s_store_inspect");
  assert.equal(internalEdge.data.inner, true);
  assert.equal(internalEdge.data.depth, 1);
});

test("expand and collapse do not mutate the Process IR", () => {
  const before = JSON.stringify(caseSpec);
  toFlowNodes(caseSpec, null, { n_storage: true, n_duty: true }, null);
  toFlowEdges(caseSpec, null, { n_storage: true, n_duty: true }, () => "");
  assert.equal(JSON.stringify(caseSpec), before);
});

test("fixed layout arranges every scope top-to-bottom without mutating the IR", () => {
  const before = JSON.stringify(caseSpec);
  const expanded = { n_storage: true, n_duty: true };
  const laidOut = buildFixedLayout(caseSpec, expanded);
  assert.equal(JSON.stringify(caseSpec), before);
  for (const { node } of allNodes(laidOut)) {
    assert.ok(node.position);
    assert.equal(Number.isFinite(node.position.x), true);
    assert.equal(Number.isFinite(node.position.y), true);
  }
  const storage = laidOut.nodes.find((node) => node.id === "n_storage");
  const store = storage.subflow.nodes.find((node) => node.id === "s_store");
  const inspect = storage.subflow.nodes.find((node) => node.id === "s_inspect");
  assert.ok(store.position.y >= 0);
  assert.ok(inspect.position.y > store.position.y);
});

test("content bounds contain every root node and grow with nested expansion", () => {
  const collapsed = buildFixedLayout(caseSpec, {});
  const collapsedBounds = contentBounds(collapsed, {});
  assert.ok(collapsedBounds.width > 0);
  assert.ok(collapsedBounds.height > 0);

  const expandedBlocks = { n_storage: true, n_duty: true };
  const expanded = buildFixedLayout(caseSpec, expandedBlocks);
  const expandedBounds = contentBounds(expanded, expandedBlocks);
  assert.ok(expandedBounds.width >= collapsedBounds.width);
  assert.ok(expandedBounds.height >= collapsedBounds.height);
  for (const node of expanded.nodes) {
    const size = baseNodeSize(node, true, expandedBlocks);
    assert.ok(
      expandedBounds.width >= node.position.x + size.width,
      `width must cover ${node.id}`,
    );
    assert.ok(
      expandedBounds.height >= node.position.y + size.height,
      `height must cover ${node.id}`,
    );
  }
});

test("content bounds are safe for an empty or missing process", () => {
  assert.deepEqual(contentBounds(null), { width: 0, height: 0 });
  assert.deepEqual(contentBounds({ nodes: [] }, {}), { width: 0, height: 0 });
});

const parentRepairSpec = normalizeSpec(
  JSON.parse(
    readFileSync(
      new URL(
        "../../tests/fixtures/equipment_support_parent_repair_flow.json",
        import.meta.url,
      ),
      "utf8",
    ),
  ),
);

test("parent-repair flow renders two expandable subprocesses with real children", () => {
  const expandedBlocks = { n_storage_phase: true, n_duty_phase: true };
  const laidOut = buildFixedLayout(parentRepairSpec, expandedBlocks);
  const collapsed = toFlowNodes(laidOut, null, {}, null);
  const collapsedIds = collapsed.map((node) => node.id);
  assert.ok(collapsedIds.includes("n_storage_phase"));
  assert.ok(collapsedIds.includes("n_duty_phase"));
  assert.ok(!collapsedIds.includes("st_store"));
  assert.ok(!collapsedIds.includes("du_duty"));
  assert.equal(
    collapsed.find((node) => node.id === "n_storage_phase").type,
    "subprocess",
  );
  assert.equal(
    collapsed.find((node) => node.id === "n_duty_phase").type,
    "subprocess",
  );

  const expanded = toFlowNodes(
    laidOut,
    null,
    { n_storage_phase: true, n_duty_phase: true },
    null,
  );
  const byId = new Map(expanded.map((node) => [node.id, node]));
  for (const childId of [
    "st_store",
    "st_check",
    "st_fault_judge",
    "st_normal_end",
    "st_fault_end",
    "du_duty",
    "du_check",
    "du_fault_judge",
    "du_fault_end",
  ]) {
    assert.ok(byId.has(childId), `missing expanded child ${childId}`);
    assert.equal(byId.get(childId).data.inner, true);
  }

  const replayNodes = toFlowNodes(
    laidOut,
    null,
    { n_storage_phase: true, n_duty_phase: true },
    null,
    { replayCounts: { n_duty_phase: { in: 1, out: 1 } } },
  );
  assert.deepEqual(
    replayNodes.find((node) => node.id === "du_fault_end").data.replayCount,
    { in: 0, out: 0 },
  );

  const edgeIds = toFlowEdges(
    laidOut,
    null,
    { n_storage_phase: true, n_duty_phase: true },
    () => "",
  ).map((edge) => edge.id);
  for (const edgeId of [
    "b_st_judge_fault",
    "b_st_judge_normal",
    "b_du_judge_normal_loop",
    "b_du_judge_fault",
    "b_storage_fault_repair",
    "b_storage_repair_loop",
    "b_duty_fault_repair",
    "b_duty_repair_loop",
  ]) {
    assert.ok(edgeIds.includes(edgeId), `missing edge ${edgeId}`);
  }
});

test("subflow total duration survives normalization and defaults to null", () => {
  const withTotal = structuredClone(caseSpec);
  withTotal.nodes.find((node) => node.id === "n_storage").subflow.total_duration =
    30;
  const normalized = normalizeSpec(withTotal);
  const storage = normalized.nodes.find((node) => node.id === "n_storage");
  assert.equal(storage.subflow.total_duration, 30);
  assert.equal(
    storage.subflow.nodes.find((node) => node.id === "s_store").duration,
    30,
  );
  const created = createSubprocessNode(caseSpec, [], { x: 0, y: 0 }, "新子流程");
  assert.equal(created.subflow.total_duration, null);
});
